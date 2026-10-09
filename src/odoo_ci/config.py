"""User configuration: ~/.config/odoo-ci/config.toml."""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from psycopg.conninfo import make_conninfo

from .errors import ConfigError

CONFIG_PATH = Path(os.environ.get("ODOOCI_CONFIG", "~/.config/odoo-ci/config.toml")).expanduser()
SUPPORTED_VERSION = re.compile(r"^(1[6-9]|[2-9]\d)\.0$")
SOURCE_PREFIXES = {"enterprise": "enterprise", "design-themes": "design-themes"}
# Known-broken tests psxrunbot excludes, per version (seen in its build logs, 2026-10-01).
# Used when a version's config has no `exclude_tests` key; `exclude_tests = []` means none.
DEFAULT_EXCLUDE_TESTS: dict[str, tuple[str, ...]] = {
    "18.0": (
        "-.test_unit_desktop[@html_editor/toolbar/should not close cropper while loading media]",
        "-.test_unit_mobile[@html_editor/toolbar/should not close cropper while loading media]",
        "-/stock/tests/test_report_tours.py:TestStockReportTour.test_context_from_warehouse_filter",
    ),
}


@dataclass(frozen=True)
class SourceRepo:
    name: str
    path: Path
    branch: str


@dataclass(frozen=True)
class VersionConfig:
    version: str
    venv: Path
    sources: dict[str, SourceRepo]
    exclude_tests: tuple[str, ...] = ()

    @property
    def python(self) -> Path:
        return self.venv / "bin" / "python"


@dataclass(frozen=True)
class PostgresConfig:
    host: str | None = None
    port: int | None = None
    user: str | None = None
    password: str | None = None

    def conninfo(self, dbname: str = "postgres") -> str:
        params = {"dbname": dbname, "host": self.host, "port": self.port,
                  "user": self.user, "password": self.password}
        return make_conninfo(**{k: v for k, v in params.items() if v is not None})

    def odoo_args(self) -> list[str]:
        args: list[str] = []
        for flag, value in (("--db_host", self.host), ("--db_port", self.port),
                            ("--db_user", self.user), ("--db_password", self.password)):
            if value is not None:
                args += [flag, str(value)]
        return args


@dataclass(frozen=True)
class Config:
    data_dir: Path
    workers: int
    daemon_port: int
    http_port_base: int
    run_timeout: int
    max_templates: int
    fetch_interval_hours: int
    postgres: PostgresConfig
    versions: dict[str, VersionConfig]
    fast_threshold: float = 0.6  # warn when a fast run selects more than this share of test classes
    background_baselines: bool = True  # queue full runs of the base branch in the background


def _default_workers() -> int:
    return max(1, min((os.cpu_count() or 2) // 2, 5))


def load_config(path: Path = CONFIG_PATH) -> Config:
    if not path.exists():
        raise ConfigError(f"no config at {path}", hint="create it with `odoo-ci config init`, then check it with `odoo-ci doctor`")
    try:
        raw = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from e

    versions: dict[str, VersionConfig] = {}
    for version, entry in raw.get("versions", {}).items():
        sources = {
            name: SourceRepo(name, Path(src["path"]).expanduser(), src.get("branch", f"origin/{version}"))
            for name, src in entry.get("sources", {}).items()
        }
        if "odoo" not in sources:
            raise ConfigError(f"{path}: versions.{version} needs a sources.odoo entry")
        if "venv" not in entry:
            raise ConfigError(f"{path}: versions.{version} needs a venv")
        exclude = entry.get("exclude_tests")
        exclude_tests = tuple(exclude) if exclude is not None else DEFAULT_EXCLUDE_TESTS.get(version, ())
        versions[version] = VersionConfig(version, Path(entry["venv"]).expanduser(), sources,
                                          exclude_tests)

    general = raw.get("general", {})
    pg = raw.get("postgres", {})
    return Config(
        data_dir=Path(general.get("data_dir", "~/.local/share/odoo-ci")).expanduser(),
        workers=int(general.get("workers", _default_workers())),
        daemon_port=int(general.get("daemon_port", 8975)),
        http_port_base=int(general.get("http_port_base", 18069)),
        run_timeout=int(general.get("run_timeout", 6 * 3600)),
        max_templates=int(general.get("max_templates", 6)),
        fetch_interval_hours=int(general.get("fetch_interval_hours", 24)),
        postgres=PostgresConfig(pg.get("host"), pg.get("port"), pg.get("user"), pg.get("password")),
        versions=versions,
        fast_threshold=float(general.get("fast_threshold", 0.6)),
        background_baselines=bool(general.get("background_baselines", True)),
    )


CONFIG_HEADER = ("[general]", "# workers = 5", "", "[postgres]", '# host = "localhost"', "")


def odools_versions(odools_path: Path) -> dict[str, dict]:
    """{version: {"venv": Path, "sources": {name: Path}}} from the version profiles of an odools.toml."""
    raw = tomllib.loads(odools_path.read_text())
    out: dict[str, dict] = {}
    for entry in raw.get("config", []):
        version = entry.get("name", "")
        if not SUPPORTED_VERSION.match(version):
            continue
        sources = {"odoo": Path(entry["odoo_path"])}
        for addons in entry.get("addons_paths", []):
            for key, prefix in SOURCE_PREFIXES.items():
                if Path(addons).name.startswith(prefix):
                    sources.setdefault(key, Path(addons))
        out[version] = {"venv": Path(entry["python_path"]).parent.parent, "sources": sources}
    return out


def versions_text(versions: dict[str, dict]) -> str:
    lines: list[str] = []
    for version, entry in versions.items():
        lines += [f'[versions."{version}"]', f'venv = "{entry["venv"]}"', ""]
        for key, path in entry["sources"].items():
            lines += [f'[versions."{version}".sources.{key}]', f'path = "{path}"',
                      f'branch = "origin/{version}"', ""]
    return "\n".join(lines)


def config_text(versions: dict[str, dict], origin: str) -> str:
    header = [f"# Written by `odoo-ci config init` from {origin}. Edit freely.", *CONFIG_HEADER]
    return "\n".join(header) + "\n" + versions_text(versions)


def config_from_odools(odools_path: Path) -> str:
    """Build config.toml text from the version profiles in an odools.toml."""
    return config_text(odools_versions(odools_path), f"the version profiles of {odools_path}")


def append_versions(path: Path, versions: dict[str, dict]) -> list[str]:
    """Add the versions the config at `path` lacks; existing sections are never touched."""
    existing = set(tomllib.loads(path.read_text()).get("versions", {}))
    missing = {version: entry for version, entry in versions.items() if version not in existing}
    if missing:
        with path.open("a") as out:
            out.write("\n" + versions_text(missing))
    return list(missing)
