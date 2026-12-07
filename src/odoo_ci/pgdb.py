"""PostgreSQL and filestore operations, restricted to odoo-ci's own `odooci_*` databases."""
from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import psycopg
from psycopg import sql

from .config import PostgresConfig
from .priority import low_priority_prefix

PREFIX = "odooci_"


def namespace(data_dir: Path) -> str:
    """The tag in the names of one data dir's run and template databases: another odoo-ci on
    the same PostgreSQL (a second config, the test suite) never shares or drops them."""
    return hashlib.sha256(str(Path(data_dir).expanduser().resolve()).encode()).hexdigest()[:8]


class PgAdmin:
    def __init__(self, pg: PostgresConfig, odoo_data_dir: Path):
        self.pg = pg
        self.filestore_root = odoo_data_dir / "filestore"

    def _connect(self, dbname: str = "postgres") -> psycopg.Connection:
        return psycopg.connect(self.pg.conninfo(dbname), autocommit=True)

    @staticmethod
    def _guard(*names: str) -> None:
        for name in names:
            if not name.startswith(PREFIX):
                raise ValueError(f"refusing to touch database {name!r}: not created by odoo-ci")

    def filestore(self, db: str) -> Path:
        return self.filestore_root / db

    def exists(self, db: str) -> bool:
        with self._connect() as conn:
            return conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,)).fetchone() is not None

    def list(self, prefix: str = PREFIX) -> list[str]:
        pattern = prefix.replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%") + "%"
        with self._connect() as conn:
            rows = conn.execute("SELECT datname FROM pg_database WHERE datname LIKE %s ESCAPE '\\' "
                                "ORDER BY datname", (pattern,)).fetchall()
        return [r[0] for r in rows]

    def create_empty(self, db: str) -> None:
        self._guard(db)
        with self._connect() as conn:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))

    def drop(self, db: str) -> None:
        self._guard(db)
        with self._connect() as conn:
            conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                         "WHERE datname = %s AND pid <> pg_backend_pid()", (db,))
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db)))
        shutil.rmtree(self.filestore(db), ignore_errors=True)

    def clone(self, src: str, dst: str, *, low_priority: bool = False) -> None:
        """`dst` as a copy of `src`, its filestore too (`low_priority`: copied niced, the background lane's)."""
        self._guard(src, dst)
        self.drop(dst)
        with self._connect() as conn:
            conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(dst), sql.Identifier(src)))
        if self.filestore(src).is_dir():
            self.filestore_root.mkdir(parents=True, exist_ok=True)
            prefix = low_priority_prefix() if low_priority else []
            subprocess.run([*prefix, "cp", "-a", "--reflink=auto", str(self.filestore(src)), str(self.filestore(dst))],
                           check=True)

    def rename(self, src: str, dst: str) -> None:
        self._guard(src, dst)
        self.drop(dst)
        with self._connect() as conn:
            conn.execute(sql.SQL("ALTER DATABASE {} RENAME TO {}").format(
                sql.Identifier(src), sql.Identifier(dst)))
        if self.filestore(src).is_dir():
            self.filestore(src).rename(self.filestore(dst))

    def set_base_url_port(self, db: str, port: int) -> None:
        """Point `web.base.url` at the Odoo that tests `db` on `port`. Odoo writes
        http://localhost:<its http_port> when it creates a database. Runbot installs and tests on
        one port (8069), but odoo-ci installs templates on 8069 and runs each worker on its own
        port, so tests building URLs from `config['http_port']` would fail only here. A URL a module
        set on purpose (any other form) stays, as on runbot."""
        self._guard(db)
        with self._connect(db) as conn:
            if conn.execute("SELECT to_regclass('ir_config_parameter')").fetchone()[0] is None:
                return
            conn.execute("UPDATE ir_config_parameter SET value = %s "
                         "WHERE key = 'web.base.url' AND value ~ '^http://localhost:[0-9]+$'",
                         (f"http://localhost:{port}",))

    def installed_modules(self, db: str) -> list[str]:
        with self._connect(db) as conn:
            rows = conn.execute("SELECT name FROM ir_module_module WHERE state = 'installed' "
                                "ORDER BY name").fetchall()
        return [r[0] for r in rows]
