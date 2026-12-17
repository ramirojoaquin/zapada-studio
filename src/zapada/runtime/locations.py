"""Where Zapada Studio keeps everything: the library of works, the models and sounds, the caches and the settings.

It is the only place that decides paths (format in docs/formats.md, "Locations and configuration"). Each location
comes, in this order, from its `ZAPADA_*` variable, from the `[paths]` table of `config.toml` and from its default,
which `platformdirs` gives per system. Without Qt or torch: the app, the CLI and the engines import it (the engines get
each location already resolved in its environment variable, see `environment_for_engines`). `platformdirs` is imported
only when a default is needed: an engine with all its variables set does not need it.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from zapada.files import write_text_atomically

logger = logging.getLogger(__name__)

# Each system names the folder its own way: lowercase with a hyphen on Linux, the product name on Windows and macOS.
LINUX_APPLICATION_NAME = "zapada-studio"
DESKTOP_APPLICATION_NAME = "Zapada Studio"
APPLICATION_NAME = LINUX_APPLICATION_NAME if sys.platform.startswith("linux") else DESKTOP_APPLICATION_NAME
LIBRARY_FOLDER_NAME = "Zapada Studio"
PROJECTS_FOLDER_NAME = "Projects"
QUICK_FOLDER_NAME = "Quick"
CONFIG_DIR_VARIABLE = "ZAPADA_CONFIG_DIR"
CONFIG_FILE_NAME = "config.toml"
PATHS_TABLE = "paths"

LIBRARY = "library"
PROJECTS = "projects"
QUICK = "quick"
DATA = "data"
CACHE = "cache"
SOUNDS = "sounds"
PIANO = "piano"
MODELS = "models"
ALIGN_MODELS = "align_models"
TORCH_HOME = "torch_home"
HF_HOME = "hf_home"
PROXIES = "proxies"
OMR_WORK = "omr_work"
OBSERVED_COSTS = "observed_costs"
BIN = "bin"
LIB = "lib"
ENGINES = "engines"
LOGS = "logs"
VENDOR = "vendor"
OMR_STATE = "omr_state"
TEMP = "temp"


@dataclass(frozen=True)
class Location:
    """A location: its key in `[paths]`, its environment variable and how its default is computed from the others
    (the function receives `resolve`)."""

    key: str
    variable: str
    default: Callable[[Callable[[str], Path]], Path]


def _user_data() -> Path:
    import platformdirs
    return platformdirs.user_data_path(APPLICATION_NAME, appauthor=False)


def _user_cache() -> Path:
    import platformdirs
    return platformdirs.user_cache_path(APPLICATION_NAME, appauthor=False)


def _user_documents() -> Path:
    import platformdirs
    return platformdirs.user_documents_path()


LOCATIONS: tuple[Location, ...] = (
    Location(LIBRARY, "ZAPADA_LIBRARY_DIR", lambda resolve: _user_documents() / LIBRARY_FOLDER_NAME),
    Location(PROJECTS, "ZAPADA_PROJECTS_DIR", lambda resolve: resolve(LIBRARY) / PROJECTS_FOLDER_NAME),
    Location(QUICK, "ZAPADA_QUICK_DIR", lambda resolve: resolve(LIBRARY) / QUICK_FOLDER_NAME),
    Location(DATA, "ZAPADA_DATA_DIR", lambda resolve: _user_data()),
    Location(CACHE, "ZAPADA_CACHE_DIR", lambda resolve: _user_cache()),
    Location(SOUNDS, "ZAPADA_SOUNDS_DIR", lambda resolve: resolve(DATA) / "sounds"),
    Location(PIANO, "ZAPADA_PIANO_ROOT", lambda resolve: resolve(SOUNDS) / "piano"),
    Location(MODELS, "ZAPADA_SEPARATOR_MODELS", lambda resolve: resolve(DATA) / "models" / "separation"),
    Location(ALIGN_MODELS, "ZAPADA_ALIGN_MODELS", lambda resolve: resolve(DATA) / "models" / "align"),
    Location(TORCH_HOME, "ZAPADA_TORCH_HOME", lambda resolve: resolve(DATA) / "models" / "torch"),
    Location(HF_HOME, "ZAPADA_HF_HOME", lambda resolve: resolve(DATA) / "models" / "huggingface"),
    Location(PROXIES, "ZAPADA_PROXY_ROOT", lambda resolve: resolve(CACHE) / "proxies"),
    Location(OMR_WORK, "ZAPADA_OMR_WORK", lambda resolve: resolve(CACHE) / "omr-work"),
    Location(OBSERVED_COSTS, "ZAPADA_OBSERVED_COSTS", lambda resolve: resolve(CACHE) / "observed-costs.json"),
    Location(BIN, "ZAPADA_BIN_DIR", lambda resolve: resolve(DATA) / "bin"),
    Location(LIB, "ZAPADA_LIB_DIR", lambda resolve: resolve(DATA) / "lib"),
    # The AI engine (PyTorch and the engines' packages) that an installed app downloads on its first start.
    Location(ENGINES, "ZAPADA_ENGINES_DIR", lambda resolve: resolve(DATA) / "engines"),
    Location(LOGS, "ZAPADA_LOGS_DIR", lambda resolve: resolve(DATA) / "logs"),
    # Third-party programs installed with one click: Audiveris, its tessdata and MuseScore.
    Location(VENDOR, "ZAPADA_VENDOR_DIR", lambda resolve: resolve(DATA) / "vendor"),
    # What Audiveris, the JVM, Qt and MuseScore write while the score engine runs (outside the read-only install).
    Location(OMR_STATE, "ZAPADA_OMR_STATE_DIR", lambda resolve: resolve(CACHE) / "omr-state"),
    # Where a step puts its temporary files when the system's temporary folder is too small (zapada.runtime.step_temp).
    Location(TEMP, "ZAPADA_TEMP_DIR", lambda resolve: resolve(CACHE) / "tmp"),
)
LOCATIONS_BY_KEY = {location.key: location for location in LOCATIONS}


def system_config_dir(application_name: str = APPLICATION_NAME) -> Path:
    """The configuration folder the system gives for `application_name` (without looking at `ZAPADA_CONFIG_DIR`)."""
    import platformdirs
    return platformdirs.user_config_path(application_name, appauthor=False)


def config_dir(environ: Mapping[str, str] | None = None) -> Path:
    """`ZAPADA_CONFIG_DIR` if set, or the system's settings folder for the application."""
    configured = (os.environ if environ is None else environ).get(CONFIG_DIR_VARIABLE)
    if configured:
        return Path(configured).expanduser()
    return system_config_dir()


