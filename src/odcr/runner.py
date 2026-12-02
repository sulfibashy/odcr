"""Run a contract against a platform: schema checks, quality checks, meta logging, quarantine, notifications."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from . import notify
from .adapters.base import Adapter, UnsupportedCheck, type_matches
from .checks import Check, build_checks, compare, describe_expectation
from .config import Config
from .contract import SLA, UNIT_SECONDS, Contract, SchemaObject

PASSED, FAILED, WARNING, ERROR, SKIPPED = "passed", "failed", "warning", "error", "skipped"


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class CheckResult:
    check_id: str
    check_type: str
    object_name: str
    column: str | None
    severity: str
    expected: str
    actual: str | None
    status: str
    message: str = ""
    query: str | None = None


@dataclass
class ObjectRun:
    run_id: str
    object_name: str
    physical_name: str
    status: str
    rows_checked: int | None
    results: list[CheckResult]
    started_at: datetime
    finished_at: datetime
    error: str | None = None

    @property
    def failed(self) -> list[CheckResult]:
        return [r for r in self.results if r.status in (FAILED, ERROR)]

    @property
    def warned(self) -> list[CheckResult]:
        return [r for r in self.results if r.status == WARNING]


@dataclass
class RunResult:
    contract_id: str
    contract_version: str
    batch_id: str | None
    status: str  # pass | warn | fail
    objects: list[ObjectRun] = field(default_factory=list)
    notifications: list[notify.Delivery] = field(default_factory=list)
    mode: str = "enforce"  # enforce | observe
    mode_reason: str = "default"
    fail_on_warn: bool = False  # from the environment policy

    @property
    def passed(self) -> bool:
        return self.status != "fail"

    def blocks(self, fail_on_warn: bool = False) -> bool:
        """Should the pipeline stop? Never in observe mode."""
        if self.mode == "observe":
            return False
        return self.status == "fail" or ((fail_on_warn or self.fail_on_warn) and self.status == "warn")

    def summary(self) -> str:
        observe = f" [observe mode ({self.mode_reason}): reports only, never stops the pipeline]"
        lines = [f"Contract {self.contract_id} v{self.contract_version} batch={self.batch_id or '-'}: "
                 f"{self.status.upper()}" + (observe if self.mode == "observe" else "")]
        for o in self.objects:
            rows = o.rows_checked if o.rows_checked is not None else "?"
            lines.append(f"  {o.object_name}: {o.status.upper()} ({rows} rows, {len(o.failed)} failed, "
                         f"{len(o.warned)} warnings)")
            for r in o.failed + o.warned:
                lines.append(f"    - [{r.status}] {r.check_id}: expected {r.expected or 'ok'}, got {r.actual}"
                             + (f" ({r.message})" if r.message else ""))
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "contract_version": self.contract_version,
            "batch_id": self.batch_id,
            "status": self.status,
            "mode": self.mode,
            "objects": [
                {"run_id": o.run_id, "object": o.object_name, "status": o.status, "rows_checked": o.rows_checked,
                 "error": o.error, "checks": [r.__dict__ for r in o.results]}
                for o in self.objects
            ],
            "notifications": [
                {"channel": d.recipient.channel, "audience": d.recipient.audience,
                 "recipient": notify.mask(d.recipient.target), "status": d.status, "error": d.error}
                for d in self.notifications
            ],
        }


def _schema_result(check_id: str, obj: SchemaObject, column: str | None, severity: str, expected: str,
                   actual: str | None, ok: bool, message: str = "") -> CheckResult | None:
    """A schema check result at the configured severity: error fails, warning warns, ignore drops it."""
    if severity == "ignore":
        return None
    status = PASSED if ok else (WARNING if severity == "warning" else FAILED)
    return CheckResult(check_id, "schema", obj.name, column, severity, expected, actual, status,
                       "" if ok else message)


def _classification_checks(obj: SchemaObject, live: dict[str, Any], ceiling: str,
                           levels: tuple[str, ...]) -> list[CheckResult]:
    """Data shared with an audience: no column above the allowed classification, none unclassified."""
    from .policy import classification_rank

    top = levels.index(ceiling)
    out: list[CheckResult] = []
    for prop in obj.properties:
        if prop.name.lower() not in live:
            continue
        cid, expected = f"{obj.name}.{prop.name}.classification", f"classification at most {ceiling}"
        rank = classification_rank(prop.classification, levels)
        if prop.classification is None:
            out.append(CheckResult(cid, "schema", obj.name, prop.name, "warning", expected, "unclassified", WARNING,
                                   "column has no classification in the contract"))
        elif rank is None or rank > top:
            out.append(CheckResult(cid, "schema", obj.name, prop.name, "error", expected, prop.classification,
                                   FAILED, "column must not be shared with this audience"))
        else:
            out.append(CheckResult(cid, "schema", obj.name, prop.name, "error", expected, prop.classification,
                                   PASSED, ""))
    return out


def _schema_checks(adapter: Adapter, obj: SchemaObject,
                   severities: dict[str, str] | None = None, *, max_classification: str | None = None,
                   classification_levels: tuple[str, ...] | None = None) -> tuple[list[CheckResult], set[str]]:
    """Compare the contract's columns with the live object. Returns results and the missing columns.

    With `max_classification` (data shared with an audience), every column must be classified at or below it, and
    columns outside the contract are errors: nobody has classified them, so they must not leave the platform.
    """
    from .policy import CLASSIFICATION_LEVELS, SCHEMA_CHECKS

    sev = {**SCHEMA_CHECKS, **(severities or {})}
    if max_classification:
        sev["extra_columns"] = "error"
    live = adapter.columns(obj.physical_name)
    results: list[CheckResult] = []
    if not live:
        results.append(CheckResult(f"{obj.name}.exists", "schema", obj.name, None, "error",
                                   "object exists", "missing", FAILED, f"{obj.physical_name} not found"))
        return results, {p.name.lower() for p in obj.properties}
    missing: set[str] = set()
    for prop in obj.properties:
        key = prop.name.lower()
        if key not in live:
            missing.add(key)
            r = _schema_result(f"{obj.name}.{prop.name}.exists", obj, prop.name, sev["missing_columns"],
                               "column exists", "missing", False, "column missing")
        else:
            match = type_matches(prop.logical_type, live[key])
            r = None if match is None else _schema_result(
                f"{obj.name}.{prop.name}.type", obj, prop.name, sev["type_mismatch"],
                f"logicalType {prop.logical_type}", live[key], bool(match), "physical type does not match the contract")
        if r is not None:
            results.append(r)
    extra = sorted(set(live) - {p.name.lower() for p in obj.properties} - set(adapter.system_columns()))
    if extra and obj.properties:
        r = _schema_result(f"{obj.name}.no_extra_columns", obj, None, sev["extra_columns"],
                           "no columns outside the contract", ", ".join(extra), False,
                           "columns outside the contract must not be shared; add and classify them"
                           if max_classification else "new columns found; add them to the contract")
        if r is not None:
            results.append(r)
    if max_classification:
        results += _classification_checks(obj, live, max_classification,
                                          classification_levels or CLASSIFICATION_LEVELS)
    return results, missing


def _metric_value(adapter: Adapter, check: Check, row_count: int | None) -> float:
    """The value of a metric for this batch, in the rule's unit (rows, or percent of the rows checked)."""
    value = adapter.evaluate(check)
    actual = float(0 if value is None else value)
    if check.unit == "percent":
        actual = (actual * 100.0 / row_count) if row_count else 0.0
    return actual


