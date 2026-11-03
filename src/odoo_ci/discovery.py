"""Which remote and branch `odoo-ci config init` writes for each checkout it finds, and which
checkout wins when several compete for one version and kind (always said, never silent)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import gitutil
from .layout import Checkout

OFFICIAL_REPO = {"odoo": "odoo/odoo", "enterprise": "odoo/enterprise", "design-themes": "odoo/design-themes"}


def pick_remote(path: Path, kind: str) -> tuple[str | None, bool]:
    """(remote, official): the remote whose URL is the official repo, else origin, else the only one."""
    urls = gitutil.remote_urls(path)
    official = re.compile(rf"[/:]{re.escape(OFFICIAL_REPO[kind])}(\.git)?/?$")
    matching = sorted(name for name, url in urls.items() if official.search(url))
    if matching:
        return ("origin" if "origin" in matching else matching[0]), True
    if "origin" in urls:
        return "origin", False
    if len(urls) == 1:
        return next(iter(urls)), False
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
                out.append((f"also found: {names} (not used)", False))
        if not self.source.official:
            out.append(("no official remote: check `branch`", True))
        return out


def choose(sources: list[Source]) -> Choice:
    """Highest score wins (official +2, fetched +1); the first in discovery order on a tie."""
    best = max(sources, key=lambda s: s.score)  # max keeps the first of equals
    others = tuple(s for s in sources if s is not best)
    return Choice(best, others, any(s.score == best.score for s in others))