def config_file(environ: Mapping[str, str] | None = None) -> Path:
    return config_dir(environ) / CONFIG_FILE_NAME


def read_configured_paths(environ: Mapping[str, str] | None = None) -> dict[str, Path]:
    """The paths of `[paths]` in config.toml, with `~` expanded. What does not fit (unknown key, a value that is not
    text, a relative path) is ignored with a warning; an unreadable file is ignored whole, also with a warning."""
    path = config_file(environ)
    try:
        with path.open("rb") as stream:
            table = tomllib.load(stream).get(PATHS_TABLE, {})
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as error:
        logger.warning("Unreadable configuration in %s: %s", path, error)
        return {}
    if not isinstance(table, dict):
        logger.warning("The [%s] table of %s is not a table", PATHS_TABLE, path)
        return {}
    configured: dict[str, Path] = {}
    for key, value in table.items():
        if key not in LOCATIONS_BY_KEY:
            logger.warning("Unknown location %r in %s", key, path)
        elif not isinstance(value, str) or not Path(value).expanduser().is_absolute():
            logger.warning("The location %r of %s must be an absolute path (text): %r", key, path, value)
        else:
            configured[key] = Path(value).expanduser()
    return configured


def _resolver(environ: Mapping[str, str] | None) -> Callable[[str], Path]:
    """A lookup of every location that reads config.toml at most once, however many keys are resolved with it."""
    environment = os.environ if environ is None else environ
    configured: dict[str, Path] | None = None

    def lookup(name: str) -> Path:
        nonlocal configured
        location = LOCATIONS_BY_KEY[name]
        from_variable = environment.get(location.variable)
        if from_variable:
            return Path(from_variable).expanduser()
        if configured is None:
            configured = read_configured_paths(environment)
        return configured.get(name) or location.default(lookup)

    return lookup


