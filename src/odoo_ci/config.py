"""User configuration: ~/.config/odoo-ci/config.toml."""
from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from psycopg.conninfo import make_conninfo

from .errors import ConfigError
from .fingerprint import add_filesystem_roots

CONFIG_PATH = Path(os.environ.get("ODOOCI_CONFIG", "~/.config/odoo-ci/config.toml")).expanduser()
SUPPORTED_VERSION = re.compile(r"^(1[6-9]|[2-9]\d)\.0$")
SOURCE_PREFIXES = {"enterprise": "enterprise", "design-themes": "design-themes"}
# Known-broken tests psxrunbot excludes, per version: the `-` tags its known errors add to every
# test build (`_disabling_tags`), read from build logs (docs/measurements/runbot-builds-2026-10-21.md).
# Used when a version's config has no `exclude_tests` key; `exclude_tests = []` means none.
DEFAULT_EXCLUDE_TESTS: dict[str, tuple[str, ...]] = {
    "16.0": (),  # at_install build 789683, 2026-10-01
    "17.0": (  # build 806587, 2026-10-21
        "-/sale_management/tests/test_sale_ui.py:TestUi.test_04_portal_sale_signature_without_name_tour",
    ),
    "18.0": (  # builds 789454 (2026-10-01) and 806968 (2026-10-21)
        "-.test_unit_desktop[@html_editor/toolbar/should not close cropper while loading media]",
        "-.test_unit_mobile[@html_editor/toolbar/should not close cropper while loading media]",
        "-/stock/tests/test_report_tours.py:TestStockReportTour.test_context_from_warehouse_filter",
    ),
    "19.0": (),  # build 806845, 2026-10-21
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
    hook: str = "warn"  # pre-push hook: "block" refuses a push with failures of yours, "warn" only says so
    hook_timeout: int = 1800  # seconds the pre-push hook waits for its run; then the push goes
    trace: bool = True  # baselines record which client functions each test reaches (impact map; row 15: no cost)
    background_hours: tuple[int, int] | None = None  # background runs start within (from, to) minutes of the day
    background_idle_minutes: int = 0  # ... and only this long after the foreground lane's last activity
    background_workers: int = 2  # shards of a background run (clamped to `workers`); niced (two-lanes spec)
    background_min_available_gb: float = 6  # a background run, and each of its Odoo processes, starts only then
    background_stop_available_gb: float = 2  # below this for 30 s, the running background run is cancelled
    fetch_parallel: int = 3  # sources fetched at once (sources of one git directory go one after another)
    fetch_timeout_minutes: int = 15  # one `git fetch` is killed after this long


def _default_workers() -> int:
    """A quarter of the cores, at most 3: the machine is the developer's workstation, not a runbot host.
    Each worker is an Odoo process, its PostgreSQL backend and a Chrome for tours, and a full run adds
    the at_install part beside them (5 workers kept a 12-core laptop at load 13; 2026-12-11)."""
    return max(1, min((os.cpu_count() or 4) // 4, 3))


def load_config(path: Path = CONFIG_PATH) -> Config:
    if not path.exists():
        raise ConfigError(f"no config at {path}", hint="create it with `odoo-ci config init`, then check it with `odoo-ci doctor`")
    try:
        raw = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}", hint=f"fix the TOML syntax of {path}, or rewrite it with "
                                               "`odoo-ci config init --force`") from e
    try:
        return _config_from(raw, path)
    except (AttributeError, KeyError, TypeError, ValueError) as e:  # a value of the wrong type or shape
        raise ConfigError(f"{path}: unexpected value ({type(e).__name__}: {e})",
                          hint="compare it with the sections `odoo-ci config init` writes, or rewrite it "
                               "with `odoo-ci config init --force`") from e


def _config_from(raw: dict, path: Path) -> Config:
    versions: dict[str, VersionConfig] = {}
    for version, entry in raw.get("versions", {}).items():
        for name, src in entry.get("sources", {}).items():
            if "path" not in src:
                raise ConfigError(f"{path}: versions.{version}.sources.{name} needs a path",
                                  hint=f'add path = "<checkout>" under [versions."{version}".sources.{name}]')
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
    data_dir = Path(general.get("data_dir", "~/.local/share/odoo-ci")).expanduser()
    add_filesystem_roots([data_dir, Path.home(), *(v.venv for v in versions.values()),
                          *(src.path for v in versions.values() for src in v.sources.values())])
    workers = _count(general.get("workers", _default_workers()), "workers", path)
    min_gb = _gigabytes(general.get("background_min_available_gb", 6), "background_min_available_gb", path)
    if "background_stop_available_gb" in general:
        stop_gb = _gigabytes(general["background_stop_available_gb"], "background_stop_available_gb", path)
    else:  # the default floor, below a start gate set at or under it
        stop_gb = 2 if min_gb > 2 else min_gb / 2
    if stop_gb >= min_gb:
        raise ConfigError(f"{path}: background_stop_available_gb ({stop_gb:g}) must be below "
                          f"background_min_available_gb ({min_gb:g})",
                          hint="the stop floor cancels a running background run; the start gate must be higher")
    return Config(
        data_dir=data_dir,
        workers=workers,
        background_workers=min(_count(general.get("background_workers", 2), "background_workers", path), workers),
        background_min_available_gb=min_gb,
        background_stop_available_gb=stop_gb,
        daemon_port=int(general.get("daemon_port", 8975)),
        http_port_base=int(general.get("http_port_base", 18069)),
        run_timeout=int(general.get("run_timeout", 6 * 3600)),
        max_templates=int(general.get("max_templates", 6)),
        fetch_interval_hours=int(general.get("fetch_interval_hours", 24)),
        postgres=PostgresConfig(pg.get("host"), pg.get("port"), pg.get("user"), pg.get("password")),
        versions=versions,
        fast_threshold=float(general.get("fast_threshold", 0.6)),
        background_baselines=bool(general.get("background_baselines", True)),
        hook=_hook_mode(general.get("hook", "warn"), path),
        hook_timeout=_positive(general.get("hook_timeout", 1800), "hook_timeout", path),
        trace=bool(general.get("trace", True)),
        background_hours=_hours(general.get("background_hours"), path),
        background_idle_minutes=_minutes(general.get("background_idle_minutes", 0), "background_idle_minutes", path),
        fetch_parallel=_count(general.get("fetch_parallel", 3), "fetch_parallel", path),
        fetch_timeout_minutes=_count(general.get("fetch_timeout_minutes", 15), "fetch_timeout_minutes", path),
    )


TEST_TAGS_ARG = re.compile(r'--test-tags[= ](?:"([^"]*)"|(\S+))')


def exclusions_from_log(text: str) -> list[str] | None:
    """The excluded tests of a runbot build, from its log's Odoo command line (`--test-tags`): the
    `-/module/…` and `-.method[…]` items, not the build's own split (`-at_install`, `-:WebSuite…`).
    Runbot's exclusions are live data (its known errors); a recent build is the current list. None
    when the text has no command line."""
    match = TEST_TAGS_ARG.search(text)
    if match is None:
        return None
    items = split_test_tags(match[1] if match[1] is not None else match[2])
    return list(dict.fromkeys(item for item in items if item.startswith("-") and item not in BUILD_SPLIT_TAGS
                              and not item.startswith(BUILD_SPLIT_PREFIXES)))


# the tags runbot adds to split a branch into builds, not known errors
BUILD_SPLIT_TAGS = {"-at_install", "-post_install", "-standard"}
BUILD_SPLIT_PREFIXES = ("-:WebSuite.", "-:MobileWebSuite.")


def split_test_tags(spec: str) -> list[str]:
    """`--test-tags` items, split as Odoo's TagsSelector does: at commas outside `[…]` (JS test names
    hold commas)."""
    items, current, depth = [], [], 0
    for char in spec:
        if char == "," and depth == 0:
            items.append("".join(current).strip())
            current = []
            continue
        depth += 1 if char == "[" else -1 if char == "]" and depth else 0
        current.append(char)
    items.append("".join(current).strip())
    return [item for item in items if item]


def exclusions_toml(version: str, exclusions: list[str]) -> str:
    lines = [f'[versions."{version}"]', "exclude_tests = ["]
    lines += [f"    {json.dumps(item, ensure_ascii=False)}," for item in exclusions]
    return "\n".join([*lines, "]"])


HOURS = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")


def _hours(value, where) -> tuple[int, int] | None:
    """`"20:00-07:00"` (local time, may cross midnight) → (1200, 420) minutes of the day."""
    if value is None:
        return None
    match = HOURS.match(value) if isinstance(value, str) else None
    if match is None or match.group(1, 2) == match.group(3, 4):
        raise ConfigError(f"{where}: background_hours must be a range like \"20:00-07:00\", not {value!r}")
    h1, m1, h2, m2 = map(int, match.groups())
    return h1 * 60 + m1, h2 * 60 + m2


def _minutes(value, name: str, where) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConfigError(f"{where}: {name} must be a number of minutes (0 or more), not {value!r}")
    return value


def _count(value, name: str, where) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ConfigError(f"{where}: {name} must be a whole number of 1 or more, not {value!r}",
                          hint=f"write it without quotes, e.g. `{name} = 2` under [general], or remove it "
                               "for the default")
    return value


def _gigabytes(value, name: str, where) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"{where}: {name} must be a number of GB above 0, not {value!r}")
    return value


