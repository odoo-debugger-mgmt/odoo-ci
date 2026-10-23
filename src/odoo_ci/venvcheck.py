"""Compare the project venv with what runbot installs. Runbot runs `pip install -r` on the
requirements.txt of every repo in a build (Odoo's, the client repo's) on top of an image with a few
test packages Odoo does not list (`build.py` `_make_pip_command`, `data/dockerfile_data.xml`).

The venv is only asked which packages it has (`PROBE`: stdlib only, it may not have `packaging`);
odoo-ci parses the requirement files and evaluates their markers for the venv's Python."""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from .errors import OdooCiError
from .worker import install_command

if TYPE_CHECKING:
    from .sources import Snapshot

# Test-only packages runbot's image has but Odoo's requirements.txt does not list (Step 0).
# Without websocket-client Odoo *skips* every browser test (tours and JS suites).
RUNBOT_EXTRAS = ["websocket-client", "phonenumbers", "pdfminer.six"]
# Other python3-* packages of runbot's default image that Odoo 18 or enterprise imports
# (dockerfile_data.xml:74). Without them Odoo skips the tests needing them. Checked by doctor only.
RUNBOT_IMAGE_PACKAGES = ["aiosmtpd", "paramiko", "xmlsec", "dbfread", "google-auth", "PyJWT", "mock", "suds"]


def image_packages(info: "VenvInfo") -> list[str]:
    """RUNBOT_IMAGE_PACKAGES, plus rl-renderPM beside reportlab 4: Odoo installs it on Windows only,
    as Ubuntu's reportlab deb (runbot's image) includes renderPM; base's barcode tests need it."""
    version = info.packages.get("reportlab", "")
    return RUNBOT_IMAGE_PACKAGES + (["rl-renderPM"] if version.split(".")[0].isdigit() and int(version.split(".")[0]) >= 4
                                    else [])

# The keys of packaging.markers.default_environment(), computed the same way inside the venv.
# Python 3.7 (an Odoo 16 venv) has no importlib.metadata: pkg_resources (setuptools) lists them there.
PROBE = """\
import json, os, platform, re, sys
def full(info):
    version = "%d.%d.%d" % (info.major, info.minor, info.micro)
    return version if info.releaselevel == "final" else version + info.releaselevel[0] + str(info.serial)
markers = {
    "implementation_name": sys.implementation.name,
    "implementation_version": full(sys.implementation.version),
    "os_name": os.name,
    "platform_machine": platform.machine(),
    "platform_release": platform.release(),
    "platform_system": platform.system(),
    "platform_version": platform.version(),
    "python_full_version": platform.python_version(),
    "platform_python_implementation": platform.python_implementation(),
    "python_version": ".".join(platform.python_version_tuple()[:2]),
    "sys_platform": sys.platform,
}
try:
    import importlib.metadata
    dists = [(d.metadata["Name"], d.version) for d in importlib.metadata.distributions()]
except ImportError:
    try:
        import pkg_resources
    except ImportError:
        raise SystemExit("cannot list packages: Python %s has no importlib.metadata and the venv has "
                         "no pkg_resources (setuptools)" % ".".join(platform.python_version_tuple()[:2]))
    dists = [(d.project_name, d.version) for d in pkg_resources.working_set]
packages, seen = {}, set()
for name, version in dists:  # in sys.path order: the first one is imported
    key = name and re.sub(r"[-_.]+", "-", name).lower()
    if key and key not in seen:
        seen.add(key)
        packages[name] = version
print(json.dumps({"markers": markers, "packages": packages}))
"""


class VenvProbeError(OdooCiError):
    pass


@dataclass(frozen=True)
class VenvInfo:
    markers: dict[str, str]
    packages: dict[str, str]  # canonical name -> installed version


@dataclass(frozen=True)
class Gap:
    name: str  # as written in the requirement
    spec: str  # the requirement without its marker: what to install
    have: str | None  # installed version, None when missing
    source: str  # where the requirement comes from