def _trend_result(adapter: Adapter, check: Check, row_count: int | None, history: list[float]) -> CheckResult:
    """A metric (nulls, missing, duplicate or invalid values) compared with the average of previous runs.

    The rule's threshold applies to the change from that average, in the rule's unit: with unit percent,
    mustBeLessOrEqualTo: 5 means the share may rise at most 5 percentage points above its usual level. Catches
    batches that are valid but still wrong, such as a column that is suddenly 40% NULL.
    """
    runs = int(check.args.get("runs", 10))
    min_runs = int(check.args.get("minRuns", 3))
    previous = [h for h in history if h is not None][:runs]
    pct = check.unit == "percent"
    expected = (describe_expectation(check.comparator, check.threshold) + (" percentage points" if pct else " rows")
                + f" change from the average of the last {runs} runs")
    try:
        current = _metric_value(adapter, check, row_count)
    except UnsupportedCheck as exc:
        return CheckResult(check.check_id, check.check_type, check.object_name, check.column, check.severity,
                           expected, None, SKIPPED, str(exc), check.sql)
    except Exception as exc:  # noqa: BLE001
        adapter._rollback()
        return CheckResult(check.check_id, check.check_type, check.object_name, check.column, check.severity,
                           expected, None, ERROR, f"check could not run: {exc}", check.sql)
    actual = f"{current:g}" + ("%" if pct else "")  # the raw value, so later runs can compare with it
    if len(previous) < min_runs:
        return CheckResult(check.check_id, check.check_type, check.object_name, check.column, check.severity,
                           expected, actual, SKIPPED, f"not enough history yet: {len(previous)} of {min_runs} runs",
                           check.sql)
    avg = sum(previous) / len(previous)
    change = current - avg
    ok = compare(check.comparator, change, check.threshold)
    status = PASSED if ok else (WARNING if check.severity == "warning" else FAILED)
    unit = " points" if pct else ""
    msg = f"{change:+.4g}{unit} from the average of {avg:.4g}{'%' if pct else ''}"
    return CheckResult(check.check_id, check.check_type, check.object_name, check.column, check.severity,
                       expected, actual, status, msg if not ok else (check.description or msg), check.sql)