def background_gate(cfg: Config, now: datetime, last_active: float | None) -> str | None:
    """Which gate keeps a background run (a baseline) from starting at `now` (local time), or None (spec §9,
    two-lanes spec Q7): `"background_hours"` outside the configured hours, `"background_idle_minutes"` until
    the foreground lane has been idle that long. `last_active`: store.foreground_last_active."""
    if cfg.background_hours is not None:
        start, end = cfg.background_hours
        minute = now.hour * 60 + now.minute
        inside = start <= minute < end if start < end else (minute >= start or minute < end)
        if not inside:
            return "background_hours"
    if (cfg.background_idle_minutes and last_active is not None
            and now.timestamp() - last_active < cfg.background_idle_minutes * 60):
        return "background_idle_minutes"
    return None


def _positive(value, name: str, where) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"{where}: {name} must be a positive number of seconds, not {value!r}")
    return int(value)


def _hook_mode(value, where) -> str:
    if value not in ("warn", "block"):
        raise ConfigError(f'{where}: hook must be "warn" or "block", not {value!r}')
    return value


def config_header() -> tuple[str, ...]:
    """The commented `[general]` and `[postgres]` keys `config init` writes, with this machine's default workers."""
    return ("[general]",
            f"# workers = {_default_workers()}  # test processes of your runs; default: a quarter of the cores, at most 3",
            "# background_workers = 2  # of background baselines; at most `workers`",
            "", "[postgres]", '# host = "localhost"', "")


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


