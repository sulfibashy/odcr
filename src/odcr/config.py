"""Framework configuration (odcr.yaml) with ${ENV_VAR} and ${ENV_VAR:-default} interpolation."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .meta import DEFAULT_META_SCHEMA

_ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_FILE = re.compile(r"\$\{file:([^}]+)\}")
_KEYRING = re.compile(r"\$\{keyring:([^}]+)\}")
KEYRING_SERVICE = "odcr"


def keyring_get(name: str) -> str:
    """A secret from the OS keychain (macOS Keychain, Windows Credential Manager, Secret Service on Linux)."""
    import warnings

    try:
        import keyring
    except ImportError:
        warnings.warn(f"${{keyring:{name}}} needs: pip install 'odcr[keyring]'", stacklevel=2)
        return ""
    value = keyring.get_password(KEYRING_SERVICE, name)
    if value is None:  # not fatal: only the connection or channel that uses it will fail
        warnings.warn(f"secret '{name}' is not in the OS keychain; store it with: odcr secret set {name}",
                      stacklevel=2)
        return ""
    return value


class ConfigError(ValueError):
    pass


def interpolate(value: Any) -> Any:
    """Resolve ${VAR}, ${VAR:-default}, ${file:/path/to/secret} (Docker / Kubernetes secrets) and
    ${keyring:NAME} (the OS keychain; store with `odcr secret set NAME`)."""
    if isinstance(value, str):
        value = _FILE.sub(lambda m: Path(os.path.expanduser(m.group(1))).read_text(encoding="utf-8").strip(), value)
        value = _KEYRING.sub(lambda m: keyring_get(m.group(1).strip()), value)
        def sub(m: re.Match[str]) -> str:
            name, default = m.group(1), m.group(2)
            value = os.environ.get(name)
            if default is not None:  # ${VAR:-default}: like the shell, an empty value also uses the default
                return value if value else default
            return value or ""
        return _ENV.sub(sub, value)
    if isinstance(value, dict):
        return {k: interpolate(v) for k, v in value.items()}
    if isinstance(value, list):
        return [interpolate(v) for v in value]
    return value


@dataclass
class Config:
    connections: dict[str, dict[str, Any]] = field(default_factory=dict)
    meta_schema: str = DEFAULT_META_SCHEMA
    notifications: dict[str, Any] = field(default_factory=dict)
    on_fail: str = "quarantine"  # quarantine | log
    meta_connection: str | None = None  # store meta tables on another connection (e.g. for read-only sources)
    contracts: dict[str, Any] = field(default_factory=lambda: {"path": "contracts"})
    # every contract source, in order; `contracts` is the first. Several sources let one project read, say,
    # source contracts from the bronze team's repository and data product contracts from another.
    contract_sources: list[dict[str, Any]] = field(default_factory=list)
    base_dir: Path = field(default_factory=Path.cwd)
    environment: str | None = None  # selects one of `policies`, e.g. dev | test | prod
    policies: dict[str, dict[str, Any]] = field(default_factory=dict)
    schema_checks: dict[str, str] = field(default_factory=dict)  # default severities of schema checks
    classification_levels: tuple[str, ...] = ()  # data classification ladder, least sensitive first

    def connection(self, name: str) -> dict[str, Any]:
        if name not in self.connections:
            known = ", ".join(sorted(self.connections)) or "none"
            raise ConfigError(f"Connection '{name}' not found in config (known: {known})")
        return dict(self.connections[name])

    @property
    def notify_on(self) -> list[str]:
        return [str(s).lower() for s in self.notifications.get("notify_on", ["fail"])]

    @property
    def platform_team(self) -> list[dict[str, Any]]:
        return list(self.notifications.get("platform_team") or [])


def parse_config(doc: dict[str, Any] | None, base_dir: Path | None = None) -> Config:
    doc = interpolate(doc or {})
    if not isinstance(doc, dict):
        raise ConfigError("Config must be a YAML mapping")
    conns = doc.get("connections") or {}
    if not isinstance(conns, dict):
        raise ConfigError("connections must be a mapping of name -> settings")
    for name, c in conns.items():
        if not isinstance(c, dict) or "type" not in c:
            raise ConfigError(f"connection '{name}' needs a 'type'")
    meta = doc.get("meta") or {}
    raw_contracts = doc.get("contracts") or {"path": "contracts"}
    raw_list = raw_contracts if isinstance(raw_contracts, list) else [raw_contracts]
    sources: list[dict[str, Any]] = []
    for i, item in enumerate(raw_list):
        spec = {"path": item} if isinstance(item, str) else item
        if not isinstance(spec, dict) or not (spec.get("path") or spec.get("git")):
            raise ConfigError(f"contracts[{i}] needs a 'path' or a 'git' URL")
        sources.append(dict(spec))
    names = [str(s["name"]) for s in sources if s.get("name")]
    if len(names) != len(set(names)):
        raise ConfigError("contracts: source names must be unique")
    contracts = sources[0]
    if meta.get("connection") and meta["connection"] not in conns:
        raise ConfigError(f"meta.connection '{meta['connection']}' is not a defined connection")
    from .policy import PolicyError, classification_levels, environment_policy, schema_settings

    raw_policies = doc.get("policies") or {}
    if not isinstance(raw_policies, dict):
        raise ConfigError("policies must be a mapping of environment -> settings")
    try:
        policies = {str(k): environment_policy(v, f"policies.{k}") for k, v in raw_policies.items()}
        schema_checks = schema_settings(doc.get("schema_checks"), "schema_checks")
        levels = classification_levels(doc.get("classification_levels"))
    except PolicyError as exc:
        raise ConfigError(str(exc)) from exc
    environment = doc.get("environment")
    environment = str(environment) if environment not in (None, "") else None
    if environment and policies and environment not in policies:
        raise ConfigError(f"environment '{environment}' has no entry under policies "
                          f"(known: {', '.join(sorted(policies))})")
    return Config(
        connections=conns,
        meta_schema=str(meta.get("schema", DEFAULT_META_SCHEMA)),
        notifications=doc.get("notifications") or {},
        on_fail=str(doc.get("on_fail", "quarantine")),
        meta_connection=meta.get("connection"),
        contracts=contracts,
        contract_sources=sources,
        base_dir=base_dir or Path.cwd(),
        environment=environment,
        policies=policies,
        schema_checks=schema_checks,
        classification_levels=levels,
    )


def load_dotenv(path: Path) -> None:
    """Load KEY=value lines from a .env file into the environment (existing variables win)."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def load_config(path: str | Path | None) -> Config:
    if path is None:
        for candidate in ("odcr.yaml", "odcr.yml"):
            if Path(candidate).exists():
                path = candidate
                break
        else:
            return Config()
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"Config file not found: {p}")
    load_dotenv(p.resolve().parent / ".env")
    return parse_config(yaml.safe_load(p.read_text(encoding="utf-8")), base_dir=p.resolve().parent)
