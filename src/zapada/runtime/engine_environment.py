"""The AI engine an installed app downloads on its first start (PyTorch and the engines' own packages, see
`zapada.runtime.engine_setup`): where its packages live and how the app and the engines' processes see them.

It is a plain folder of packages (`uv pip install --target`), not a virtual environment: an AppImage is mounted at a
different path on every start, and a virtual environment records the path of its Python. The folder goes last on
`sys.path` of the app and on the `PYTHONPATH` of the engines, so the packages the app brings always win; the engine
never repeats them (its manifest leaves the app's packages out). In a development checkout the folder does not exist
and everything comes from the `.venv`. Standard library only.
"""
from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from zapada.runtime import locations

SITE_PACKAGES = "site-packages"


def engine_site_packages(environ: Mapping[str, str] | None = None) -> Path:
    return locations.engines_dir(environ) / SITE_PACKAGES


def installed_site_packages(environ: Mapping[str, str] | None = None) -> Path | None:
    folder = engine_site_packages(environ)
    return folder if folder.is_dir() else None


def append_engine_path(python_path: str, environ: Mapping[str, str] | None = None) -> str:
    """`python_path` (a PYTHONPATH) with the installed engine at the end, if there is one and it is not there yet."""
    folder = installed_site_packages(environ)
    entries = [entry for entry in python_path.split(os.pathsep) if entry]
    if folder is not None and str(folder) not in entries:
        entries.append(str(folder))
    return os.pathsep.join(entries)


def activate(environ: Mapping[str, str] | None = None) -> Path | None:
    """Makes the installed engine importable in this process (last on sys.path) and returns its folder; None if there
    is none. Called at start and again when the first-start download finishes."""
    folder = installed_site_packages(environ)
    if folder is not None and str(folder) not in sys.path:
        sys.path.append(str(folder))
        importlib.invalidate_caches()
    return folder
