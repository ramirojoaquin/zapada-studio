"""The two folders a person may choose before using the app: the library (projects and quick works) and the temporary
files (the cache). They are written to the `[paths]` table of config.toml, the same keys the Settings window and
`ZAPADA_LIBRARY_DIR` / `ZAPADA_CACHE_DIR` use (format in docs/formats.md, "Locations and configuration").

Two callers: the first start window (macOS and Linux, and Windows when the installer did not ask) and the command
`configure-paths`, which the Windows installer runs after copying the files when the person opened its "Advanced"
page. Without Qt.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from zapada.runtime import locations


def is_chosen(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the library or the cache folder was already decided (variable or config.toml), by the installer or by
    the person: then the first start window does not offer them again."""
    environment = os.environ if environ is None else environ
    keys = (locations.LIBRARY, locations.CACHE)
    if any(environment.get(locations.LOCATIONS_BY_KEY[key].variable) for key in keys):
        return True
    configured = locations.read_configured_paths(environment)
    return any(key in configured for key in keys)


def default_cache_dir() -> Path:
    """The cache folder when there is no variable or config.toml."""
    return locations.LOCATIONS_BY_KEY[locations.CACHE].default(lambda key: locations.resolve(key, {}))


def configure_data_folders(library: Path | None, cache: Path | None,
                           environ: Mapping[str, str] | None = None) -> Path:
    """Saves the chosen folders and keeps the rest of config.toml. None leaves that folder as it is; a folder equal to
    its default is removed from the file (it goes back to the default). The library also releases `projects` and
    `quick`, like Settings does. Nothing is created or moved: the app makes the folders when it first writes in
    them."""
    if library is not None:
        locations.set_library_dir(None if library == locations.default_library_dir() else library, environ)
    if cache is not None:
        locations.update_configured_paths({locations.CACHE: None if cache == default_cache_dir() else cache}, environ)
    return locations.config_file(environ)


def run_configure_paths(arguments: Sequence[str]) -> int:
    """configure-paths [--library FOLDER] [--cache FOLDER]: the command of the Windows installer's Advanced page."""
    parser = argparse.ArgumentParser(prog="configure-paths", description="Saves the library and cache folders")
    parser.add_argument("--library", type=Path, help="Folder for projects and quick works")
    parser.add_argument("--cache", type=Path, help="Folder for temporary files")
    received = parser.parse_args(arguments)
    for name, folder in (("library", received.library), ("cache", received.cache)):
        if folder is not None and not folder.expanduser().is_absolute():
            print(f"The {name} folder must be an absolute path: {folder}", file=sys.stderr)
            return 1
    configure_data_folders(received.library and received.library.expanduser(),
                           received.cache and received.cache.expanduser())
    return 0
