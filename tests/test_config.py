from pathlib import Path

import pytest

from odoo_ci.config import DEFAULT_EXCLUDE_TESTS, append_versions, config_text, load_config, odools_versions
from odoo_ci.errors import ConfigError

ODOOLS = """
[[config]]
name = "15.0"
odoo_path = "/src/odoo-15.0"
addons_paths = ["/src/odoo-15.0/addons", "/src/enterprise-15.0"]
python_path = "/venvs/venv-15.0/bin/python"

[[config]]
name = "18.0"
odoo_path = "/src/odoo-18.0"
addons_paths = ["/src/odoo-18.0/addons", "/src/enterprise-18.0", "/src/design-themes-18.0"]
python_path = "/venvs/venv-18.0/bin/python"

[[config]]
name = "psae-acme"
odoo_path = "/src/odoo-18.0"
addons_paths = ["/src/odoo-18.0/addons", "/clients/psae-acme"]
python_path = "/venvs/venv-18.0/bin/python"
"""

MINIMAL = '[versions."17.0"]\nvenv = "/v"\n[versions."17.0".sources.odoo]\npath = "/o"\n'


def test_odools_versions_keeps_supported_version_profiles_only(tmp_path):
    odools = tmp_path / "odools.toml"
    odools.write_text(ODOOLS)
    found = odools_versions(odools)
    assert list(found) == ["18.0"]
    assert found["18.0"]["venv"] == Path("/venvs/venv-18.0")
    assert found["18.0"]["sources"] == {"odoo": Path("/src/odoo-18.0"), "enterprise": Path("/src/enterprise-18.0"),
                                        "design-themes": Path("/src/design-themes-18.0")}


def entry(venv, **sources):
    return {"venv": Path(venv), "sources": {k: {"path": Path(p), "branch": b} for k, (p, b) in sources.items()}}


def test_load_config_defaults(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)

    cfg = load_config(path)

    assert cfg.daemon_port == 8975
    assert cfg.http_port_base == 18069
    assert cfg.max_templates == 6
    assert cfg.fetch_interval_hours == 24
    assert cfg.run_timeout == 6 * 3600
    assert 1 <= cfg.workers <= 5
    assert cfg.data_dir == Path("~/.local/share/odoo-ci").expanduser()
    assert cfg.versions["17.0"].sources["odoo"].branch == "origin/17.0"


def test_missing_config_tells_how_to_create_it(tmp_path):
    with pytest.raises(ConfigError, match="no config at") as caught:
        load_config(tmp_path / "missing.toml")
    assert "odoo-ci config init" in caught.value.hint