def resolve(key: str, environ: Mapping[str, str] | None = None) -> Path:
    """The location of `key`: its variable, or config.toml, or its default (which follows the other locations)."""
    return _resolver(environ)(key)


def write_configured_paths(paths: Mapping[str, Path], environ: Mapping[str, str] | None = None) -> Path:
    """Rewrites the `[paths]` table of config.toml with `paths` (replacing the previous one) atomically."""
    for key, value in paths.items():
        if key not in LOCATIONS_BY_KEY:
            raise KeyError(f"Unknown location: {key}")
        if not Path(value).is_absolute():
            raise ValueError(f"The location {key} must be an absolute path: {value}")
    target = config_file(environ)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"[{PATHS_TABLE}]"] + [f"{key} = {json.dumps(str(value), ensure_ascii=False)}"
                                    for key, value in paths.items()]
    write_text_atomically(target, "\n".join(lines) + "\n")
    return target


def update_configured_paths(changes: Mapping[str, Path | None], environ: Mapping[str, str] | None = None) -> Path:
    """Changes some locations of config.toml and keeps the rest; a None value returns that location to its default
    (removes the key)."""
    paths = read_configured_paths(environ)
    for key, value in changes.items():
        if value is None:
            paths.pop(key, None)
        else:
            paths[key] = value
    return write_configured_paths(paths, environ)


def environment_for_engines(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Every location resolved into its `ZAPADA_*` variable, plus `HF_HOME` and `TORCH_HOME` (unless the environment
    already brings its own): what the engine processes receive to read the same settings as the app."""
    resolve_location = _resolver(environ)
    resolved = {location.variable: str(resolve_location(location.key)) for location in LOCATIONS}
    environment = os.environ if environ is None else environ
    for engine_variable, key in (("HF_HOME", HF_HOME), ("TORCH_HOME", TORCH_HOME)):
        if not environment.get(engine_variable):
            resolved[engine_variable] = resolved[LOCATIONS_BY_KEY[key].variable]
    return resolved


def library_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(LIBRARY, environ)


def default_library_dir() -> Path:
    """The library folder when there is no variable or config.toml."""
    return LOCATIONS_BY_KEY[LIBRARY].default(lambda key: resolve(key, {}))


def is_library_fixed_by_variable(environ: Mapping[str, str] | None = None) -> bool:
    """The `ZAPADA_LIBRARY_DIR` variable rules over config.toml: if it is set, choosing another folder would have no
    effect."""
    return bool((os.environ if environ is None else environ).get(LOCATIONS_BY_KEY[LIBRARY].variable))


def set_library_dir(folder: Path | None, environ: Mapping[str, str] | None = None) -> Path:
    """Chooses the library folder (None: the default one). Releases `projects` and `quick` if they were set, so new
    works go to the chosen folder; it moves no work."""
    return update_configured_paths({LIBRARY: folder, PROJECTS: None, QUICK: None}, environ)


def projects_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(PROJECTS, environ)


def quick_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(QUICK, environ)


def sounds_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(SOUNDS, environ)


def piano_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(PIANO, environ)


def models_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(MODELS, environ)


def align_models_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(ALIGN_MODELS, environ)


def proxies_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(PROXIES, environ)


def omr_work_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(OMR_WORK, environ)


def observed_costs_file(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(OBSERVED_COSTS, environ)


def bin_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(BIN, environ)


def lib_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(LIB, environ)


def engines_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(ENGINES, environ)


def logs_dir(environ: Mapping[str, str] | None = None) -> Path:
    """Where the app keeps the readable logs of its long jobs."""
    return resolve(LOGS, environ)


def vendor_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(VENDOR, environ)


def temp_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(TEMP, environ)


def omr_state_dir(environ: Mapping[str, str] | None = None) -> Path:
    return resolve(OMR_STATE, environ)
