"""Which remote and branch `odoo-ci config init` writes for each checkout it finds, and which
checkout wins when several compete for one version and kind (always said, never silent)."""
from __future__ import annotations

import re
import shlex
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from . import gitutil
from .config import odools_versions
from .layout import Checkout, Skipped, find_checkouts

OFFICIAL_REPO = {"odoo": "odoo/odoo", "enterprise": "odoo/enterprise", "design-themes": "odoo/design-themes"}


def pick_remote(path: Path, kind: str) -> tuple[str | None, bool]:
    """(remote, official): the remote whose URL is the official repo, else origin, else the first by name."""
    urls = gitutil.remote_urls(path)
    official = re.compile(rf"[/:]{re.escape(OFFICIAL_REPO[kind])}(\.git)?/?$")
    matching = sorted(name for name, url in urls.items() if official.search(url))
    if matching:
        return ("origin" if "origin" in matching else matching[0]), True
    if "origin" in urls:
        return "origin", False
    if urls:
        return min(urls), False
    return None, False


@dataclass(frozen=True)
class Source:
    checkout: Checkout
    remote: str | None
    official: bool
    fetched: bool

    @property
    def kind(self) -> str:
        return self.checkout.kind

    @property
    def version(self) -> str:
        return self.checkout.version

    @property
    def path(self) -> Path:
        return self.checkout.path

    @property
    def branch(self) -> str:
        return f"{self.remote or 'origin'}/{self.version}"

    @property
    def score(self) -> int:
        return 2 * self.official + self.fetched


def source_for(c: Checkout) -> Source:
    remote, official = pick_remote(c.path, c.kind)
    fetched = remote is not None and gitutil.git(
        c.path, "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{c.version}", check=False) != ""
    return Source(c, remote, official, fetched)


@dataclass(frozen=True)
class Choice:
    source: Source
    others: tuple[Source, ...]
    tie: bool

    def notes(self) -> list[tuple[str, bool]]:
        """(text, yellow) lines saying what was picked and why it may be wrong."""
        out: list[tuple[str, bool]] = []
        if self.others:
            names = ", ".join(str(s.path) for s in self.others)
            if self.tie:
                out.append((f"several {self.source.kind} {self.source.version} checkouts, using "
                            f"{self.source.path}; the others: {names}; edit the config to choose", True))
            else:
                out.append((f"{self.source.kind} {self.source.version}: also found: {names} (not used)", False))
        if self.source.checkout.note:
            out.append((self.source.checkout.note, True))
        if not self.source.official:
            out.append((f"{self.source.kind} {self.source.version}: no official remote: check `branch`", True))
        return out


def choose(sources: list[Source]) -> Choice:
    """Highest score wins (official +2, fetched +1); the first in discovery order on a tie."""
    best = max(sources, key=lambda s: s.score)  # max keeps the first of equals
    others = tuple(s for s in sources if s is not best)
    return Choice(best, others, any(s.score == best.score for s in others))


ENTERPRISE_CLONE = "git clone git@github.com:odoo/enterprise.git --branch {v} {path}"
NO_ENTERPRISE = ("no enterprise: psxrunbot always tests with enterprise; clone odoo/enterprise next to odoo "
                 "(`{clone}`), then `odoo-ci config init` again")
VENV_NAMES = ("venv-{v}", "venv", ".venv")


def sibling_path(odoo: Path, name: str, version: str) -> Path:
    """A folder next to the odoo checkout, named like it: `odoo` in its name replaced by `name`."""
    if "odoo" in odoo.name:
        return odoo.with_name(odoo.name.replace("odoo", name, 1))
    return odoo.parent / f"{name}-{version}"


