"""Compare two versions of a contract and say which changes break its consumers.

A contract is a promise to the people who read the data. Weakening that promise is a breaking change and needs a
new major version; adding to it is a minor change. `odcr diff` reports both and fails when a breaking change comes
without a major version bump, so CI can stop it before consumers find out.

Breaking: an object or column removed, a physical name or type changed, `required`, `unique` or `primaryKey`
dropped, a column classified as more sensitive, new allowed values, a quality rule removed, a freshness or
retention promise loosened.
Minor: an object or column added, a guarantee added or tightened, a rule added.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

BREAKING, MINOR, INFO = "breaking", "minor", "info"


@dataclass
class Change:
    level: str  # breaking | minor | info
    where: str
    message: str

    def __str__(self) -> str:
        return f"[{self.level}] {self.where}: {self.message}"


@dataclass
class DiffResult:
    old_version: str
    new_version: str
    changes: list[Change]

    @property
    def breaking(self) -> list[Change]:
        return [c for c in self.changes if c.level == BREAKING]

    @property
    def minor(self) -> list[Change]:
        return [c for c in self.changes if c.level == MINOR]

    @property
    def problems(self) -> list[str]:
        """Version bumps the changes require but that are missing."""
        old, new = _semver(self.old_version), _semver(self.new_version)
        if old is None or new is None:
            return [] if not self.breaking else [
                f"breaking changes, but versions '{self.old_version}' -> '{self.new_version}' are not semantic"]
        out = []
        if self.breaking and new[0] <= old[0]:
            out.append(f"{len(self.breaking)} breaking change(s) need a new major version "
                       f"({self.old_version} -> {old[0] + 1}.0.0)")
        elif self.minor and new <= old:
            out.append(f"changes need a new version ({self.old_version} -> {old[0]}.{old[1] + 1}.0)")
        return out

    @property
    def ok(self) -> bool:
        return not self.problems

    def summary(self) -> str:
        lines = [f"Contract {self.old_version} -> {self.new_version}: "
                 + ("no changes" if not self.changes else
                    f"{len(self.breaking)} breaking, {len(self.minor)} minor, "
                    f"{len(self.changes) - len(self.breaking) - len(self.minor)} info")]
        lines += [f"  {c}" for c in self.changes]
        lines += [f"  error: {p}" for p in self.problems]
        return "\n".join(lines)


def _semver(text: Any) -> tuple[int, int, int] | None:
    m = re.match(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?", str(text or "").strip())
    return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0)) if m else None


def _by_name(items: Any) -> dict[str, dict[str, Any]]:
    return {str(i["name"]): i for i in items or [] if isinstance(i, dict) and i.get("name")}


def _rule_key(rule: dict[str, Any], i: int) -> str:
    if rule.get("name"):
        return str(rule["name"])
    return str(rule.get("metric") or rule.get("rule") or rule.get("type") or "rule") + f"#{i}"


def _valid_values(rule: dict[str, Any]) -> list[Any] | None:
    args = rule.get("arguments") or {}
    values = args.get("validValues", rule.get("validValues"))
    return list(values) if isinstance(values, list) else None


def _rules(where: str, old: Any, new: Any, out: list[Change]) -> None:
    old_r = {_rule_key(r, i): r for i, r in enumerate(old or []) if isinstance(r, dict)}
    new_r = {_rule_key(r, i): r for i, r in enumerate(new or []) if isinstance(r, dict)}
    for key in old_r.keys() - new_r.keys():
        out.append(Change(BREAKING, where, f"quality rule '{key}' removed"))
    for key in new_r.keys() - old_r.keys():
        out.append(Change(MINOR, where, f"quality rule '{key}' added"))
    for key in old_r.keys() & new_r.keys():
        a, b = old_r[key], new_r[key]
        va, vb = _valid_values(a), _valid_values(b)
        if va is not None and vb is not None:
            added = [v for v in vb if v not in va]
            removed = [v for v in va if v not in vb]
            if added:
                out.append(Change(BREAKING, where, f"rule '{key}' allows new values {added}"))
            if removed:
                out.append(Change(MINOR, where, f"rule '{key}' no longer allows {removed}"))
        if str(a.get("severity", "error")) != str(b.get("severity", "error")):
            level = BREAKING if str(b.get("severity", "error")) == "warning" else MINOR
            out.append(Change(level, where, f"rule '{key}' severity {a.get('severity', 'error')} -> "
                                            f"{b.get('severity', 'error')}"))
        elif {k: v for k, v in a.items() if k not in ("description",)} != \
                {k: v for k, v in b.items() if k not in ("description",)} and va == vb:
            out.append(Change(INFO, where, f"rule '{key}' changed; check that it is not weaker"))


def _flag(where: str, name: str, old: dict[str, Any], new: dict[str, Any], out: list[Change]) -> None:
    a, b = bool(old.get(name, False)), bool(new.get(name, False))
    if a and not b:
        out.append(Change(BREAKING, where, f"{name} dropped"))
    elif b and not a:
        out.append(Change(MINOR, where, f"{name} added"))


def _classification(where: str, old: dict[str, Any], new: dict[str, Any], levels: tuple[str, ...],
                    out: list[Change]) -> None:
    a = str(old.get("classification") or "").lower() or None
    b = str(new.get("classification") or "").lower() or None
    if a == b:
        return
    ra = levels.index(a) if a in levels else None
    rb = levels.index(b) if b in levels else None
    if ra is not None and rb is not None and rb < ra:
        out.append(Change(MINOR, where, f"classification {a} -> {b} (less sensitive)"))
    elif a is None and b is not None:
        out.append(Change(MINOR, where, f"classified as {b}"))
    else:
        out.append(Change(BREAKING, where, f"classification {a or 'none'} -> {b or 'none'}: consumers may lose "
                                           "access"))


def _sla(old: dict[str, Any], new: dict[str, Any], out: list[Change]) -> None:
    from .contract import duration_seconds

    def items(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {f"{i.get('property')}:{i.get('element') or doc.get('slaDefaultElement') or ''}": i
                for i in doc.get("slaProperties") or [] if isinstance(i, dict) and i.get("property")}

    a, b = items(old), items(new)
    for key in a.keys() - b.keys():
        out.append(Change(BREAKING, "slaProperties", f"{key.split(':')[0]} promise removed"))
    for key in b.keys() - a.keys():
        out.append(Change(MINOR, "slaProperties", f"{key.split(':')[0]} promise added"))
    for key in a.keys() & b.keys():
        for field_ in ("value", "valueExt"):
            if a[key].get(field_) is None or b[key].get(field_) is None:
                continue
            try:
                sa = duration_seconds(f"{a[key][field_]}{a[key].get('unit', 'd')}")
                sb = duration_seconds(f"{b[key][field_]}{b[key].get('unit', 'd')}")
            except (ValueError, TypeError):
                continue
            prop = key.split(":")[0]
            if sb > sa:
                out.append(Change(BREAKING, "slaProperties", f"{prop} {field_} loosened "
                                  f"({a[key][field_]}{a[key].get('unit', '')} -> {b[key][field_]}"
                                  f"{b[key].get('unit', '')})"))
            elif sb < sa:
                out.append(Change(MINOR, "slaProperties", f"{prop} {field_} tightened"))


def diff_contracts(old: dict[str, Any], new: dict[str, Any],
                   levels: tuple[str, ...] | None = None) -> DiffResult:
    """Changes from `old` to `new` (parsed contract documents), from the consumers' point of view."""
    from .policy import CLASSIFICATION_LEVELS

    levels = levels or CLASSIFICATION_LEVELS
    out: list[Change] = []
    if str(old.get("id")) != str(new.get("id")):
        out.append(Change(BREAKING, "contract", f"id {old.get('id')} -> {new.get('id')}"))
    if old.get("apiVersion") != new.get("apiVersion"):
        out.append(Change(INFO, "contract", f"apiVersion {old.get('apiVersion')} -> {new.get('apiVersion')}"))
    old_o, new_o = _by_name(old.get("schema")), _by_name(new.get("schema"))
    for name in old_o.keys() - new_o.keys():
        out.append(Change(BREAKING, name, "object removed"))
    for name in new_o.keys() - old_o.keys():
        out.append(Change(MINOR, name, "object added"))
    for name in sorted(old_o.keys() & new_o.keys()):
        a, b = old_o[name], new_o[name]
        if (a.get("physicalName") or name) != (b.get("physicalName") or name):
            out.append(Change(BREAKING, name, f"physicalName {a.get('physicalName')} -> {b.get('physicalName')}"))
        _rules(name, a.get("quality"), b.get("quality"), out)
        old_p, new_p = _by_name(a.get("properties")), _by_name(b.get("properties"))
        for col in sorted(old_p.keys() - new_p.keys()):
            out.append(Change(BREAKING, f"{name}.{col}", "column removed"))
        for col in sorted(new_p.keys() - old_p.keys()):
            out.append(Change(MINOR, f"{name}.{col}", "column added"))
        for col in sorted(old_p.keys() & new_p.keys()):
            pa, pb, where = old_p[col], new_p[col], f"{name}.{col}"
            for key in ("logicalType", "physicalType"):
                if pa.get(key) and pb.get(key) and str(pa[key]).lower() != str(pb[key]).lower():
                    out.append(Change(BREAKING, where, f"{key} {pa[key]} -> {pb[key]}"))
            for flag in ("required", "unique", "primaryKey"):
                _flag(where, flag, pa, pb, out)
            _classification(where, pa, pb, levels, out)
            _rules(where, pa.get("quality"), pb.get("quality"), out)
    _sla(old, new, out)
    order = {BREAKING: 0, MINOR: 1, INFO: 2}
    out.sort(key=lambda c: (order[c.level], c.where))
    return DiffResult(str(old.get("version", "")), str(new.get("version", "")), out)


def load_doc(path: str | Path) -> dict[str, Any]:
    doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"{path} is not a contract (expected a YAML mapping)")
    return doc


def doc_at_ref(path: str | Path, ref: str) -> dict[str, Any] | None:
    """The contract file as it was at a Git ref (branch, tag, commit); None when it did not exist there."""
    p = Path(path).resolve()
    top = subprocess.run(["git", "-C", str(p.parent), "rev-parse", "--show-toplevel"], capture_output=True,
                         text=True)
    if top.returncode != 0:
        raise ValueError(f"{path} is not in a Git repository")
    rel = p.relative_to(Path(top.stdout.strip())).as_posix()
    shown = subprocess.run(["git", "-C", top.stdout.strip(), "show", f"{ref}:{rel}"], capture_output=True,
                           text=True)
    if shown.returncode != 0:
        return None
    doc = yaml.safe_load(shown.stdout)
    return doc if isinstance(doc, dict) else None