def _toml_str(value) -> str:
    """A TOML basic string (a JSON string is one): paths with quotes or backslashes stay valid."""
    return json.dumps(str(value))


def versions_text(versions: dict[str, dict]) -> str:
    lines: list[str] = []
    for version, entry in versions.items():
        lines += [f'[versions."{version}"]', f"venv = {_toml_str(entry['venv'])}", ""]
        for key, source in entry["sources"].items():
            lines += [f'[versions."{version}".sources.{key}]', f"path = {_toml_str(source['path'])}",
                      f"branch = {_toml_str(source['branch'])}", ""]
    return "\n".join(lines)


def config_text(versions: dict[str, dict], origin: str) -> str:
    header = [f"# Written by `odoo-ci config init` from {origin}. Edit freely.", *config_header()]
    return "\n".join(header) + "\n" + versions_text(versions)


def append_versions(path: Path, versions: dict[str, dict]) -> list[str]:
    """Add the versions the config at `path` lacks; existing sections are never touched, and the
    file is only written when the result still parses."""
    text = path.read_text()
    force = "rewrite it with `odoo-ci config init --force`"
    try:
        existing = set(tomllib.loads(text).get("versions", {}))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path} does not parse: {e}", hint=f"fix it, or {force}") from e
    missing = {version: entry for version, entry in versions.items() if version not in existing}
    if missing:
        new = text + ("" if text.endswith("\n") else "\n") + "\n" + versions_text(missing)
        try:
            tomllib.loads(new)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"cannot add {', '.join(missing)} to {path} as written: {e}",
                              hint=f'add [versions."…"] sections by hand, or {force}') from e
        path.write_text(new)
    return list(missing)