def _run_check(adapter: Adapter, check: Check, row_count: int | None) -> CheckResult:
    expected = describe_expectation(check.comparator, check.threshold, check.unit)
    try:
        value = adapter.evaluate(check)
        actual_num = float(0 if value is None else value)
        if check.unit == "percent":
            actual_num = (actual_num * 100.0 / row_count) if row_count else 0.0
        ok = compare(check.comparator, actual_num, check.threshold)
        actual = f"{actual_num:g}" + ("%" if check.unit == "percent" else "")
        status = PASSED if ok else (WARNING if check.severity == "warning" else FAILED)
        return CheckResult(check.check_id, check.check_type, check.object_name, check.column, check.severity,
                           expected, actual, status, check.description, check.sql)
    except UnsupportedCheck as exc:
        return CheckResult(check.check_id, check.check_type, check.object_name, check.column, check.severity,
                           expected, None, SKIPPED, str(exc), check.sql)
    except Exception as exc:  # noqa: BLE001 - a broken check is recorded, not raised
        adapter._rollback()
        return CheckResult(check.check_id, check.check_type, check.object_name, check.column, check.severity,
                           expected, None, ERROR, f"check could not run: {exc}", check.sql)


def _overall(statuses: list[str]) -> str:
    if any(s in (FAILED, ERROR, "fail") for s in statuses):
        return "fail"
    if any(s in (WARNING, "warn") for s in statuses):
        return "warn"
    return "pass"


def _tz(adapter: Adapter) -> Any:
    """The time zone of naive timestamps on this connection (option `timezone`, default UTC)."""
    name = adapter.options.get("timezone")
    if not name:
        return timezone.utc
    from zoneinfo import ZoneInfo

    return ZoneInfo(str(name))


def as_utc(value: Any, tz: Any = timezone.utc) -> datetime | None:
    """A timestamp from any driver (datetime, date, ISO string, pandas) as an aware UTC datetime."""
    if value is None:
        return None
    if hasattr(value, "to_pydatetime"):
        value = value.to_pydatetime()
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip().replace("Z", "+00:00").replace(" UTC", "+00:00"))
        except ValueError:
            return None
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=tz)).astimezone(timezone.utc)
    if isinstance(value, date):  # a date covers the whole day: its newest moment is the end of the day
        return datetime.combine(value + timedelta(days=1), time(), tzinfo=tz).astimezone(timezone.utc)
    return None