def probe(python: Path) -> VenvInfo:
    """The marker environment and installed packages of `python`, in one subprocess."""
    try:
        proc = subprocess.run([str(python), "-c", PROBE], capture_output=True, text=True,
                              timeout=60, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        raise VenvProbeError(f"{python}: {e}") from e
    if proc.returncode != 0:
        last = (proc.stderr.strip().splitlines() or [f"exit code {proc.returncode}"])[-1]
        raise VenvProbeError(f"{python}: {last}")
    try:
        data = json.loads(proc.stdout)
        markers, packages = dict(data["markers"]), dict(data["packages"])
    except (ValueError, KeyError, TypeError) as e:
        raise VenvProbeError(f"{python} printed something else than its packages: "
                             f"{proc.stdout.strip()[:200]!r}") from e
    return VenvInfo(markers, {canonicalize_name(name): version for name, version in packages.items()})


def parse_requirements(text: str) -> list[Requirement]:
    """The requirements of a requirements.txt, also one with a BOM or written by pip-compile (`\\`
    continuations, `--hash` options). Options (`-r`, `-e`, `--index-url`), bare URLs and lines that
    do not parse are skipped: runbot's pip would handle them, odoo-ci cannot check them."""
    found = []
    text = re.sub(r"\\\r?\n", " ", text.removeprefix("﻿"))
    for line in text.splitlines():
        line = re.sub(r"\s--hash[=\s]\S+", "", re.sub(r"(^|\s)#.*", "", line)).strip()
        if not line or line.startswith("-"):
            continue
        try:
            found.append(Requirement(line))
        except InvalidRequirement:
            continue
    return found


def _spec(requirement: Requirement) -> str:
    bare = Requirement(str(requirement))
    bare.marker = None
    return str(bare)


def _satisfied(requirement: Requirement, have: str) -> bool:
    if requirement.url or not requirement.specifier:
        return True
    try:
        version = Version(have)
    except InvalidVersion:
        return True  # cannot tell: do not report it
    return requirement.specifier.contains(version, prereleases=True)


def _applies(requirement: Requirement, environment: dict[str, str]) -> bool:
    if not requirement.marker:
        return True
    try:
        return requirement.marker.evaluate(environment)
    except Exception:  # noqa: BLE001 - a marker packaging cannot evaluate: cannot tell, do not report
        return False


def compare_all(info: VenvInfo, sources: list[tuple[str, list[Requirement]]]) -> list[Gap]:
    """The requirements that apply to this venv's Python and platform and are missing or at another
    version. `sources` in install order: a later source's requirement replaces an earlier one for the
    same package, as successive `pip install -r` do."""
    environment = {**info.markers, "extra": ""}
    wanted: dict[str, tuple[Requirement, str]] = {}
    for source, requirements in sources:
        for requirement in requirements:
            if _applies(requirement, environment):
                wanted[canonicalize_name(requirement.name)] = (requirement, source)
    gaps = []
    for key, (requirement, source) in wanted.items():
        have = info.packages.get(key)
        if have is None or not _satisfied(requirement, have):
            gaps.append(Gap(requirement.name, _spec(requirement), have, source))
    return gaps


def compare(info: VenvInfo, requirements: list[Requirement], source: str) -> list[Gap]:
    return compare_all(info, [(source, requirements)])


def extra_requirements(version: str) -> list[Requirement]:
    """What runbot's image adds for every build; Odoo 16 also needs pkg_resources to start."""
    extras = [Requirement(name) for name in RUNBOT_EXTRAS]
    if version == "16.0":
        extras.append(Requirement("setuptools<81"))
    return extras


def _names(items: list[str], limit: int | None) -> str:
    if limit is None or len(items) <= limit:
        return ", ".join(items)
    return f"{', '.join(items[:limit])} and {len(items) - limit} more"


def describe(gaps: list[Gap], limit: int | None = None) -> str:
    """`lacks a, b; c 1.0 (wants ==2.0)`: missing packages first, then other versions."""
    missing = [g.name for g in gaps if g.have is None]
    differ = [f"{g.name} {g.have} (wants {Requirement(g.spec).specifier})" for g in gaps if g.have is not None]
    parts = []
    if missing:
        parts.append(f"lacks {_names(missing, limit)}")
    if differ:
        parts.append(_names(differ, limit))
    return "; ".join(parts)


def requirement_files(snapshot: Snapshot, tree: Path) -> list[tuple[str, Path]]:
    """(label, path) of each requirements.txt runbot would install: at the root of every source
    export and of the client tree."""
    found = [(f"{name}/requirements.txt", rev.path / "requirements.txt") for name, rev in snapshot.revs.items()]
    found.append(("the repo's requirements.txt", tree / "requirements.txt"))
    return [(label, path) for label, path in found if path.is_file()]


def venv_warning(python: Path, files: list[tuple[str, Path]], version: str) -> str | None:
    """One line for a run's warnings when the venv lacks or differs from what runbot installs."""
    try:
        info = probe(python)
    except VenvProbeError as e:
        return f"could not list the project venv's packages: {e}"
    try:  # advisory: never let a surprise in a requirement file stop the run
        gaps = compare_all(info, [("runbot's image", extra_requirements(version)),
                                  *((label, parse_requirements(path.read_text(errors="replace")))
                                    for label, path in files)])
    except Exception as e:  # noqa: BLE001
        return f"could not check the project venv: {e}"
    if not gaps:
        return None
    text = f"the project venv differs from what runbot installs: {describe(gaps, limit=5)}."
    if any(g.have is None and g.name == "websocket-client" for g in gaps):
        text += " Without websocket-client every browser test (tours, JS suites) is skipped here."
    if any(g.have is not None for g in gaps):
        text += " Other versions than runbot's can change test results."
    return f"{text} Install: {install_command(python, [g.spec for g in gaps])}"
