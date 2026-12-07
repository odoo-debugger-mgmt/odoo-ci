"""Source snapshots (exported odoo/enterprise/design-themes trees) and client tree exports.

Exports are `git archive` copies under data_dir, keyed by commit, so nothing the developer
does in their own checkouts (other branches, local edits, unpushed commits) affects a run.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .errors import GitError, SourceError
from .gitutil import export_tree, rev_parse, submodules
from .project import Project

MARKER = ".odoo-ci-export.json"


@dataclass(frozen=True)
class SourceRev:
    name: str
    sha: str
    path: Path


@dataclass(frozen=True)
class Snapshot:
    version: str
    revs: dict[str, SourceRev]

    @property
    def odoo_src(self) -> Path:
        return self.revs["odoo"].path

    def shas(self) -> dict[str, str]:
        return {name: rev.sha for name, rev in sorted(self.revs.items())}

    def addons_dirs(self) -> list[Path]:
        dirs = [self.odoo_src / "addons"]
        for name in ("enterprise", "design-themes"):
            if name in self.revs:
                dirs.append(self.revs[name].path)
        return dirs

    def describe(self) -> str:
        return ", ".join(f"{name}@{sha[:8]}" for name, sha in self.shas().items())


class SourceManager:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.src_root = cfg.data_dir / "src"
        self.tree_root = cfg.data_dir / "trees"
        self._lock = threading.Lock()  # short: pins, the folders being written, the gc's choice; never an export
        self._pins: Counter[Path] = Counter()  # exports a run reads: gc keeps them, a re-export goes beside
        self._exporting: set[Path] = set()  # folders being written (and their partial folder): gc skips them
        self._dest_locks: dict[Path, threading.Lock] = {}  # one export per folder at a time

    def current(self, version: str, *, low_priority: bool = False, pin: bool = False) -> Snapshot:
        """The configured sources' current commits, exported. `low_priority`: a missing export is written
        niced (the background lane, the fetcher). `pin`: the exports are pinned (unpin them)."""
        revs: dict[str, SourceRev] = {}
        try:
            for name, src in self.cfg.versions[version].sources.items():
                sha = rev_parse(src.path, src.branch)
                if sha is None:
                    raise SourceError(f"{name} {version}: {src.branch} not found in {src.path}; run "
                                      "`odoo-ci sources fetch` (or fix the branch in your config)")
                path, _ = self._export(src.path, sha, self.src_root / f"{name}@{sha[:12]}",
                                       low_priority=low_priority, pin=pin)
                revs[name] = SourceRev(name, sha, path)
        except BaseException:
            if pin:
                self.unpin([rev.path for rev in revs.values()])
            raise
        return Snapshot(version, revs)

    def unpin(self, paths) -> None:
        with self._lock:
            for path in paths:
                self._pins[path] -= 1
                if self._pins[path] <= 0:
                    del self._pins[path]

    def current_shas(self, version: str) -> dict[str, str]:
        """The commits `current` would export, without exporting them."""
        shas: dict[str, str] = {}
        for name, src in self.cfg.versions[version].sources.items():
            sha = rev_parse(src.path, src.branch)
            if sha is None:
                raise SourceError(f"{name} {version}: {src.branch} not found in {src.path}; run "
                                  "`odoo-ci sources fetch` (or fix the branch in your config)")
            shas[name] = sha
        return dict(sorted(shas.items()))

    def export_client_tree(self, project: Project, sha: str, *, low_priority: bool = False,
                           pin: bool = False) -> tuple[Path, list[str]]:
        dest = self.tree_root / f"{project.name}@{sha[:12]}"
        return self._export(project.root, sha, dest, still_valid=lambda d: _submodules_exported(project.root, sha, d),
                            low_priority=low_priority, pin=pin)

    def _export(self, repo: Path, sha: str, dest: Path, still_valid: Callable[[Path], bool] | None = None, *,
                low_priority: bool = False, pin: bool = False) -> tuple[Path, list[str]]:
        """`repo` at `sha` exported in `dest`, reused while valid. A stale export a run still reads
        (pinned) is left alone: the new one goes to `<dest>-2` (`-3`, ...)."""
        n = 1
        while True:
            found = self._export_at(repo, sha, dest if n == 1 else dest.with_name(f"{dest.name}-{n}"),
                                    still_valid, low_priority, pin)
            if found is not None:
                return found
            n += 1

    def _export_at(self, repo, sha, dest, still_valid, low_priority, pin) -> tuple[Path, list[str]] | None:
        """The export in `dest`: reused when valid, else written; None when it is stale and pinned.
        A done export is reused without waiting for any export; one folder is written by one thread
        at a time, and other folders' exports (a niced one of the background lane) do not wait for it."""
        found = self._reuse(dest, still_valid, pin)
        if found is not None:
            return found
        with self._lock:
            dest_lock = self._dest_locks.setdefault(dest, threading.Lock())
        with dest_lock:
            found = self._reuse(dest, still_valid, pin)  # written meanwhile by the thread we waited for
            if found is not None:
                return found
            partial = dest.with_name(f"{dest.name}.partial-{os.getpid()}-{threading.get_ident()}")
            with self._lock:
                if dest in self._pins:
                    return None
                self._exporting |= {dest, partial}
            try:
                shutil.rmtree(partial, ignore_errors=True)
                try:
                    warnings = export_tree(repo, sha, partial, low_priority=low_priority)
                except GitError as e:
                    raise SourceError(str(e)) from e
                (partial / MARKER).write_text(json.dumps({"repo": str(repo), "sha": sha, "warnings": warnings}))
                trash = dest.with_name(f"{dest.name}.old-{os.getpid()}-{threading.get_ident()}")
                with self._lock:
                    if dest.exists():
                        dest.rename(trash)
                    partial.rename(dest)
                    if pin:
                        self._pins[dest] += 1
                shutil.rmtree(trash, ignore_errors=True)
                return dest, warnings
            finally:  # also when the daemon stops mid-export: a partial folder is never taken for an export
                shutil.rmtree(partial, ignore_errors=True)
                with self._lock:
                    self._exporting -= {dest, partial}

    def _reuse(self, dest: Path, still_valid, pin: bool) -> tuple[Path, list[str]] | None:
        """The done, valid export in `dest` (pinned if asked), or None. Takes no export's lock."""
        marker = dest / MARKER
        if not marker.exists() or (still_valid is not None and not still_valid(dest)):
            return None
        try:
            warnings = json.loads(marker.read_text())["warnings"]
        except OSError:  # removed meanwhile by the gc
            return None
        with self._lock:
            if dest in self._exporting or not marker.exists():  # being redone, or gone
                return None
            if pin:
                self._pins[dest] += 1
        return dest, warnings

    def status(self) -> dict[str, dict[str, dict]]:
        return {
            version: {name: {"path": str(src.path), "branch": src.branch, "sha": rev_parse(src.path, src.branch)}
                      for name, src in vc.sources.items()}
            for version, vc in self.cfg.versions.items()
        }

    def gc(self, keep: set[Path]) -> list[Path]:
        """Remove the exports not in `keep` and not pinned. Waits for no export: a folder being written
        (or redone) is left alone; the rest is moved aside under the short lock, then deleted."""
        removed: list[Path] = []
        trash: list[Path] = []
        with self._lock:
            for root in (self.src_root, self.tree_root):
                if not root.is_dir():
                    continue
                for d in sorted(root.iterdir()):
                    if d in keep or d in self._pins or d in self._exporting:
                        continue
                    if d.name.startswith(".gc-"):  # an earlier gc's, still being deleted (or left behind)
                        trash.append(d)
                        continue
                    aside = d.with_name(f".gc-{d.name}-{os.getpid()}-{threading.get_ident()}")
                    try:
                        d.rename(aside)
                    except OSError:
                        continue
                    trash.append(aside)
                    removed.append(d)
        for d in trash:
            shutil.rmtree(d, ignore_errors=True)
        return removed


def _submodules_exported(repo: Path, sha: str, dest: Path) -> bool:
    """False when a submodule the export of `repo` at `sha` left empty can now be exported: it was
    initialized since (as the missing-dependency error tells the user to do)."""
    for path, sub_sha in submodules(repo, sha):
        sub_repo, out = repo / path, dest / path
        if ((sub_repo / ".git").exists() and rev_parse(sub_repo, sub_sha) is not None
                and not (out.is_dir() and any(out.iterdir()))):
            return False
    return True
