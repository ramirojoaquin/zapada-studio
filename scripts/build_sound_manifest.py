"""Builds `src/zapada/runtime/sound_libraries.json`: the sound packs the app downloads.

It reads a local copy of the libraries (the sounds folder, `ZAPADA_SOUNDS_DIR` or the argument), follows every SFZ that
`INSTRUMENT_SOUNDS` maps (its `#include`s, `#define`s and `sample=` lines) and writes, per pack, each file with its
sha256, its size and its URL at the pinned commit of the library's repository. Every library the app maps is listed;
the `$sample_dir` variable of the Karoryfer libraries is resolved with the `samples_dir` of the instrument that maps
them, and each library's license file travels with its pack. A percussion kit (zapada.audio.percussion_kits) brings
its base SFZ whole and, of each other piece, its SFZ and the samples of its key; every kit goes to the drums pack.

    python scripts/build_sound_manifest.py [sounds-folder]
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

from zapada.audio.instrument_sounds import INSTRUMENT_SOUNDS
from zapada.audio.percussion_kits import kit_files
from zapada.instruments.catalog import load_catalog
from zapada.runtime import locations

SAMPLE_SUFFIXES = (".wav", ".flac", ".ogg")
MANIFEST = Path(__file__).resolve().parents[1] / "src/zapada/runtime/sound_libraries.json"

LIBRARIES = (
    {"id": "vsco2-ce", "folder": "orchestra/vsco2-ce", "name": "Versilian Studios Chamber Orchestra 2 CE",
     "author": "Versilian Studios and Sam Gossner", "license": "CC0-1.0", "repository": "sgossner/VSCO-2-CE",
     "commit": "6dd651d55dde97fd4028699be9d4481f26917891"},
    {"id": "vcsl", "folder": "orchestra/vcsl", "name": "Versilian Community Sample Library",
     "author": "Versilian Studios and contributors", "license": "CC0-1.0", "repository": "sgossner/VCSL",
     "commit": "dfcf4a4918771eee884b96ad4493de82ef84daf6"},
    {"id": "mtg-solosax", "folder": "winds/mtg-solosax", "name": "MTG Solo Saxophones",
     "author": "Music Technology Group, Universitat Pompeu Fabra", "license": "CC-BY-4.0",
     "repository": "sfzinstruments/MTG.SoloSax", "commit": "b494d256549b3d088fdec176ce82867f8a1f58b2"},
    {"id": "naked-drums", "folder": "drums/naked-drums", "name": "Naked Drums", "author": "Wilkinson Audio",
     "license": "CC-BY-4.0", "repository": "sfzinstruments/WilkinsonAudio.NakedDrums",
     "commit": "407732a548606ac715ad8f3fbac63d9f4df77c0d", "license_file": "LICENSE"},
    {"id": "shinyguitar", "folder": "guitar/shinyguitar", "name": "Shinyguitar", "author": "Karoryfer Samples",
     "license": "CC0-1.0", "repository": "sfzinstruments/karoryfer.shinyguitar",
     "commit": "57243cca85277dbcc120ce17c6178032f93c80f3", "license_file": "LICENSE"},
    {"id": "black-and-blue-basses", "folder": "bass/black-and-blue-basses", "name": "Black and Blue Basses",
     "author": "Karoryfer Samples", "license": "CC0-1.0",
     "repository": "sfzinstruments/karoryfer.black-and-blue-basses",
     "commit": "6e7d674cdb41be7a54dbccb15472401ad01099b9", "license_file": "license"},
    {"id": "caveman-cosmonaut", "folder": "synth/caveman-cosmonaut", "name": "Caveman Cosmonaut",
     "author": "Karoryfer Samples", "license": "CC0-1.0", "repository": "sfzinstruments/karoryfer.caveman-cosmonaut",
     "commit": "9de9bcfcbc6d2b20bea5c1116cd07a310febc339", "license_file": "LICENSE"},
    {"id": "dsmolken-double-bass", "folder": "strings/dsmolken-double-bass", "name": "Double bass (Otto Rubner, 1958)",
     "author": "D. Smolken", "license": "CC0-1.0", "repository": "sfzinstruments/dsmolken.double-bass",
     "commit": "c2985eb647109d2a8f30a70071e3e163339d7396", "license_file": "LICENSE"},
)

PACKS = (
    {"id": "woodwinds", "name": "Woodwinds and harmonicas", "families": ("woodwind", "harmonica")},
    {"id": "brass", "name": "Brass", "families": ("brass",)},
    {"id": "strings", "name": "Orchestral strings", "families": ("bowed",)},
    {"id": "keys-and-mallets", "name": "Harpsichord, harp, mallets and timpani",
     "families": ("keyboard", "percussion")},
    {"id": "drums", "name": "Drums and percussion", "libraries": ("naked-drums",), "percussion_kits": True},
    {"id": "guitar", "name": "Guitar", "libraries": ("shinyguitar",)},
    {"id": "bass", "name": "Electric bass", "libraries": ("black-and-blue-basses",)},
    {"id": "double-bass", "name": "Double bass", "libraries": ("dsmolken-double-bass",)},
    {"id": "synth", "name": "Synthesizer", "libraries": ("caveman-cosmonaut",)},
)


def read_references(sfz: Path, root: Path, variables: dict[str, str] | None = None) -> set[Path]:
    """Every file an SFZ needs: itself, what it includes and the samples of its regions. The text is read in order, as
    a player does: an `#include` goes in place and a `#define` can be redefined between two regions (Naked Drums
    redefines `$RR` and `$CODE_01` before each region), so each `sample=` is expanded with the definitions in force at
    that line. `variables` are the ones the player provides, such as `$sample_dir`."""
    needed: set[Path] = set()
    defines: dict[str, str] = dict(variables or {})
    state = {"default_path": ""}

    def substitute(line: str) -> str:
        for _ in range(8):
            before = line
            for name in sorted(defines, key=len, reverse=True):
                line = line.replace(name, defines[name])
            if line == before:
                break
        return line

    def read(path: Path, stack: tuple[Path, ...]) -> None:
        if path in stack:
            raise SystemExit(f"#include loop at {path}")
        needed.add(path)
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if match := re.match(r'\s*#include\s+"([^"]+)"', line):
                read(root / match.group(1).replace("\\", "/"), (*stack, path))
                continue
            if match := re.match(r"\s*#define\s+(\$\w+)\s+(\S+)", line):
                defines[match.group(1)] = substitute(match.group(2))
                continue
            line = substitute(line)
            if match := re.search(r"default_path=(.*?)(?=\s+\w+=|\s*$)", line):
                state["default_path"] = match.group(1).replace("\\", "/")
            for sample in re.finditer(r"sample=(.+?)(?=\s+\w+=|\s*$|\s*<)", line):
                name = sample.group(1).strip().replace("\\", "/")
                if not name.startswith("*"):  # `*silence`, `*sine`...: generated by the player, not a file
                    needed.add(root / state["default_path"] / name)

    read(sfz, ())
    return needed


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def build(sounds: Path) -> dict:
    families = {instrument.id: instrument.family for instrument in load_catalog().instruments}
    library_of = {library["folder"]: library for library in LIBRARIES}
    pack_of = {family: pack for pack in PACKS for family in pack.get("families", ())}
    pack_of_library = {name: pack for pack in PACKS for name in pack.get("libraries", ())}
    kits_pack = next(pack for pack in PACKS if pack.get("percussion_kits"))
    files_by_pack: dict[str, dict[str, Path]] = defaultdict(dict)
    for instrument_id, sound in INSTRUMENT_SOUNDS.items():
        folder = next((folder for folder in library_of if sound.sampled and sound.sampled.startswith(folder)), None)
        if folder is None:
            continue
        library = library_of[folder]
        pack = (kits_pack if sound.kit is not None else
                pack_of_library.get(library["id"]) or pack_of.get(families.get(instrument_id, "")))
        if pack is None:
            continue
        sfz = sounds / sound.sampled
        root = sfz.parent
        variables = {"$sample_dir": str(sounds / sound.samples_dir)} if sound.samples_dir else None
        has_root = sound.kit is None or sound.kit.has_base
        references = read_references(sfz, root, variables) if has_root else set()
        if sound.kit is not None:
            references |= kit_files(sound.kit, sounds)
        if library.get("license_file"):
            references.add(sounds / folder / library["license_file"])
        for path in references:
            if not path.is_file():
                if path.suffix.lower() in SAMPLE_SUFFIXES:
                    print(f"{instrument_id}: sample the library itself lacks, left out: {path.name}", file=sys.stderr)
                    continue
                raise SystemExit(f"{instrument_id}: missing {path}")
            path = Path(os.path.normpath(path))
            files_by_pack[pack["id"]][path.relative_to(sounds).as_posix()] = path
    packs = []
    for pack in PACKS:
        entries = []
        for name, path in sorted(files_by_pack[pack["id"]].items()):
            folder = next(folder for folder in library_of if name.startswith(folder + "/"))
            library = library_of[folder]
            relative = name[len(folder) + 1:]
            url = f"https://raw.githubusercontent.com/{library['repository']}/{library['commit']}/{quote(relative)}"
            entries.append({"name": name, "sha256": file_digest(path), "size": path.stat().st_size, "urls": [url]})
        packs.append({"id": pack["id"], "name": pack["name"],
                      "libraries": sorted({next(library["id"] for library in LIBRARIES if entry["name"].startswith(
                          library["folder"] + "/")) for entry in entries}), "files": entries})
    libraries = [{key: library[key] for key in ("id", "folder", "name", "author", "license", "repository", "commit")}
                 for library in LIBRARIES]
    return {"version": 1, "libraries": libraries, "packs": packs}


if __name__ == "__main__":
    sounds_folder = Path(sys.argv[1]) if len(sys.argv) > 1 else locations.sounds_dir()
    document = build(sounds_folder)
    MANIFEST.write_text(json.dumps(document, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for pack in document["packs"]:
        print(pack["id"], len(pack["files"]), sum(entry["size"] for entry in pack["files"]) >> 20, "MB")
