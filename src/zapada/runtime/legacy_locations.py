"""Migración de las ubicaciones de versiones anteriores a `config.toml` (docs/formats.md, "Ubicaciones y configuración").

Las versiones anteriores guardaban todo en carpetas fijas. Al primer arranque con la versión nueva, si no hay
`config.toml` y esas carpetas existen con datos, se escribe un `config.toml` que apunta a ellas: todo sigue abriendo
igual y no se baja nada de nuevo. Solo escribe ese archivo: nunca mueve, copia ni borra datos.
"""
from __future__ import annotations

import logging
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from zapada.runtime import locations

logger = logging.getLogger(__name__)

# Cada ubicación heredada como componentes (relativos al home, salvo las que dicen otra cosa), no como texto: es el
# formato de las versiones viejas, no una ruta de esta máquina.
LEGACY_PROJECTS = ("projects",)
LEGACY_QUICK = ("scratch", "zapada")
LEGACY_PROXIES = ("scratch", "zapada-proxies")
LEGACY_MODELS_CACHE = ("zapada", "models")
LEGACY_RESOURCES = ("infra", "models")
LEGACY_SOUND_FAMILIES = ("piano", "bass", "guitar", "drums", "strings", "winds", "synth", "gm")
LEGACY_ALIGN = "align"
LEGACY_TORCH = "torch"
LEGACY_HUGGINGFACE = "huggingface"
WORK_FILE = ("Transcripcion", "obra.json")
LEGACY_LOCAL = (".local",)
LEGACY_BIN_PROGRAMS = ("sfizz_render", "sfizz_render.exe", "MuseScore4.AppImage")
LEGACY_LIB_PATTERN = "libsfizz*"
# Ubicaciones que se sumaron después de la primera versión de la migración: un config.toml ya escrito puede no tenerlas.
# Las demás no se completan en un config.toml existente porque quien las soltó a propósito (por ejemplo al elegir otra
# biblioteca) las perdería de nuevo en cada arranque.
LATE_KEYS = (locations.BIN, locations.LIB)


def holds_works(folder: Path) -> bool:
    """La carpeta tiene al menos una obra (una subcarpeta con Transcripcion/obra.json)."""
    try:
        return any(Path(child, *WORK_FILE).is_file() for child in folder.iterdir() if child.is_dir())
    except OSError:
        return False


def legacy_proxies_folder(home: Path, root: Path | None = None) -> Path:
    """Los proxies iban a un volumen aparte de la raíz (`root`, por defecto la raíz del sistema) en Linux y a una carpeta
    del home en el resto."""
    if sys.platform == "linux":
        return (Path(os.sep) if root is None else root).joinpath(*LEGACY_PROXIES)
    return home.joinpath(*LEGACY_PROXIES)


def holds_programs(folder: Path) -> bool:
    """La carpeta tiene alguno de los programas que dejaba la instalación anterior."""
    return any((folder / program).is_file() for program in LEGACY_BIN_PROGRAMS)


def holds_libraries(folder: Path) -> bool:
    """La carpeta tiene la biblioteca de sfizz que dejaba la instalación anterior."""
    try:
        return any(folder.glob(LEGACY_LIB_PATTERN))
    except OSError:
        return False


def find_other_name_paths(environ: Mapping[str, str] | None = None) -> dict[str, Path]:
    """Las rutas de `[paths]` de un config.toml guardado bajo el otro nombre de carpeta de la aplicación (`zapada-studio`
    en Linux, `Zapada Studio` en Windows y macOS): así una configuración escrita con el nombre anterior sigue valiendo.
    Con `ZAPADA_CONFIG_DIR` no hay otro nombre que mirar."""
    environment = dict(os.environ if environ is None else environ)
    if environment.get(locations.CONFIG_DIR_VARIABLE):
        return {}
    other = locations.system_config_dir(locations.OTHER_APPLICATION_NAME)
    if other == locations.config_dir(environment):
        return {}
    environment[locations.CONFIG_DIR_VARIABLE] = str(other)
    return locations.read_configured_paths(environment)


def find_legacy_paths(home: Path | None = None, environ: Mapping[str, str] | None = None,
                      root: Path | None = None) -> dict[str, Path]:
    """Las ubicaciones heredadas que existen en esta máquina, por clave de `[paths]`."""
    home = Path.home() if home is None else home
    environment = os.environ if environ is None else environ
    resources = home.joinpath(*LEGACY_RESOURCES)
    cache_home = Path(environment.get("XDG_CACHE_HOME") or home / ".cache")
    candidates = {
        locations.PROJECTS: (home.joinpath(*LEGACY_PROJECTS), holds_works),
        locations.QUICK: (home.joinpath(*LEGACY_QUICK), holds_works),
        locations.PROXIES: (legacy_proxies_folder(home, root), Path.is_dir),
        locations.MODELS: (cache_home.joinpath(*LEGACY_MODELS_CACHE), Path.is_dir),
        locations.SOUNDS: (resources, lambda folder: any((folder / family).is_dir() for family in LEGACY_SOUND_FAMILIES)),
        locations.ALIGN_MODELS: (resources / LEGACY_ALIGN, Path.is_dir),
        locations.TORCH_HOME: (resources / LEGACY_TORCH, Path.is_dir),
        locations.HF_HOME: (resources / LEGACY_HUGGINGFACE, Path.is_dir),
        locations.BIN: (home.joinpath(*LEGACY_LOCAL, "bin"), holds_programs),
        locations.LIB: (home.joinpath(*LEGACY_LOCAL, "lib"), holds_libraries),
    }
    return {key: folder for key, (folder, exists) in candidates.items() if exists(folder)}


def migrate_legacy_locations(home: Path | None = None, environ: Mapping[str, str] | None = None,
                             root: Path | None = None) -> Path | None:
    """Escribe config.toml con las ubicaciones heredadas si todavía no hay uno y hay algo que apuntar. Si ya hay uno,
    solo le suma las claves de `LATE_KEYS` que falten y cuya carpeta heredada existe, sin tocar ninguna clave escrita.
    Devuelve el archivo escrito, o None si no hizo nada."""
    if locations.config_file(environ).exists():
        configured = locations.read_configured_paths(environ)
        missing = {key: folder for key, folder in find_legacy_paths(home, environ, root).items()
                   if key in LATE_KEYS and key not in configured}
        if not missing:
            return None
        written = locations.write_configured_paths({**configured, **missing}, environ)
        logger.info("Ubicaciones de versiones anteriores sumadas a %s: %s", written, ", ".join(sorted(missing)))
        return written
    legacy = {**find_legacy_paths(home, environ, root), **find_other_name_paths(environ)}
    if not legacy:
        return None
    written = locations.write_configured_paths(legacy, environ)
    logger.info("Ubicaciones de versiones anteriores guardadas en %s: %s", written, ", ".join(sorted(legacy)))
    return written