def python_runs(python: Path) -> bool:
    try:
        return subprocess.run([str(python), "-c", "import sys"], capture_output=True,
                              timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def find_venv(version: str, odoo: Path, roots: Sequence[Path], fallback: Path | None,
              runs: Callable[[Path], bool] = python_runs) -> Path | None:
    """The first venv whose python runs: in the odoo checkout, next to it, in the roots, then `fallback`."""
    names = [n.format(v=version) for n in VENV_NAMES]
    candidates = [odoo / n for n in names] + [odoo.parent / n for n in names]
    created = sibling_path(odoo, "venv", version)  # where venv_commands tells the user to create it
    if created not in candidates:
        candidates.append(created)
    for root in roots:
        root = Path(root).expanduser()
        candidates += [root / f"venv-{version}", root / version / "venv", root / version / ".venv"]
    if fallback is not None:
        candidates.append(fallback)
    for venv in candidates:
        if runs(venv / "bin" / "python"):
            return venv
    return None


def venv_commands(version: str, odoo: Path) -> str:
    venv = shlex.quote(str(sibling_path(odoo, "venv", version)))
    python = "3.10" if version == "16.0" else "3.12"
    requirements = shlex.quote(str(odoo / "requirements.txt"))
    return (f"`uv venv --python {python} {venv}` and "
            f"`uv pip install --python {venv}/bin/python -r {requirements}`")


@dataclass
class VersionPlan:
    version: str
    odoo: Choice | None
    enterprise: Choice | None
    design_themes: Choice | None
    venv: Path | None
    notes: list[tuple[str, bool]]

    @property
    def written(self) -> bool:
        return self.odoo is not None and self.venv is not None

    def config_entry(self) -> dict:
        sources = {}
        for name, choice in (("odoo", self.odoo), ("enterprise", self.enterprise)):
            if choice is not None:
                sources[name] = {"path": choice.source.path, "branch": choice.source.branch}
        return {"venv": self.venv, "sources": sources}


@dataclass
class Discovery:
    versions: dict[str, VersionPlan]
    skipped: list[Skipped]


def _profile_checkouts(odools: Path) -> tuple[list[Checkout], list[Skipped], dict[str, Path]]:
    found: list[Checkout] = []
    skipped: list[Skipped] = []
    venvs: dict[str, Path] = {}
    order = 0
    for version, entry in odools_versions(odools).items():
        venvs[version] = entry["venv"]
        for kind, path in entry["sources"].items():
            if kind not in OFFICIAL_REPO:
                continue
            if (path / ".git").exists():
                found.append(Checkout(kind, version, path, path.parent, order))
            else:
                skipped.append(Skipped(kind, path, "not a git checkout"))
            order += 1
    return found, skipped, venvs


def _plan(version: str, choices: dict[str, Choice], roots: Sequence[Path], fallback: Path | None) -> VersionPlan:
    v = version
    odoo, enterprise, themes = (choices.get(k) for k in ("odoo", "enterprise", "design-themes"))
    notes: list[tuple[str, bool]] = []
    for choice in (odoo, enterprise):  # design-themes is never written: its picks are not worth a note
        if choice is not None:
            notes += choice.notes()
    for choice in (odoo, enterprise):
        if choice is None:
            continue
        s = choice.source
        if s.remote is None:
            notes.append((f"{s.kind} {v} at {s.path} has no remote: "
                          f"`git -C {shlex.quote(str(s.path))} remote add origin git@github.com:{OFFICIAL_REPO[s.kind]}.git`", True))
        elif not s.fetched:
            notes.append((f"{s.kind} {v}: {s.branch} is not fetched yet: "
                          f"`git -C {shlex.quote(str(s.path))} fetch {s.remote} {v}`", True))
    if odoo is not None and enterprise is None:
        target = sibling_path(odoo.source.path, "enterprise", v)
        clone = ENTERPRISE_CLONE.format(v=v, path=shlex.quote(str(target)))
        notes.append((NO_ENTERPRISE.format(clone=clone), True))
    if themes is not None:
        notes.append((f"design-themes {v} found at {themes.source.path}: not added "
                      "(psxrunbot does not mount it)", False))
    venv = None
    if odoo is None:
        notes.append((f"no odoo {v} checkout found: {v} not written", True))
    else:
        venv = find_venv(v, odoo.source.path, roots, fallback)
        if venv is None:
            notes.append((f"no venv for {v}: create one next to odoo: {venv_commands(v, odoo.source.path)}, "
                          "then run `odoo-ci config init` again", True))
    return VersionPlan(v, odoo, enterprise, themes, venv, notes)


def discover(roots: Sequence[Path], odools: Path | None = None, from_odools: bool = False) -> Discovery:
    """What `odoo-ci config init` proposes for each version found, with every note the user sees."""
    roots = [Path(r).expanduser() for r in roots]
    venvs: dict[str, Path] = {}
    if from_odools:
        if odools is None:
            raise ValueError("from_odools needs an odools.toml")
        checkouts, skipped, venvs = _profile_checkouts(odools)
    else:
        checkouts, skipped = find_checkouts(roots)
        if odools is not None and odools.is_file():
            try:
                venvs = {v: e["venv"] for v, e in odools_versions(odools).items()}
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                venvs = {}
    grouped: dict[str, dict[str, list[Source]]] = {}
    for c in checkouts:
        grouped.setdefault(c.version, {}).setdefault(c.kind, []).append(source_for(c))
    versions = {v: _plan(v, {k: choose(ss) for k, ss in kinds.items()}, roots, venvs.get(v))
                for v, kinds in sorted(grouped.items())}
    by_venv: dict[Path, list[str]] = {}
    for v, plan in versions.items():
        if plan.venv is not None:
            by_venv.setdefault(plan.venv, []).append(v)
    for venv, shared in by_venv.items():
        if len(shared) > 1:
            for v in shared:
                versions[v].notes.append((f"venv {venv} is picked for {', '.join(shared)}: "
                                          "give each version its own venv", True))
    return Discovery(versions, skipped)