def _ago(seconds: float, unit: str) -> str:
    return f"{seconds / UNIT_SECONDS[unit]:.2f} {unit}"


def _sla_result(adapter: Adapter, obj: SchemaObject, sla: SLA, now: datetime) -> CheckResult:
    """Freshness (newest row) or retention (oldest row), on the whole object: is the data fresh right now?"""
    cid = f"{obj.name}.{sla.column}.{sla.property}"
    newest = sla.check == "freshness"
    limit = f"<= {sla.value:g} {sla.unit}"
    expected = (f"{limit} (warn), <= {sla.value_ext:g} {sla.unit} (fail)" if sla.value_ext is not None else limit)
    expected = ("newest row " if newest else "oldest row ") + expected
    try:
        raw = adapter.aggregate(obj.physical_name, None, "max" if newest else "min", sla.column)
    except Exception as exc:  # noqa: BLE001
        adapter._rollback()
        return CheckResult(cid, "sla", obj.name, sla.column, "error", expected, None, ERROR,
                           f"check could not run: {exc}")
    ts = as_utc(raw, _tz(adapter))
    if ts is None:
        if raw is None:
            status = FAILED if newest else PASSED
            return CheckResult(cid, "sla", obj.name, sla.column, "error", expected, "no rows", status,
                               "no data at all" if newest else "")
        return CheckResult(cid, "sla", obj.name, sla.column, "error", expected, str(raw), ERROR,
                           f"{sla.column} is not a date or timestamp")
    age = max((now - ts).total_seconds(), 0.0)
    fail_at = sla.ext_seconds if sla.ext_seconds is not None else sla.seconds
    status = FAILED if age > fail_at else (WARNING if age > sla.seconds else PASSED)
    word = "newest" if newest else "oldest"
    msg = "" if status == PASSED else f"{word} {sla.column} is {ts:%Y-%m-%d %H:%M} UTC"
    return CheckResult(cid, "sla", obj.name, sla.column, "error", expected, _ago(age, sla.unit), status,
                       msg + (f" ({sla.description})" if sla.description and msg else ""))


def _volume_result(check: Check, row_count: int | None, history: list[int]) -> CheckResult:
    """rowCount compared with the average of previous runs: catches partial and duplicated loads."""
    runs = int(check.args.get("runs", 10))
    min_runs = int(check.args.get("minRuns", 3))
    previous = [h for h in history if h is not None][:runs]
    expected = (describe_expectation(check.comparator, check.threshold, "percent")
                + f" of the average of the last {runs} runs")
    if row_count is None:
        return CheckResult(check.check_id, "volume", check.object_name, None, check.severity, expected, None,
                           ERROR, "rows could not be counted")
    if len(previous) < min_runs:
        return CheckResult(check.check_id, "volume", check.object_name, None, check.severity, expected, None,
                           SKIPPED, f"not enough history yet: {len(previous)} of {min_runs} runs")
    avg = sum(previous) / len(previous)
    pct = (row_count * 100.0 / avg) if avg else (100.0 if row_count == 0 else float("inf"))
    ok = compare(check.comparator, pct, check.threshold)
    status = PASSED if ok else (WARNING if check.severity == "warning" else FAILED)
    return CheckResult(check.check_id, "volume", check.object_name, None, check.severity, expected,
                       f"{pct:.0f}%", status, "" if ok else f"{row_count} rows vs an average of {avg:.0f}")


