"""The project's public data in a single place: the repository, the contact email, the report receiver, the installed
version and the description. Without Qt."""
from __future__ import annotations

import os
import tomllib
from importlib import metadata
from pathlib import Path

REPOSITORY_URL = "https://github.com/ramirojoaquin/zapada-studio"
ISSUES_URL = f"{REPOSITORY_URL}/issues"
RELEASES_URL = f"{REPOSITORY_URL}/releases"
# Every release publishes latest.json as an asset; this address always answers with the newest one (no API limit).
LATEST_RELEASE_URL = f"{RELEASES_URL}/latest/download/latest.json"
# The detached Ed25519 signature of latest.json (base64), published next to it by the release workflow with the key of
# the repository secret ZAPADA_UPDATE_SIGNING_KEY. Without a signature that checks against UPDATE_PUBLIC_KEY an update
# is only announced, never installed by the app.
LATEST_RELEASE_SIGNATURE_URL = f"{LATEST_RELEASE_URL}.sig"
# The public key (base64 of its 32 bytes) printed by scripts/generate-update-key.py; its private half is the repository
# secret. With an empty key no signature is accepted, so the app never updates itself.
UPDATE_PUBLIC_KEY = "6B6ye2OJ10mAHwRi6Vvhpm+xuWQmXyRmdCGLfeOabaU="
AUTHOR = "Ramiro Gómez Massetti"
CONTACT_EMAIL = "contact@zapada.studio"
DEFAULT_REPORTS_URL = "https://zapada.studio/api"
REPORTS_URL_VARIABLE = "ZAPADA_REPORTS_URL"
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def reports_url() -> str:
    """Base of the report receiver: the ZAPADA_REPORTS_URL variable (tests and forks) or the project's, without a
    trailing slash."""
    return (os.environ.get(REPORTS_URL_VARIABLE) or DEFAULT_REPORTS_URL).rstrip("/")


def read_pyproject_field(field: str) -> str:
    """A field of [project] in pyproject.toml, for when the app runs from source without being installed."""
    with (PROJECT_ROOT / "pyproject.toml").open("rb") as pyproject:
        return tomllib.load(pyproject)["project"][field]


def find_release_mismatches(tag: str, root: Path = PROJECT_ROOT) -> list[str]:
    """Why `tag` cannot be released from the checkout at `root`, empty when nothing stops it. The version has a single
    source, pyproject.toml: the tag must be `v<version>` and CHANGELOG.md must have its `## [<version>]` section (the
    heading may go on with the date), or the installers, the app and latest.json would announce different versions."""
    with (root / "pyproject.toml").open("rb") as pyproject:
        version = tomllib.load(pyproject)["project"]["version"]
    mismatches = []
    if tag != f"v{version}":
        mismatches.append(f"the tag {tag} is not v{version}, the version of pyproject.toml")
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    if not any(line == f"## [{version}]" or line.startswith(f"## [{version}] ") for line in changelog):
        mismatches.append(f"CHANGELOG.md has no section ## [{version}]")
    return mismatches


def read_version() -> str:
    """The version of the code that runs: from a source checkout, its own pyproject.toml's (the metadata of an
    editable install keeps the version it had when it was installed); otherwise the installed package's."""
    if (PROJECT_ROOT / "pyproject.toml").is_file():
        return read_pyproject_field("version")
    try:
        return metadata.version("zapada-studio")
    except metadata.PackageNotFoundError:
        return read_pyproject_field("version")


def read_description() -> str:
    """Short description of the project (pyproject.toml's): the desktop launcher uses it. Running from a source
    checkout, its own pyproject.toml wins: the metadata of an editable install keeps the description it had when it
    was installed."""
    if (PROJECT_ROOT / "pyproject.toml").is_file():
        return read_pyproject_field("description")
    try:
        return metadata.metadata("zapada-studio")["Summary"]
    except metadata.PackageNotFoundError:
        return read_pyproject_field("description")
