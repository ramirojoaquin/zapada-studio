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
CONTACT_EMAIL = "contacto@zapada.com.ar"
DEFAULT_REPORTS_URL = "https://zapada.com.ar/api"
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


def read_version() -> str:
    """Installed package's version; if the app runs from source, pyproject.toml's."""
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
