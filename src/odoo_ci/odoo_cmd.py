"""How odoo-ci starts Odoo: interpreter, source tree, addons path, and odoo-bin arguments."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import Config, PostgresConfig
from .manifest import module_containers
from .project import Project
from .sources import Snapshot


@dataclass(frozen=True)
class OdooEnv:
    python: Path
    odoo_src: Path
    addons_path: list[Path]
    data_dir: Path
    pg: PostgresConfig
    version: str
    demo: bool | None

    def scan_dirs(self) -> list[Path]:
        """addons_path plus odoo/odoo/addons, where `base` lives (Odoo adds it implicitly)."""
        return [*self.addons_path, self.odoo_src / "odoo" / "addons"]

    @property
    def major(self) -> int:
        return int(self.version.split(".")[0])


def build_odoo_env(cfg: Config, project: Project, snapshot: Snapshot, client_tree: Path) -> OdooEnv:
    return OdooEnv(
        python=cfg.versions[project.version].python,
        odoo_src=snapshot.odoo_src,
        addons_path=[client_tree,
                     *(module_containers(client_tree) if project.settings.submodules else ()),
                     *snapshot.addons_dirs()],
        data_dir=cfg.data_dir / "odoo",
        pg=cfg.postgres,
        version=project.version,
        demo=project.settings.demo,
    )


def odoo_args(env: OdooEnv, *, db: str, logfile: Path, install=(), update=(),
              test_tags: str | None = None, http_port: int | None = None,
              screenshots: Path | None = None) -> list[str]:
    args = ["-d", db, "--addons-path", ",".join(str(p) for p in env.addons_path),
            "--data-dir", str(env.data_dir), "--logfile", str(logfile), "--log-level", "info",
            "--stop-after-init", "--max-cron-threads", "0", *env.pg.odoo_args()]
    if env.demo is False and env.major < 19:
        args.append("--without-demo=all")
    if env.demo is True and env.major >= 19:
        args.append("--with-demo")
    if install:
        args += ["-i", ",".join(install)]
    if update:
        args += ["-u", ",".join(update)]
    if test_tags is not None:
        args += ["--test-enable", "--test-tags", test_tags]
    if http_port is not None:
        args += ["--http-interface", "127.0.0.1", "--http-port", str(http_port)]
    else:
        args.append("--no-http")
    if screenshots is not None:
        args += ["--screenshots", str(screenshots)]
    return args
