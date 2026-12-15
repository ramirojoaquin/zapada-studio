"""Sound packs: the instrument libraries (SFZ and their samples) the app downloads into the sounds folder.

The single source is `sound_libraries.json`, written by `scripts/build_sound_manifest.py`: the libraries (name, author,
license, repository and pinned commit) and the packs (the files each one needs, with sha256, size and URL). A pack is
a family of instruments (woodwinds, brass, strings, harpsichord and mallets) or a single library (drums, guitar, bass,
double bass, synthesizer); the woodwinds one comes down on the first
start (`first_start_downloads`) and the others on demand (`zapada-studio install-sounds <pack>`). The files go to the
same folder `INSTRUMENT_SOUNDS` reads them from, through the same verified download as the models
(`model_downloads`). Standard library plus the runtime modules.
"""
from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from zapada.errors import run_cli
from zapada.progress import PlannedStep, ProgressReporter
from zapada.runtime import locations, model_downloads
from zapada.runtime.model_downloads import ModelFile, ProgressCallback

MANIFEST_PATH = Path(__file__).with_name("sound_libraries.json")
DOWNLOAD_STEP = "download-sounds"


@dataclass(frozen=True)
class SoundPack:
    id: str
    name: str
    is_first_start: bool
    libraries: tuple[str, ...]
    files: tuple[ModelFile, ...]

    @property
    def size(self) -> int:
        return sum(model_file.size for model_file in self.files)


@cache
def load_packs() -> dict[str, SoundPack]:
    document = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    packs = {}
    for entry in document["packs"]:
        files = tuple(ModelFile(item["name"], item["sha256"], int(item["size"]), tuple(item["urls"]))
                      for item in entry["files"])
        packs[entry["id"]] = SoundPack(entry["id"], entry["name"], entry["is_first_start"],
                                       tuple(entry["libraries"]), files)
    return packs


def missing_files(pack: SoundPack, environ: Mapping[str, str] | None = None) -> list[ModelFile]:
    return model_downloads.missing_model_files(locations.sounds_dir(environ), list(pack.files))


def is_installed(pack: SoundPack, environ: Mapping[str, str] | None = None) -> bool:
    return not missing_files(pack, environ)


def pack_providing(sampled: str) -> SoundPack | None:
    """The pack that carries the file `sampled` (an SFZ relative to the sounds folder), if there is one."""
    return next((pack for pack in load_packs().values() if any(item.name == sampled for item in pack.files)), None)


def remove_pack(pack_id: str, environ: Mapping[str, str] | None = None) -> int:
    """Deletes the files of a pack that are in the sounds folder (and the folders that stay empty); returns how many.
    Only what the pack downloaded goes, so a file of the person's own next to it stays."""
    directory = locations.sounds_dir(environ)
    removed = 0
    for model_file in load_packs()[pack_id].files:
        path = directory / model_file.name
        if path.is_file():
            path.unlink()
            removed += 1
    for folder in sorted((path for path in directory.rglob("*") if path.is_dir()), reverse=True):
        if not any(folder.iterdir()):
            folder.rmdir()
    return removed


def ensure_pack(pack_id: str, on_bytes: ProgressCallback | None = None,
                environ: Mapping[str, str] | None = None) -> list[Path]:
    """Leaves the files of the pack in the sounds folder, downloading those missing and verifying the rest."""
    pack = load_packs()[pack_id]
    directory = locations.sounds_dir(environ)
    for model_file in pack.files:
        (directory / model_file.name).parent.mkdir(parents=True, exist_ok=True)
    return model_downloads.ensure_model_files(list(pack.files), directory, on_bytes)


def run_install_sounds(arguments: Sequence[str]) -> int:
    """install-sounds [pack ...]: downloads the packs (all of them without arguments)."""
    packs = load_packs()
    unknown = [name for name in arguments if name not in packs]
    if unknown:
        print(f"Unknown pack {unknown[0]!r}. Packs: {', '.join(packs)}", file=sys.stderr)
        return 1

    def install() -> int:
        reporter = ProgressReporter()
        reporter.plan([PlannedStep(DOWNLOAD_STEP)])
        names = list(arguments or packs)
        total = sum(sum(item.size for item in missing_files(packs[name])) for name in names)
        finished = 0
        with reporter.step(DOWNLOAD_STEP):
            for pack_id in names:
                pack_total = sum(item.size for item in missing_files(packs[pack_id]))
                ensure_pack(pack_id, lambda done, _size, base=finished: reporter.update(
                    DOWNLOAD_STEP, base + done, total, "bytes"))
                finished += pack_total
                print(f"Installed: {packs[pack_id].name} in {locations.sounds_dir()}", flush=True)
        return 0

    return run_cli(install)