def test_version_without_odoo_source_is_rejected(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[versions."18.0"]\nvenv = "/v"\n')
    with pytest.raises(ConfigError, match="sources.odoo"):
        load_config(path)


def test_postgres_settings_feed_odoo_and_psycopg(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[postgres]\nhost = "db"\nport = 5433\nuser = "u"\n' + MINIMAL)

    cfg = load_config(path)

    assert cfg.postgres.odoo_args() == ["--db_host", "db", "--db_port", "5433", "--db_user", "u"]
    info = cfg.postgres.conninfo("x")
    assert "host=db" in info and "dbname=x" in info and "port=5433" in info


def test_exclude_tests_default_per_version_and_explicit_override(tmp_path):
    path = tmp_path / "config.toml"
    body = ""
    for v in ("17.0", "18.0", "19.0"):
        body += f'[versions."{v}"]\nvenv = "/v"\n'
        if v == "19.0":
            body += 'exclude_tests = ["-/x"]\n'
        body += f'[versions."{v}".sources.odoo]\npath = "/o"\n'
    path.write_text(body)

    cfg = load_config(path)

    assert cfg.versions["18.0"].exclude_tests == DEFAULT_EXCLUDE_TESTS["18.0"]
    assert len(DEFAULT_EXCLUDE_TESTS["18.0"]) == 3
    assert all(t.startswith("-") for t in DEFAULT_EXCLUDE_TESTS["18.0"])
    assert cfg.versions["17.0"].exclude_tests == (
        "-/sale_management/tests/test_sale_ui.py:TestUi.test_04_portal_sale_signature_without_name_tour",)
    assert DEFAULT_EXCLUDE_TESTS["16.0"] == () and DEFAULT_EXCLUDE_TESTS["19.0"] == ()
    assert cfg.versions["19.0"].exclude_tests == ("-/x",)

    path.write_text('[versions."18.0"]\nvenv = "/v"\nexclude_tests = []\n'
                    '[versions."18.0".sources.odoo]\npath = "/o"\n')
    assert load_config(path).versions["18.0"].exclude_tests == ()


def test_fast_threshold_default_and_override(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    assert load_config(path).fast_threshold == 0.6
    path.write_text("[general]\nfast_threshold = 0.4\n" + MINIMAL)
    assert load_config(path).fast_threshold == 0.4


def test_background_baselines_default_on_and_can_be_turned_off(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    assert load_config(path).background_baselines is True
    path.write_text("[general]\nbackground_baselines = false\n" + MINIMAL)
    assert load_config(path).background_baselines is False


def test_versions_render_to_a_loadable_config_and_append_only_adds(tmp_path):
    v18 = {"18.0": entry(tmp_path / "venv-18.0", odoo=(tmp_path / "odoo-18.0", "odoo/18.0"))}
    path = tmp_path / "config.toml"
    path.write_text(config_text(v18, "the test"))
    assert set(load_config(path).versions) == {"18.0"}
    before = path.read_text()
    v17 = {"17.0": entry(tmp_path / "v17", odoo=(tmp_path / "o17", "upstream/17.0"),
                         enterprise=(tmp_path / "t17", "origin/17.0"))}
    assert append_versions(path, {**v18, **v17}) == ["17.0"]
    assert path.read_text().startswith(before)
    cfg = load_config(path)
    assert set(cfg.versions) == {"17.0", "18.0"} and cfg.versions["17.0"].sources["odoo"].branch == "upstream/17.0"
    assert cfg.versions["18.0"].sources["odoo"].branch == "odoo/18.0"
    assert append_versions(path, v18) == []


@pytest.mark.parametrize("text", [
    '[general]\nworkers = "abc"\n',
    '[versions]\n"18.0" = "x"\n',
    '[versions."18.0"]\nvenv = "/v"\n[versions."18.0".sources.odoo]\nbranch = "origin/18.0"\n',
    '[general]\ndata_dir = 5\n',
])
def test_a_wrongly_shaped_config_is_a_config_error_with_a_hint(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert str(path) in str(caught.value) and caught.value.hint


def test_paths_with_quotes_and_backslashes_round_trip(tmp_path):
    odd = {"18.0": entry('/home/x/venv "q"', odoo=("/home/x\\odoo", "origin/18.0"))}
    path = tmp_path / "config.toml"
    path.write_text(config_text(odd, "the test"))
    cfg = load_config(path)
    assert cfg.versions["18.0"].venv == Path('/home/x/venv "q"')
    assert cfg.versions["18.0"].sources["odoo"].path == Path("/home/x\\odoo")


def test_append_never_breaks_an_existing_config(tmp_path):
    v17 = {"17.0": entry(tmp_path / "v17", odoo=(tmp_path / "o17", "origin/17.0"))}
    broken = tmp_path / "broken.toml"
    broken.write_text("[general\n")
    with pytest.raises(ConfigError) as caught:
        append_versions(broken, v17)
    assert "--force" in caught.value.hint and broken.read_text() == "[general\n"
    inline = tmp_path / "inline.toml"
    inline.write_text('versions = { "18.0" = { venv = "/v", sources = { odoo = { path = "/o" } } } }\n')
    before = inline.read_text()
    with pytest.raises(ConfigError):
        append_versions(inline, v17)
    assert inline.read_text() == before


def test_hook_mode_is_read_and_checked(tmp_path):
    from odoo_ci.errors import ConfigError
    from odoo_ci.project import load_settings
    from odoo_ci.errors import ProjectError
    import pytest as _pytest

    (tmp_path / ".odoo-ci.toml").write_text('hook = "block"\n')
    assert load_settings(tmp_path).hook == "block"
    (tmp_path / ".odoo-ci.toml").write_text('hook = "loud"\n')
    with _pytest.raises(ProjectError, match="hook"):
        load_settings(tmp_path)
    assert config_hook(tmp_path, "") == ("warn", 1800)
    assert config_hook(tmp_path, 'hook = "block"\nhook_timeout = 60\n') == ("block", 60)
    with _pytest.raises(ConfigError, match="hook"):
        config_hook(tmp_path, 'hook = "nope"\n')


def config_hook(tmp_path, general: str) -> tuple[str, int]:
    path = tmp_path / "config.toml"
    path.write_text(f"[general]\n{general}\n" + MINIMAL)
    cfg = load_config(path)
    return cfg.hook, cfg.hook_timeout


def test_tracing_baselines_is_a_setting(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    assert load_config(path).trace is True  # on by default since the overhead measurement (row 15)
    path.write_text("[general]\ntrace = false\n" + MINIMAL)
    assert load_config(path).trace is False


def test_hook_timeout_must_be_positive(tmp_path):
    from odoo_ci.errors import ConfigError
    import pytest as _pytest
    path = tmp_path / "config.toml"
    path.write_text("[general]\nhook_timeout = 0\n" + MINIMAL)
    with _pytest.raises(ConfigError, match="hook_timeout"):
        load_config(path)


def test_hook_timeout_accepts_seconds_as_floats_but_not_booleans(tmp_path):
    from odoo_ci.errors import ConfigError
    import pytest as _pytest
    path = tmp_path / "config.toml"
    path.write_text("[general]\nhook_timeout = 600.0\n" + MINIMAL)
    assert load_config(path).hook_timeout == 600
    path.write_text("[general]\nhook_timeout = true\n" + MINIMAL)
    with _pytest.raises(ConfigError, match="hook_timeout"):
        load_config(path)


def test_background_hours_cross_midnight_and_idle_minutes_wait(tmp_path):
    from datetime import datetime

    from odoo_ci.config import background_gate

    path = tmp_path / "config.toml"
    path.write_text('[general]\nbackground_hours = "20:00-07:30"\nbackground_idle_minutes = 30\n' + MINIMAL)
    cfg = load_config(path)
    assert cfg.background_hours == (20 * 60, 7 * 60 + 30) and cfg.background_idle_minutes == 30

    night, morning, day = datetime(2026, 10, 23, 23, 0), datetime(2026, 10, 24, 7, 15), datetime(2026, 10, 23, 12, 0)
    assert background_gate(cfg, night, None) is None and background_gate(cfg, morning, None) is None
    assert background_gate(cfg, day, None) == "background_hours"
    assert background_gate(cfg, night, night.timestamp() - 10 * 60) == "background_idle_minutes"  # 10 min ago
    assert background_gate(cfg, night, night.timestamp() - 40 * 60) is None


def test_background_runs_any_time_by_default(tmp_path):
    from datetime import datetime

    from odoo_ci.config import background_gate

    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    cfg = load_config(path)
    assert cfg.background_hours is None and cfg.background_idle_minutes == 0
    assert background_gate(cfg, datetime(2026, 10, 23, 12, 0), datetime(2026, 10, 23, 12, 0).timestamp()) is None


@pytest.mark.parametrize("cpus, workers", [(None, 1), (1, 1), (4, 1), (8, 2), (12, 3), (16, 3), (64, 3)])
def test_default_workers_is_a_quarter_of_the_cores_at_most_3(tmp_path, monkeypatch, cpus, workers):
    """The machine is the developer's workstation too: each worker is an Odoo process, its PostgreSQL
    backend and a Chrome for tours, and a full run adds the at_install part beside them."""
    monkeypatch.setattr("os.cpu_count", lambda: cpus)
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    assert load_config(path).workers == workers


@pytest.mark.parametrize("line", ["workers = 0", "workers = -2", "workers = true", 'workers = "3"', "workers = 2.5"])
def test_workers_is_validated(tmp_path, line):
    path = tmp_path / "config.toml"
    path.write_text(f"[general]\n{line}\n" + MINIMAL)
    with pytest.raises(ConfigError, match="workers must be a whole number of 1 or more"):
        load_config(path)


def test_background_keys_default_and_clamp(tmp_path, monkeypatch):
    monkeypatch.setattr("os.cpu_count", lambda: 12)  # default workers 3: background_workers is not clamped
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    cfg = load_config(path)
    assert (cfg.background_workers, cfg.background_min_available_gb, cfg.background_stop_available_gb) == (2, 6, 2)
    path.write_text("[general]\nworkers = 3\nbackground_workers = 9\nbackground_min_available_gb = 4.5\n"
                    "background_stop_available_gb = 1\n" + MINIMAL)
    cfg = load_config(path)
    assert (cfg.background_workers, cfg.background_min_available_gb, cfg.background_stop_available_gb) == (3, 4.5, 1)


@pytest.mark.parametrize("line, key", [("background_workers = 0", "background_workers"),
                                       ("background_workers = true", "background_workers"),
                                       ('background_workers = "2"', "background_workers"),
                                       ("background_min_available_gb = -1", "background_min_available_gb"),
                                       ("background_stop_available_gb = 0", "background_stop_available_gb"),
                                       ("background_stop_available_gb = 6", "background_stop_available_gb")])
def test_background_keys_are_validated(tmp_path, line, key):
    path = tmp_path / "config.toml"
    path.write_text(f"[general]\n{line}\n" + MINIMAL)
    with pytest.raises(ConfigError, match=key):
        load_config(path)


def test_the_stop_floor_must_be_below_the_start_gate(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[general]\nbackground_min_available_gb = 3\nbackground_stop_available_gb = 3\n" + MINIMAL)
    with pytest.raises(ConfigError, match="background_stop_available_gb.*background_min_available_gb"):
        load_config(path)


def test_a_low_start_gate_alone_lowers_the_default_floor(tmp_path):
    """Only the start gate set, at or below the default floor (2): the floor follows it (half), the config
    stays valid; a floor set too is checked as given."""
    path = tmp_path / "config.toml"
    path.write_text("[general]\nbackground_min_available_gb = 1.5\n" + MINIMAL)

    cfg = load_config(path)

    assert (cfg.background_min_available_gb, cfg.background_stop_available_gb) == (1.5, 0.75)
    path.write_text("[general]\nbackground_min_available_gb = 8\n" + MINIMAL)
    assert load_config(path).background_stop_available_gb == 2


def test_background_gate_says_which_gate(tmp_path):
    from datetime import datetime

    from odoo_ci.config import background_gate

    path = tmp_path / "config.toml"
    path.write_text('[general]\nbackground_hours = "20:00-07:00"\nbackground_idle_minutes = 30\n' + MINIMAL)
    cfg = load_config(path)
    night = datetime(2026, 12, 7, 23, 0)  # noqa: DTZ001 - the configured hours are local time
    day = datetime(2026, 12, 7, 12, 0)  # noqa: DTZ001
    assert background_gate(cfg, day, None) == "background_hours"
    assert background_gate(cfg, day, day.timestamp()) == "background_hours"  # hours are checked first
    assert background_gate(cfg, night, night.timestamp() - 10 * 60) == "background_idle_minutes"
    assert background_gate(cfg, night, night.timestamp() - 31 * 60) is None
    assert background_gate(cfg, night, None) is None


def test_config_init_header_names_this_machines_default_workers(monkeypatch):
    monkeypatch.setattr("os.cpu_count", lambda: 8)
    lines = config_text({}, "test").splitlines()
    workers = next(i for i, line in enumerate(lines) if line.startswith("# workers = "))
    assert lines[workers].startswith("# workers = 2 ")  # this machine's default, then what it means
    assert lines[workers + 1].startswith("# background_workers = 2")


@pytest.mark.parametrize("value", ["20-7", "25:00-07:00", "20:00", 20, "08:00-08:00"])
def test_background_hours_must_be_an_hh_mm_range(tmp_path, value):
    path = tmp_path / "config.toml"
    path.write_text(f'[general]\nbackground_hours = {value!r}\n'.replace("'", '"') + MINIMAL)
    with pytest.raises(ConfigError, match="background_hours"):
        load_config(path)


LOG_LINE = ('2026-10-22 06:19:51,000 26 INFO 807576-18-0-all odoo-bin -d 807576-18-0-all --test-enable '
            '--test-tags "-:WebSuite.test_unit_desktop,-at_install,/account,/base,'
            '-.test_unit_desktop[@html_editor/toolbar/should not close cropper while loading media],'
            '-/stock/tests/test_report_tours.py:TestStockReportTour.test_context_from_warehouse_filter" '
            '--log-level=test --max-cron-threads=0\n')


def test_exclusions_are_read_from_a_build_command_line():
    from odoo_ci.config import exclusions_from_log

    assert exclusions_from_log("first line\n" + LOG_LINE) == [
        "-.test_unit_desktop[@html_editor/toolbar/should not close cropper while loading media]",
        "-/stock/tests/test_report_tours.py:TestStockReportTour.test_context_from_warehouse_filter"]
    assert exclusions_from_log("no command here") is None


def test_exclusions_split_at_bracket_level_and_keep_known_errors():
    from odoo_ci.config import exclusions_from_log

    line = ('--test-tags "-:WebSuite.test_unit_desktop,-at_install,/base,'
            '-.test_unit_desktop[@web/x/should do a, then b],-:TestFoo.test_bar,-post_install"')
    assert exclusions_from_log(line) == ["-.test_unit_desktop[@web/x/should do a, then b]", "-:TestFoo.test_bar"]


def test_exclusions_toml_keeps_unicode():
    from odoo_ci.config import exclusions_toml

    assert "😀" in exclusions_toml("18.0", ["-.t[@a/😀]"])


def test_fetch_settings_have_defaults_and_are_checked(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text(MINIMAL)
    cfg = load_config(path)
    assert (cfg.fetch_parallel, cfg.fetch_timeout_minutes) == (3, 15)
    path.write_text("[general]\nfetch_parallel = 0\n" + MINIMAL)
    with pytest.raises(ConfigError, match="fetch_parallel"):
        load_config(path)
