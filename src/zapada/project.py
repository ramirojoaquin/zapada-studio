"""Datos públicos del proyecto en un solo lugar: el repositorio, el correo de contacto, el receptor de reportes y la
versión instalada. Sin Qt."""
from __future__ import annotations

import os
import tomllib
from importlib import metadata
from pathlib import Path

REPOSITORY_URL = "https://github.com/ramirojoaquin/zapada-studio"
ISSUES_URL = f"{REPOSITORY_URL}/issues"
CONTACT_EMAIL = "contacto@zapada.com.ar"
DEFAULT_REPORTS_URL = "https://zapada.com.ar/api"
REPORTS_URL_VARIABLE = "ZAPADA_REPORTS_URL"
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def reports_url() -> str:
    """Base del receptor de reportes: la variable ZAPADA_REPORTS_URL (pruebas y forks) o la del proyecto, sin barra final."""
    return (os.environ.get(REPORTS_URL_VARIABLE) or DEFAULT_REPORTS_URL).rstrip("/")


def read_version() -> str:
    """Versión del paquete instalado; si la app corre desde el código fuente, la de pyproject.toml."""
    try:
        return metadata.version("zapada-studio")
    except metadata.PackageNotFoundError:
        with (PROJECT_ROOT / "pyproject.toml").open("rb") as pyproject:
            return tomllib.load(pyproject)["project"]["version"]
