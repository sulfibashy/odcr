"""IBM Netezza adapter (nzpy, IBM's pure-Python driver). Netezza Performance Server on-premise and NPS on
cloud (IBM Cloud Pak for Data, AWS, Azure). TLS with `security_level` 2 or 3 and `ssl_ca`.

Unquoted names are upper case in Netezza; odcr quotes only where needed. Meta tables are created in the
current schema with the prefix odcr_meta_, distributed on random.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from .base import Adapter


class NetezzaAdapter(Adapter):
    dialect = "netezza"
    driver = "nzpy"
    paramstyle = "qmark"
    quote_policy = "needed"
    meta_in_current_schema = True
    default_schema_sql = "SELECT CURRENT_SCHEMA"
    ignore_errors = ("already exists",)

    def _connect(self) -> Any:
        try:
            import nzpy
        except ImportError as exc:  # pragma: no cover
            raise ImportError("Netezza support needs: pip install odcr-netezza") from exc
        o = self.options
        kwargs: dict[str, Any] = {"user": o.get("user") or o.get("username"), "host": o.get("host", "localhost"),
                                  "port": int(o.get("port", 5480)), "database": o.get("database"),
                                  "password": o.get("password"),
                                  "securityLevel": int(o.get("security_level", 1)), "logLevel": 0}
        if o.get("ssl_ca"):
            kwargs["ssl"] = {"ca_certs": o["ssl_ca"]}
        conn = nzpy.connect(**kwargs)
        conn.autocommit = True
        if o.get("schema"):
            cur = conn.cursor()
            cur.execute(f"SET SCHEMA {self.quote(o['schema'])}")
            cur.close()
        return conn

    def literal(self, value: Any) -> str:
        if isinstance(value, dt.datetime):
            return f"CAST('{value.strftime('%Y-%m-%d %H:%M:%S.%f')}' AS TIMESTAMP)"
        if isinstance(value, dt.date):
            return f"CAST('{value.isoformat()}' AS DATE)"
        return super().literal(value)

    def columns(self, name: str) -> dict[str, str]:
        if self.is_raw(name):
            return self.raw_columns(name)
        schema, table = self.split_name(name)
        rows = self.fetchall("SELECT ATTNAME, FORMAT_TYPE FROM _V_RELATION_COLUMN WHERE UPPER(SCHEMA) = UPPER(?) "
                             "AND UPPER(NAME) = UPPER(?) ORDER BY ATTNUM", [schema, table])
        return {str(c).lower(): str(t).lower() for c, t in rows}

    def drop_table(self, name: str) -> None:
        try:
            self.execute(f"DROP TABLE {self.qualify(name)} IF EXISTS")  # Netezza puts IF EXISTS last
        except Exception:  # noqa: BLE001
            self._rollback()

    def create_table_sql(self, table: str, columns_sql: str) -> str:
        return f"CREATE TABLE {table} ({columns_sql}) DISTRIBUTE ON RANDOM"

    def sample_table_sql(self, table: str, columns_sql: str) -> str:
        return self.create_table_sql(table, columns_sql)

    def meta_types(self) -> dict[str, str]:
        return {**super().meta_types(), "num": "DOUBLE PRECISION"}
