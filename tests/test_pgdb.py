import contextlib
from pathlib import Path

import psycopg
import pytest

from odoo_ci.config import PostgresConfig
from odoo_ci.pgdb import PgAdmin, namespace

pytestmark = pytest.mark.pg


@pytest.fixture
def pg(tmp_path):
    admin = PgAdmin(PostgresConfig(), tmp_path / "odoo")
    yield admin
    for db in admin.list("odooci_pgtest_"):
        admin.drop(db)


def test_namespace_tags_one_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tag = namespace(tmp_path / "data")
    assert len(tag) == 8 and tag == namespace(Path("data")) == namespace(tmp_path / "x" / ".." / "data")
    assert namespace(tmp_path / "other") != tag


def connect(db):
    return psycopg.connect(PostgresConfig().conninfo(db), autocommit=True)


def test_refuses_databases_odoo_ci_does_not_own(pg):
    for call in (lambda: pg.drop("postgres"), lambda: pg.clone("odooci_x", "prod"),
                 lambda: pg.rename("prod", "odooci_x"), lambda: pg.create_empty("mydb")):
        with pytest.raises(ValueError, match="refusing"):
            call()


def test_create_clone_rename_drop_carry_the_filestore(pg):
    pg.create_empty("odooci_pgtest_a")
    with connect("odooci_pgtest_a") as conn:
        conn.execute("CREATE TABLE t (x int)")
        conn.execute("INSERT INTO t VALUES (42)")
    (pg.filestore("odooci_pgtest_a") / "ab").mkdir(parents=True)
    (pg.filestore("odooci_pgtest_a") / "ab" / "file").write_text("data")

    pg.clone("odooci_pgtest_a", "odooci_pgtest_b")
    assert (pg.filestore("odooci_pgtest_b") / "ab" / "file").read_text() == "data"
    with connect("odooci_pgtest_b") as conn:
        assert conn.execute("SELECT x FROM t").fetchone() == (42,)

    pg.rename("odooci_pgtest_b", "odooci_pgtest_c")
    assert not pg.exists("odooci_pgtest_b") and pg.exists("odooci_pgtest_c")
    assert pg.filestore("odooci_pgtest_c").exists() and not pg.filestore("odooci_pgtest_b").exists()
    assert set(pg.list("odooci_pgtest_")) == {"odooci_pgtest_a", "odooci_pgtest_c"}

    pg.drop("odooci_pgtest_c")
    assert not pg.exists("odooci_pgtest_c") and not pg.filestore("odooci_pgtest_c").exists()


def test_drop_disconnects_open_sessions(pg):
    pg.create_empty("odooci_pgtest_busy")
    conn = connect("odooci_pgtest_busy")
    pg.drop("odooci_pgtest_busy")
    assert not pg.exists("odooci_pgtest_busy")
    with contextlib.suppress(Exception):
        conn.close()