def run_object(adapter: Adapter, obj: SchemaObject, where: str | None = None, *, sla: list[SLA] | None = None,
               history: Callable[[str], list[int]] | None = None,
               metric_history: Callable[[str, str], list[float]] | None = None,
               window_closes: datetime | None = None, now: datetime | None = None,
               schema_severities: dict[str, str] | None = None, observe: bool = False,
               max_classification: str | None = None,
               classification_levels: tuple[str, ...] | None = None) -> ObjectRun:
    """Check one schema object.

    `sla`: freshness / retention checks for this object (always on the whole object, not the batch).
    `history`: row counts of previous runs, for rowCount rules with arguments.comparedTo: previousRuns.
    `metric_history`: (object, check id) -> earlier values of that check, for other metrics compared with previous
    runs.
    `window_closes`: for a time window still inside its grace period, failed completeness checks (row counts,
    volume) are reported as warnings: late data can still arrive.
    `schema_severities`: error | warning | ignore for missing_columns, type_mismatch and extra_columns.
    `observe`: failures are reported as warnings ("would stop the pipeline"), for new contracts and dev / test.
    """
    run_id = uuid.uuid4().hex
    started = utcnow()
    now = now or datetime.now(timezone.utc)
    window_open = window_closes is not None and now < window_closes
    results, missing = _schema_checks(adapter, obj, schema_severities, max_classification=max_classification,
                                      classification_levels=classification_levels)
    table_missing = any(r.check_id == f"{obj.name}.exists" for r in results)
    row_count: int | None = None
    error: str | None = None
    if not table_missing:
        try:
            row_count = adapter.count(obj.physical_name, where)
        except Exception as exc:  # noqa: BLE001
            adapter._rollback()
            error = f"could not count rows: {exc}"
        for check in build_checks(obj, where):
            if check.column and check.column.lower() in missing:
                results.append(CheckResult(check.check_id, check.check_type, obj.name, check.column,
                                           check.severity, describe_expectation(check.comparator, check.threshold),
                                           None, SKIPPED, "column missing"))
                continue
            if check.metric == "rowCount" and check.args.get("comparedTo"):
                result = _volume_result(check, row_count, history(obj.name) if history else [])
            elif check.args.get("comparedTo"):
                result = _trend_result(adapter, check, row_count,
                                       metric_history(obj.name, check.check_id) if metric_history else [])
            else:
                result = _run_check(adapter, check, row_count)
            if window_open and check.metric == "rowCount" and result.status == FAILED:
                result.status = WARNING
                result.message = ((f"{result.message}; " if result.message else "")
                                  + f"window open until {window_closes:%Y-%m-%d %H:%M} UTC, late data can still "
                                  "arrive")
            results.append(result)
        for item in sla or []:
            if item.column.lower() in missing:
                results.append(CheckResult(f"{obj.name}.{item.column}.{item.property}", "sla", obj.name,
                                           item.column, "error", "", None, SKIPPED, "column missing"))
                continue
            results.append(_sla_result(adapter, obj, item, now))
    if observe:
        for r in results:
            if r.status in (FAILED, ERROR):
                r.message = "observe mode, would stop the pipeline" + (f": {r.message}" if r.message else "")
                r.status = WARNING
        if error:
            error, results = None, results + [CheckResult(f"{obj.name}.count", "schema", obj.name, None, "error",
                                                         "rows can be counted", None, WARNING,
                                                         f"observe mode, would stop the pipeline: {error}")]
    statuses = [r.status for r in results] + ([ERROR] if error else [])
    return ObjectRun(run_id, obj.name, obj.physical_name, _overall(statuses), row_count, results, started,
                     utcnow(), error)


def parse_window(spec: str, adapter: Adapter | None = None) -> tuple[str, datetime, datetime]:
    """'order_date:2026-11-27' (one day) or 'event_ts:2026-11-27T10:00/1h' -> (column, start, end)."""
    from .contract import duration_seconds

    column, sep, rest = spec.partition(":")
    if not sep or not column or not rest:
        raise ValueError(f"--window is COLUMN:START[/DURATION], e.g. order_date:2026-11-27; got '{spec}'")
    start_text, _, length = rest.partition("/")
    try:
        start = datetime.fromisoformat(start_text.strip())
    except ValueError as exc:
        raise ValueError(f"window start '{start_text}' is not a date or timestamp (2026-11-27 or "
                         "2026-11-27T10:00)") from exc
    return column.strip(), start, start + timedelta(seconds=duration_seconds(length or "1d"))


