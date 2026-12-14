"""Builds `src/zapada/runtime/sound_libraries.json`: the sound packs the app downloads.

It reads a local copy of the libraries (the sounds folder, `ZAPADA_SOUNDS_DIR` or the argument), follows every SFZ that
`INSTRUMENT_SOUNDS` maps (its `#include`s, `#define`s and `sample=` lines) and writes, per pack, each file with its
sha256, its size and its URL at the pinned commit of the library's repository. Only the three libraries with a public
repository are listed; the others (drum, guitar, bass and synth libraries) are copied by hand, and an instrument
mapped to them falls back to General MIDI.

    python scripts/build_sound_manifest.py [sounds-folder]
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

from zapada.audio.instrument_sounds import INSTRUMENT_SOUNDS
from zapada.instruments.catalog import load_catalog
from zapada.runtime import locations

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
)

PACKS = (
    {"id": "woodwinds", "name": "Woodwinds and harmonicas", "families": ("woodwind", "harmonica"),
     "is_first_start": True},
    {"id": "brass", "name": "Brass", "families": ("brass",), "is_first_start": False},
    {"id": "strings", "name": "Orchestral strings", "families": ("bowed",), "is_first_start": False},
    {"id": "keys-and-mallets", "name": "Harpsichord, harp, mallets and timpani",
     "families": ("keyboard", "percussion"), "is_first_start": False},
)


def expand(sfz: Path, root: Path, files: set[Path], stack: tuple[Path, ...] = ()) -> str:
    """The text of an SFZ with its `#include`s in place; the files read are added to `files`."""
    if sfz in stack:
        raise SystemExit(f"#include loop at {sfz}")
    files.add(sfz)
    text = sfz.read_text(encoding="utf-8", errors="replace")

    def include(match: re.Match) -> str:
        return expand(root / match.group(1).replace("\\", "/"), root, files, (*stack, sfz))

    return re.sub(r'^[ \t]*#include\s+"([^"]+)"', include, text, flags=re.M)


def read_references(sfz: Path, root: Path) -> set[Path]:
    """Every file an SFZ needs: itself, what it includes and the samples of its regions (`#define`s applied)."""
    needed: set[Path] = set()
    text = expand(sfz, root, needed)
    defines = dict(re.findall(r"^\s*#define\s+(\$\w+)\s+(\S+)", text, re.M))
    for name in sorted(defines, key=len, reverse=True):
        text = text.replace(name, defines[name])
    default_path = ""
    for line in text.splitlines():
        if match := re.search(r"default_path=(.*?)(?=\s+\w+=|\s*$)", line):
            default_path = match.group(1).replace("\\", "/")
        for sample in re.finditer(r"sample=(.+?)(?=\s+\w+=|\s*$|\s*<)", line):
            needed.add(root / default_path / sample.group(1).strip().replace("\\", "/"))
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
    pack_of = {family: pack for pack in PACKS for family in pack["families"]}
    files_by_pack: dict[str, dict[str, Path]] = defaultdict(dict)
    for instrument_id, sound in INSTRUMENT_SOUNDS.items():
        pack = pack_of.get(families.get(instrument_id, ""))
        folder = next((folder for folder in library_of if sound.sampled and sound.sampled.startswith(folder)), None)
        if pack is None or folder is None:
            continue
        sfz = sounds / sound.sampled
        root = sfz.parent
        for path in read_references(sfz, root):
            if not path.is_file():
                raise SystemExit(f"{instrument_id}: missing {path}")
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
        packs.append({"id": pack["id"], "name": pack["name"], "is_first_start": pack["is_first_start"],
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
