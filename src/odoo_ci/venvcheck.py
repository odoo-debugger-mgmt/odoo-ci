"""Compare the project venv with what runbot installs. Runbot runs `pip install -r` on the
requirements.txt of every repo in a build (Odoo's, the client repo's) on top of an image with a few
test packages Odoo does not list (`build.py` `_make_pip_command`, `data/dockerfile_data.xml`).

The venv is only asked which packages it has (`PROBE`: stdlib only, it may not have `packaging`);
odoo-ci parses the requirement files and evaluates their markers for the venv's Python."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from .errors import OdooCiError

# Test-only packages runbot's image has but Odoo's requirements.txt does not list (Step 0).
# Without websocket-client Odoo *skips* every browser test (tours and JS suites).
RUNBOT_EXTRAS = ["websocket-client", "phonenumbers", "pdfminer.six"]
# Other python3-* packages of runbot's default image that Odoo 18 or enterprise imports
# (dockerfile_data.xml:74). Without them Odoo skips the tests needing them. Checked by doctor only.
RUNBOT_IMAGE_PACKAGES = ["aiosmtpd", "paramiko", "xmlsec", "dbfread", "google-auth", "PyJWT", "mock", "suds"]

# The keys of packaging.markers.default_environment(), computed the same way inside the venv.
PROBE = """\
import importlib.metadata, json, os, platform, sys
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
packages = {}
for dist in importlib.metadata.distributions():
    name = dist.metadata["Name"]
    if name:
        packages[name] = dist.version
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
    """The requirements of a requirements.txt. Options (`-r`, `-e`, `--index-url`), bare URLs and
    lines that do not parse are skipped: runbot's pip would handle them, odoo-ci cannot check them."""
    found = []
    for line in text.splitlines():
        line = line.split(" #", 1)[0].strip() if not line.lstrip().startswith("#") else ""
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


def compare(info: VenvInfo, requirements: list[Requirement], source: str) -> list[Gap]:
    """The requirements that apply to this venv's Python and platform and are missing or at
    another version."""
    environment = {**info.markers, "extra": ""}
    gaps = []
    for requirement in requirements:
        if requirement.marker and not requirement.marker.evaluate(environment):
            continue
        have = info.packages.get(canonicalize_name(requirement.name))
        if have is None or not _satisfied(requirement, have):
            gaps.append(Gap(requirement.name, _spec(requirement), have, source))
    return gaps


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