def _register_contract(meta: Adapter, schema: str, contract: Contract) -> None:
    key = {"contract_id": contract.id, "contract_version": contract.version, "yaml_hash": contract.yaml_hash}
    if not meta.meta_count(schema, "contracts", key):
        meta.meta_insert(schema, "contracts", [{
            **key, "name": contract.name, "domain": contract.domain, "owner": contract.owner,
            "source_path": contract.path, "loaded_at": utcnow()}])


def _log_object(meta: Adapter, schema: str, contract: Contract, run: ObjectRun, batch_id: str | None,
                pipeline: str | None, stage: str | None) -> None:
    meta.meta_insert(schema, "validation_runs", [{
        "run_id": run.run_id, "contract_id": contract.id, "contract_version": contract.version,
        "object_name": run.object_name, "batch_id": batch_id, "pipeline": pipeline, "stage": stage,
        "started_at": run.started_at, "finished_at": run.finished_at, "status": run.status,
        "checks_total": len(run.results), "checks_failed": len(run.failed), "checks_warned": len(run.warned),
        "rows_checked": run.rows_checked, "error_message": run.error,
    }])
    now = utcnow()
    meta.meta_insert(schema, "check_results", [
        {"run_id": run.run_id, "check_id": r.check_id, "check_type": r.check_type, "object_name": r.object_name,
         "column_name": r.column, "severity": r.severity, "expected": r.expected, "actual": r.actual,
         "status": r.status, "message": r.message, "query_text": r.query, "created_at": now}
        for r in run.results
    ])


def log_notifications(meta: Adapter, schema: str, run_id: str, run_kind: str,
                      deliveries: list[notify.Delivery], subject: str) -> None:
    now = utcnow()
    meta.meta_insert(schema, "notifications", [
        {"run_id": run_id, "run_kind": run_kind, "channel": d.recipient.channel,
         "recipient": notify.mask(d.recipient.target), "audience": d.recipient.audience, "status": d.status,
         "message": subject if d.status == "sent" else f"{subject} | error: {d.error}", "sent_at": now}
        for d in deliveries
    ])


