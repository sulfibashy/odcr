"""Load and validate ODCS (Open Data Contract Standard) v3 contracts."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

SUPPORTED_KINDS = {"DataContract"}

# ODCS 3.1+ library metrics, plus the older ODCS 3.0 rule names as aliases.
LIBRARY_METRICS = {
    "rowCount": "rowCount",
    "nullValues": "nullValues",
    "nullCheck": "nullValues",
    "missingValues": "missingValues",
    "duplicateValues": "duplicateValues",
    "duplicateCount": "duplicateValues",
    "invalidValues": "invalidValues",
    "validValues": "invalidValues",
}

# metrics that can be compared with earlier runs (arguments.comparedTo: previousRuns)
TREND_METRICS = ("rowCount", "nullValues", "missingValues", "duplicateValues", "invalidValues")

COMPARATORS = (
    "mustBe",
    "mustNotBe",
    "mustBeGreaterThan",
    "mustBeGreaterOrEqualTo",
    "mustBeGreaterThanOrEqualTo",
    "mustBeLessThan",
    "mustBeLessOrEqualTo",
    "mustBeLessThanOrEqualTo",
    "mustBeBetween",
    "mustNotBeBetween",
)


class ContractError(ValueError):
    """Raised when a contract file is missing or invalid."""

    def __init__(self, message: str, problems: list[str] | None = None):
        super().__init__(message)
        self.problems = problems or []


@dataclass
class QualityRule:
    type: str  # library | sql | text | custom
    metric: str | None = None
    query: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    comparator: str | None = None
    threshold: Any = None
    unit: str = "rows"
    severity: str = "error"
    name: str | None = None
    description: str | None = None
    engine: str | None = None  # custom rules
    implementation: Any = None  # custom rules


@dataclass
class Property:
    name: str
    logical_type: str | None = None
    physical_type: str | None = None
    required: bool = False
    unique: bool = False
    primary_key: bool = False
    quality: list[QualityRule] = field(default_factory=list)
    classification: str | None = None  # ODCS classification, e.g. public | internal | confidential | restricted


@dataclass
class SchemaObject:
    name: str
    physical_name: str
    properties: list[Property] = field(default_factory=list)
    quality: list[QualityRule] = field(default_factory=list)


# slaProperties odcr enforces. latency / freshness: the newest row is at most this old;
# retention: the oldest row is at most this old. Others (frequency, timeOfAvailability, ...) are documentation.
SLA_CHECKS = {"latency": "freshness", "freshness": "freshness", "retention": "retention"}

UNIT_SECONDS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
    "w": 604800, "wk": 604800, "week": 604800, "weeks": 604800,
    "mo": 2592000, "month": 2592000, "months": 2592000,
    "y": 31536000, "yr": 31536000, "year": 31536000, "years": 31536000,
}


def duration_seconds(text: Any) -> float:
    """'2h', '30 min', '1.5d', '45' (seconds) -> seconds."""
    import re

    if isinstance(text, (int, float)):
        return float(text)
    m = re.fullmatch(r"\s*([0-9]*\.?[0-9]+)\s*([A-Za-z]*)\s*", str(text))
    unit = (m.group(2).lower() if m else "") or "s"
    if not m or unit not in UNIT_SECONDS:
        raise ValueError(f"Not a duration: '{text}' (use e.g. 30m, 2h, 1d)")
    return float(m.group(1)) * UNIT_SECONDS[unit]


@dataclass
class SLA:
    """One enforced slaProperty: `value` fails the check; with `valueExt`, `value` warns and `valueExt` fails."""

    property: str  # latency | freshness | retention
    check: str  # freshness | retention
    value: float
    unit: str
    object_name: str
    column: str
    value_ext: float | None = None
    description: str | None = None

    @property
    def seconds(self) -> float:
        return self.value * UNIT_SECONDS[self.unit]

    @property
    def ext_seconds(self) -> float | None:
        return None if self.value_ext is None else self.value_ext * UNIT_SECONDS[self.unit]


@dataclass
class Contact:
    kind: str  # slack | teams | email | webhook | other
    target: str
    name: str | None = None


@dataclass
class Contract:
    id: str
    version: str
    name: str | None
    domain: str | None
    status: str | None
    owner: str | None
    schema: list[SchemaObject]
    contacts: list[Contact]
    raw: dict[str, Any]
    yaml_hash: str
    path: str | None = None
    sla: list[SLA] = field(default_factory=list)

    def object(self, name: str) -> SchemaObject:
        for obj in self.schema:
            if obj.name == name or obj.physical_name == name:
                return obj
        raise KeyError(f"Schema object '{name}' not found in contract {self.id}")


def _severity(item: dict[str, Any]) -> str:
    value = str(item.get("severity", "error")).lower()
    if value in ("warn", "warning", "minor", "low", "info"):
        return "warning"
    return "error"


def _parse_quality(items: Any, where: str, problems: list[str]) -> list[QualityRule]:
    rules: list[QualityRule] = []
    if items is None:
        return rules
    if not isinstance(items, list):
        problems.append(f"{where}.quality must be a list")
        return rules
    for i, item in enumerate(items):
        loc = f"{where}.quality[{i}]"
        if not isinstance(item, dict):
            problems.append(f"{loc} must be a mapping")
            continue
        rtype = str(item.get("type", "library"))
        comparator = next((c for c in COMPARATORS if c in item), None)
        threshold = item.get(comparator) if comparator else None
        metric = item.get("metric") or item.get("rule")
        rule = QualityRule(
            type=rtype,
            metric=LIBRARY_METRICS.get(metric, metric) if metric else None,
            query=item.get("query"),
            arguments=dict(item.get("arguments") or {}),
            comparator=comparator,
            threshold=threshold,
            unit=str(item.get("unit", "rows")),
            severity=_severity(item),
            name=item.get("name"),
            description=item.get("description"),
            engine=(str(item["engine"]).lower() if item.get("engine") else None),
            implementation=item.get("implementation"),
        )
        # ODCS 3.0 style: validValues given directly on the rule
        if "validValues" in item and "validValues" not in rule.arguments:
            rule.arguments["validValues"] = item["validValues"]
        if rtype == "library":
            if not rule.metric:
                problems.append(f"{loc}: library rule needs 'metric'")
            elif rule.metric not in LIBRARY_METRICS.values():
                problems.append(f"{loc}: unsupported metric '{metric}'")
            compared = rule.arguments.get("comparedTo")
            if compared is not None and (rule.metric not in TREND_METRICS or compared != "previousRuns"):
                problems.append(f"{loc}: comparedTo: previousRuns works with metrics "
                                f"{', '.join(TREND_METRICS)}")
            if rule.metric == "invalidValues" and not rule.arguments.get("validValues"):
                problems.append(f"{loc}: invalidValues needs arguments.validValues")
        elif rtype == "sql":
            if not rule.query:
                problems.append(f"{loc}: sql rule needs 'query'")
        elif rtype == "text":
            pass  # documented only, not executed
        elif rtype == "custom":
            if rule.engine and rule.implementation is None:
                problems.append(f"{loc}: custom rule with an engine needs 'implementation'")
        else:
            problems.append(f"{loc}: unknown quality type '{rtype}'")
        executable = rtype in ("library", "sql") or (rtype == "custom" and rule.engine)
        if executable and comparator is None:
            # ODCS default expectation for counts of bad rows is zero
            if rule.metric != "rowCount":
                rule.comparator, rule.threshold = "mustBe", 0
            else:
                problems.append(f"{loc}: rowCount needs a comparator such as mustBeGreaterThan")
        if comparator in ("mustBeBetween", "mustNotBeBetween"):
            if not (isinstance(threshold, list) and len(threshold) == 2):
                problems.append(f"{loc}: {comparator} needs a list of two numbers")
        rules.append(rule)
    return rules


def _contacts(doc: dict[str, Any]) -> list[Contact]:
    from .config import interpolate  # webhook URLs can come from env vars, keeping secrets out of Git
    from .notify import CHANNELS, channel_name

    contacts: list[Contact] = []
    for ch in interpolate(doc.get("support") or []):
        if not isinstance(ch, dict):
            continue
        tool = channel_name(ch.get("tool", ""))
        url = str(ch.get("url") or "")
        if tool == "email" or url.startswith("mailto:"):
            target = (url or str(ch.get("channel", ""))).replace("mailto:", "")
            if target:
                contacts.append(Contact("email", target, ch.get("channel")))
        elif tool in CHANNELS and tool != "console" and url:
            contacts.append(Contact(tool, url, ch.get("channel")))
    return contacts


def _element(text: str, objects: list[SchemaObject]) -> tuple[str, str] | None:
    """'orders.order_ts' (or just 'order_ts' with one object) -> (object name, column)."""
    parts = str(text).split(".")
    if len(parts) >= 2:
        obj, col = ".".join(parts[:-1]), parts[-1]
        for o in objects:
            if o.name == obj or o.physical_name == obj:
                return o.name, col
        return None
    if len(objects) == 1:
        return objects[0].name, parts[0]
    return None


def _parse_sla(doc: dict[str, Any], objects: list[SchemaObject], problems: list[str]) -> list[SLA]:
    out: list[SLA] = []
    items = doc.get("slaProperties") or []
    if not isinstance(items, list):
        problems.append("slaProperties must be a list")
        return out
    default = doc.get("slaDefaultElement")
    for i, item in enumerate(items):
        loc = f"slaProperties[{i}]"
        if not isinstance(item, dict):
            problems.append(f"{loc} must be a mapping")
            continue
        prop = str(item.get("property", ""))
        check = SLA_CHECKS.get(prop)
        if check is None:
            continue  # frequency, timeOfAvailability, ...: documentation only
        unit = str(item.get("unit", "d")).lower()
        if unit not in UNIT_SECONDS:
            problems.append(f"{loc}: unknown unit '{unit}' (use s, min, h, d, w, mo or y)")
            continue
        try:
            value = float(item["value"])
            value_ext = float(item["valueExt"]) if item.get("valueExt") not in (None, "") else None
        except (KeyError, TypeError, ValueError):
            problems.append(f"{loc}: {prop} needs a numeric value")
            continue
        element = item.get("element") or default
        target = _element(element, objects) if element else None
        if target is None:
            problems.append(f"{loc}: {prop} needs element: <object>.<column> (or slaDefaultElement)")
            continue
        if value_ext is not None and value_ext < value:
            problems.append(f"{loc}: valueExt (fail) must be >= value (warn)")
        out.append(SLA(prop, check, value, unit, target[0], target[1], value_ext, item.get("description")))
    return out


def _owner(doc: dict[str, Any]) -> str | None:
    team = doc.get("team")
    members = team.get("members") if isinstance(team, dict) else team
    for m in members or []:
        if isinstance(m, dict) and str(m.get("role", "")).lower() == "owner":
            return m.get("username") or m.get("name")
    return None


def parse_contract(doc: Any, path: str | None = None, text: str | None = None) -> Contract:
    problems: list[str] = []
    if not isinstance(doc, dict):
        raise ContractError("Contract must be a YAML mapping", ["root is not a mapping"])
    for key in ("apiVersion", "kind", "id", "version", "schema"):
        if key not in doc:
            problems.append(f"missing required field '{key}'")
    kind = doc.get("kind")
    if kind is not None and kind not in SUPPORTED_KINDS:
        problems.append(f"kind must be DataContract, got '{kind}'")
    api = str(doc.get("apiVersion", ""))
    if api and not api.lstrip("v").startswith("3"):
        problems.append(f"apiVersion '{api}' is not ODCS v3")

    objects: list[SchemaObject] = []
    schema = doc.get("schema") or []
    if not isinstance(schema, list):
        problems.append("schema must be a list of objects")
        schema = []
    for i, obj in enumerate(schema):
        where = f"schema[{i}]"
        if not isinstance(obj, dict) or not obj.get("name"):
            problems.append(f"{where} needs a name")
            continue
        props: list[Property] = []
        for j, p in enumerate(obj.get("properties") or []):
            pw = f"{where}.properties[{j}]"
            if not isinstance(p, dict) or not p.get("name"):
                problems.append(f"{pw} needs a name")
                continue
            props.append(
                Property(
                    name=str(p["name"]),
                    logical_type=p.get("logicalType"),
                    physical_type=p.get("physicalType"),
                    required=bool(p.get("required", False)),
                    unique=bool(p.get("unique", False)),
                    primary_key=bool(p.get("primaryKey", False)),
                    quality=_parse_quality(p.get("quality"), pw, problems),
                    classification=(str(p["classification"]).strip().lower()
                                    if p.get("classification") not in (None, "") else None),
                )
            )
        objects.append(
            SchemaObject(
                name=str(obj["name"]),
                physical_name=str(obj.get("physicalName") or obj["name"]),
                properties=props,
                quality=_parse_quality(obj.get("quality"), where, problems),
            )
        )
    sla = _parse_sla(doc, objects, problems)
    from .policy import PolicyError, contract_settings

    try:
        settings = contract_settings(doc)
    except PolicyError as exc:
        problems.append(str(exc))
        settings = {}
    ceiling = settings.get("max_classification")
    if ceiling:
        # a contract for shared data must not itself list columns above its ceiling (default ladder)
        from .policy import CLASSIFICATION_LEVELS, classification_rank

        top = classification_rank(ceiling, CLASSIFICATION_LEVELS)
        for obj in objects:
            for prop in obj.properties:
                rank = classification_rank(prop.classification, CLASSIFICATION_LEVELS)
                if top is not None and rank is not None and rank > top:
                    problems.append(f"{obj.name}.{prop.name}: classification '{prop.classification}' is above "
                                    f"odcr.maxClassification '{ceiling}'; leave the column out of shared data")
    if problems:
        raise ContractError(f"Invalid contract {path or ''}".strip(), problems)

    raw_text = text if text is not None else yaml.safe_dump(doc, sort_keys=True)
    return Contract(
        id=str(doc["id"]),
        version=str(doc["version"]),
        name=doc.get("name"),
        domain=doc.get("domain"),
        status=doc.get("status"),
        owner=_owner(doc),
        schema=objects,
        contacts=_contacts(doc),
        raw=doc,
        yaml_hash=hashlib.sha256(raw_text.encode("utf-8")).hexdigest(),
        path=path,
        sla=sla,
    )


def load_contract(path: str | Path) -> Contract:
    p = Path(path)
    if not p.exists():
        raise ContractError(f"Contract file not found: {p}")
    text = p.read_text(encoding="utf-8")
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ContractError(f"Contract is not valid YAML: {exc}") from exc
    return parse_contract(doc, path=str(p), text=text)
