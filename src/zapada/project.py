"""Datos públicos del proyecto en un solo lugar: el repositorio, el correo de contacto, el receptor de reportes, la
versión instalada y la descripción. Sin Qt."""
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
    """Base del receptor de reportes: la variable ZAPADA_REPORTS_URL (pruebas y forks) o la del proyecto, sin barra
    final."""
    return (os.environ.get(REPORTS_URL_VARIABLE) or DEFAULT_REPORTS_URL).rstrip("/")


def read_pyproject_field(field: str) -> str:
    """Un campo de [project] en pyproject.toml, para cuando la app corre desde el código fuente sin instalar."""
    with (PROJECT_ROOT / "pyproject.toml").open("rb") as pyproject:
        return tomllib.load(pyproject)["project"][field]


def read_version() -> str:
    """Versión del paquete instalado; si la app corre desde el código fuente, la de pyproject.toml."""
    try:
        return metadata.version("zapada-studio")
    except metadata.PackageNotFoundError:
        return read_pyproject_field("version")


def read_description() -> str:
    """Descripción corta del proyecto (la de pyproject.toml): la usa el acceso del escritorio."""
    try:
        return metadata.metadata("zapada-studio")["Summary"]
    except metadata.PackageNotFoundError:
        return read_pyproject_field("description")