def run_contract(contract: Contract, adapter: Adapter, config: Config | None = None, *,
                 batch_id: str | None = None, where: str | None = None, objects: list[str] | None = None,
                 pipeline: str | None = None, stage: str | None = None, stage_order: int | None = None,
                 send_notifications: bool = True, meta: Adapter | None = None,
                 window: str | tuple[str, datetime, datetime] | None = None, grace: Any = None,
                 sla: bool = True, mode: str | None = None, max_classification: str | None = None) -> RunResult:
    """Validate a batch (or a whole table) against the contract and log everything in the meta tables.

    `where` limits the checks to one batch or micro-batch (SQL filter, or a JSON filter for MongoDB).
    `window` limits them to an event-time window instead, e.g. "order_date:2026-11-27" or
    "event_ts:2026-11-27T10:00/1h"; until the window's end plus `grace` (e.g. "2h") has passed, failed
    completeness checks are warnings, because late data can still arrive.
    `sla=False` skips the freshness / retention checks of slaProperties.
    `max_classification` (e.g. "internal"): the data is shared with an audience, so every column must be classified
    at or below it in the contract, and columns outside the contract fail (contract: odcr.maxClassification).
    `mode`: "enforce" or "observe"; by default from the contract and the environment policy (see odcr.policy).
    `meta` is where results are stored; by default the same platform as the data.
    """
    config = config or Config()
    schema = config.meta_schema
    meta = meta or adapter
    adapter.connect()
    meta.connect()
    meta.meta_ensure(schema)
    _register_contract(meta, schema, contract)

    from .policy import resolve

    policy = resolve(contract, config, mode, max_classification)
    targets = [contract.object(o) for o in objects] if objects else contract.schema
    win = parse_window(window) if isinstance(window, str) else window
    closes: datetime | None = None
    if win is not None:
        from .contract import duration_seconds

        closes = as_utc(win[2], _tz(adapter)) + timedelta(seconds=duration_seconds(grace or 0))  # type: ignore
        if batch_id is None:
            batch_id = f"{win[0]}:{win[1].isoformat()}/{win[2].isoformat()}"

    window_prefix = f"{win[0]}:" if win is not None and str(batch_id).startswith(f"{win[0]}:") else None

    def history(object_name: str) -> list[int]:
        """Row counts of earlier good runs; window runs are compared with earlier windows of the same column."""
        rows = meta.meta_select(schema, "validation_runs", ["rows_checked", "status", "batch_id"],
                                {"contract_id": contract.id, "object_name": object_name},
                                order_by="started_at", limit=200)
        return [int(r["rows_checked"]) for r in rows
                if r["status"] in ("pass", "warn") and r["rows_checked"] is not None
                and (window_prefix is None or str(r["batch_id"] or "").startswith(window_prefix))]

    def metric_history(object_name: str, check_id: str) -> list[float]:
        """Earlier values of one check, from good runs of this contract (newest first)."""
        good = meta.meta_select(schema, "validation_runs", ["run_id", "status", "batch_id"],
                                {"contract_id": contract.id, "object_name": object_name},
                                order_by="started_at", limit=200)
        order = [r["run_id"] for r in good if r["status"] in ("pass", "warn")
                 and (window_prefix is None or str(r["batch_id"] or "").startswith(window_prefix))]
        if not order:
            return []
        values: dict[str, float] = {}
        for r in meta.meta_select(schema, "check_results", ["run_id", "actual"], {"check_id": check_id},
                                  order_by="created_at", limit=1000):
            try:
                values.setdefault(r["run_id"], float(str(r["actual"]).rstrip("%")))
            except (TypeError, ValueError):
                continue
        return [values[run_id] for run_id in order if run_id in values]

    runs: list[ObjectRun] = []
    for obj in targets:
        obj_where = where
        if win is not None:
            obj_where = adapter.combine_where(where, adapter.window_condition(obj.physical_name, *win))
        obj_sla = [x for x in contract.sla if x.object_name == obj.name] if sla else []
        run = run_object(adapter, obj, obj_where, sla=obj_sla, history=history, metric_history=metric_history,
                         window_closes=closes,
                         schema_severities=policy.schema, observe=policy.observe,
                         max_classification=policy.max_classification,
                         classification_levels=policy.classification_levels)
        _log_object(meta, schema, contract, run, batch_id, pipeline, stage)
        if run.status == "fail" and config.on_fail == "quarantine":
            reasons = "; ".join(f"{r.check_id}={r.actual}" for r in run.failed)
            meta.meta_insert(schema, "quarantine_log", [{
                "run_id": run.run_id, "contract_id": contract.id, "object_name": run.object_name,
                "batch_id": batch_id, "reason": reasons, "created_at": utcnow(), "released_at": None}])
        if pipeline and stage:
            from .observe import record_event
            record_event(meta, schema, pipeline=pipeline, stage=stage, batch_id=batch_id,
                         object_name=run.physical_name, row_count=run.rows_checked, status=run.status,
                         stage_order=stage_order, details=f"contract {contract.id} v{contract.version}")
        runs.append(run)

    result = RunResult(contract.id, contract.version, batch_id, _overall([r.status for r in runs]), runs,
                       mode=policy.mode, mode_reason=policy.reason, fail_on_warn=policy.fail_on_warn)

    if send_notifications and result.status in config.notify_on:
        recips = notify.recipients(contract.contacts, config.platform_team)
        if recips:
            subject = (f"[odcr] {result.status.upper()}: contract {contract.id} v{contract.version}"
                       + (f" batch {batch_id}" if batch_id else ""))
            result.notifications = notify.send(recips, subject, result.summary(), result.to_dict(),
                                               config.notifications)
            log_notifications(meta, schema, runs[0].run_id if runs else "-", "contract", result.notifications,
                              subject)
    return result
