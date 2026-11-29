"""What stops the pipeline and what only alerts.

Two decisions, made in the contract (by its owners) and in odcr.yaml (per environment):

* mode: `enforce` (failed checks stop the pipeline) or `observe` (they are reported as warnings and alerted,
  but never stop anything: for rolling out new contracts and for dev / test environments);
* the severity of the schema checks: missing columns, type mismatches and columns outside the contract,
  each `error`, `warning` or `ignore`.

Mode, highest priority first: `odcr run --mode`; the contract's `customProperties` `odcr.mode`; contract
`status: draft` or `proposed` (observe); the environment's policy in odcr.yaml; enforce.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MODES = ("enforce", "observe")
SEVERITIES = ("error", "warning", "ignore")
SCHEMA_CHECKS = {"missing_columns": "error", "type_mismatch": "error", "extra_columns": "warning"}
# contract customProperties -> schema check
CONTRACT_KEYS = {"odcr.missingColumns": "missing_columns", "odcr.typeMismatch": "type_mismatch",
                 "odcr.extraColumns": "extra_columns"}
OBSERVE_STATUSES = ("draft", "proposed")


class PolicyError(ValueError):
    pass


@dataclass
class Policy:
    mode: str = "enforce"
    fail_on_warn: bool = False
    schema: dict[str, str] = field(default_factory=lambda: dict(SCHEMA_CHECKS))
    reason: str = "default"

    @property
    def observe(self) -> bool:
        return self.mode == "observe"


def _check(value: Any, allowed: tuple[str, ...], where: str) -> str:
    text = str(value).strip().lower()
    if text not in allowed:
        raise PolicyError(f"{where}: '{value}' is not one of {', '.join(allowed)}")
    return text


def schema_settings(doc: Any, where: str) -> dict[str, str]:
    if doc in (None, ""):
        return {}
    if not isinstance(doc, dict):
        raise PolicyError(f"{where} must be a mapping of check -> error | warning | ignore")
    out = {}
    for key, value in doc.items():
        if key not in SCHEMA_CHECKS:
            raise PolicyError(f"{where}: unknown check '{key}' (use {', '.join(SCHEMA_CHECKS)})")
        out[key] = _check(value, SEVERITIES, f"{where}.{key}")
    return out


def environment_policy(doc: Any, where: str) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise PolicyError(f"{where} must be a mapping (mode, fail_on_warn, schema_checks)")
    unknown = set(doc) - {"mode", "fail_on_warn", "schema_checks"}
    if unknown:
        raise PolicyError(f"{where}: unknown setting(s) {', '.join(sorted(unknown))}")
    out: dict[str, Any] = {}
    if "mode" in doc:
        out["mode"] = _check(doc["mode"], MODES, f"{where}.mode")
    if "fail_on_warn" in doc:
        out["fail_on_warn"] = str(doc["fail_on_warn"]).lower() in ("true", "yes", "1")
    out["schema_checks"] = schema_settings(doc.get("schema_checks"), f"{where}.schema_checks")
    return out


def contract_settings(raw: dict[str, Any]) -> dict[str, str]:
    """odcr.* customProperties of a contract, validated."""
    out: dict[str, str] = {}
    for item in raw.get("customProperties") or []:
        if not isinstance(item, dict) or not str(item.get("property", "")).startswith("odcr."):
            continue
        key, value = str(item["property"]), item.get("value")
        if key == "odcr.mode":
            out["mode"] = _check(value, MODES, "customProperties odcr.mode")
        elif key in CONTRACT_KEYS:
            out[CONTRACT_KEYS[key]] = _check(value, SEVERITIES, f"customProperties {key}")
        else:
            known = ", ".join(["odcr.mode", *CONTRACT_KEYS])
            raise PolicyError(f"customProperties: unknown property '{key}' (odcr understands {known})")
    return out


def resolve(contract: Any, config: Any, mode: str | None = None) -> Policy:
    """The policy for one run of one contract."""
    env_name = getattr(config, "environment", None)
    env = (getattr(config, "policies", None) or {}).get(env_name, {}) if env_name else {}
    settings = contract_settings(contract.raw)

    schema = dict(SCHEMA_CHECKS)
    schema.update(getattr(config, "schema_checks", None) or {})
    schema.update(env.get("schema_checks") or {})
    schema.update({k: v for k, v in settings.items() if k in SCHEMA_CHECKS})

    status = str(contract.status or "").lower()
    if mode:
        chosen, reason = _check(mode, MODES, "--mode"), "command line"
    elif "mode" in settings:
        chosen, reason = settings["mode"], "contract (odcr.mode)"
    elif status in OBSERVE_STATUSES:
        chosen, reason = "observe", f"contract status {status}"
    elif env.get("mode"):
        chosen, reason = env["mode"], f"environment {env_name}"
    else:
        chosen, reason = "enforce", "default"
    return Policy(chosen, bool(env.get("fail_on_warn", False)), schema, reason)
