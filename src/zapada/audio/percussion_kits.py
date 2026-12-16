"""Sampled percussion kits: each note of a percussion part played by a recorded stroke of its own instrument, taken
from one or several libraries (docs/app.md, "Sound of each instrument"). Without Qt.

A kit maps notes to pieces. A piece is a key of a flat SFZ (groups and regions only, as the VCSL ones are), whose
regions are copied at the piece's note with their velocity layers and round robins; or, in a kit built on a whole drum
kit SFZ (its base, Naked Drums), a key of that SFZ, which is kept as it is except for the keys General MIDI gives to
other instruments (its hi-hat on the tambourine and cowbell notes, its chokes on the bongos and congas), moved below
the keyboard. `kit_sfz_text` writes the SFZ sfizz loads, `link_kit_samples` leaves the sample folders where that SFZ
looks for them and `kit_files` lists what a kit needs, for the sound packs and to know whether it is installed.

A note the kit has no piece for is never silent nor a random drum: it goes to its alias (a General MIDI note the kit
plays with another one, such as the high tom on the tom below it), otherwise to its General MIDI stand-in
(`percussion_sounds.playback_note`: a cajon of the Zapada extension, a family or an unnamed lane), and if the kit has
no piece there either, to the closest note of the kit, which in a kit of one instrument is a stroke of that
instrument."""
from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from zapada.instruments.percussion_sounds import playback_note

# The folder of the staged SFZ's root (next to the SFZ's own folder) where the sample folders of the pieces are linked.
KIT_SAMPLES_DIR = "kit-samples"
# The keys a moved key of the base goes to: below the lowest note any part writes (Naked Drums uses 24 and 25 as
# keyswitches).
FIRST_FREE_KEY = 0
# The flat pieces (VCSL, whose regions bring their own gain) peak 5 to 8 dB above the Naked Drums snare at the same
# velocity (measured with sfizz at velocity 100): in a kit with both, they come down to sit with the kit.
FLAT_PIECES_GAIN_DB = -6
KEY_OPCODES = ("key", "lokey", "hikey", "pitch_keycenter")
HEADER = re.compile(r"<(\w+)>")
OPCODE = re.compile(r"(\w+)=(.*?)(?=\s+\w+=|\s*<|\s*$)")
INCLUDE = re.compile(r'\s*#include\s+"([^"]+)"')
DEFINE = re.compile(r"\s*#define\s+(\$\w+)\s+(\d+)\s*$")


class KitError(ValueError):
    """A kit that cannot be built from its libraries: an SFZ that is not flat, a piece's key without regions, a
    moved key the base does not define."""


@dataclass(frozen=True)
class KitPiece:
    """One stroke: the regions of `key` in the flat SFZ `sfz` (relative to the sounds folder), moved `semitones` (0
    keeps the recorded pitch). An empty `sfz` is the kit's base, which plays it at its own key."""

    sfz: str
    key: int
    semitones: int = 0

    @property
    def is_base(self) -> bool:
        return not self.sfz


@dataclass(frozen=True)
class PercussionKit:
    """The pieces by note, the aliases (note, note of the kit) and the defines of the base whose key a piece of
    another library takes (they are moved out of the way)."""

    pieces: tuple[tuple[int, KitPiece], ...]
    aliases: tuple[tuple[int, int], ...] = ()
    moved_defines: tuple[str, ...] = ()

    @property
    def notes(self) -> tuple[int, ...]:
        return tuple(note for note, _ in self.pieces)

    @property
    def has_base(self) -> bool:
        return any(piece.is_base for _, piece in self.pieces)

    def piece(self, note: int) -> KitPiece:
        return dict(self.pieces)[note]

    def flat_pieces(self) -> list[tuple[int, KitPiece]]:
        return [(note, piece) for note, piece in self.pieces if not piece.is_base]

    def sampled_note(self, pitch: int) -> int:
        """The kit note that plays `pitch`: itself, its alias, its General MIDI stand-in or the closest note."""
        notes = self.notes
        if pitch in notes:
            return pitch
        wanted = dict(self.aliases).get(pitch, playback_note(pitch))
        if wanted in notes:
            return wanted
        return min(notes, key=lambda note: (abs(note - wanted), note))


def percussion_kit(pieces: dict[int, KitPiece], aliases: dict[int, int] | None = None,
                   moved_defines: tuple[str, ...] = ()) -> PercussionKit:
    """A kit from its pieces by note; every alias must land on a note of the kit and a piece of the base sounds at its
    own key."""
    kit = PercussionKit(tuple(sorted(pieces.items())), tuple(sorted((aliases or {}).items())), moved_defines)
    stray = [note for note, target in kit.aliases if target not in pieces]
    if stray:
        raise KitError(f"aliases to notes the kit lacks: {stray}")
    moved = [note for note, piece in kit.pieces if piece.is_base and piece.key != note]
    if moved:
        raise KitError(f"pieces of the base away from their key: {moved}")
    return kit


def regions_of(path: Path) -> tuple[dict[str, str], ...]:
    """The regions of a flat SFZ, each with the opcodes it inherits from its global, master and group, read once per
    version of the file. Raises KitError for an SFZ that includes or defines (a kit copies regions, it does not follow
    a program)."""
    status = path.stat()
    return _read_flat_regions(path, (status.st_size, status.st_mtime_ns))


@cache
def _read_flat_regions(path: Path, _stamp: tuple[int, int]) -> tuple[dict[str, str], ...]:
    text = path.read_text(encoding="utf-8", errors="replace")
    levels: dict[str, dict[str, str]] = {"global": {}, "master": {}, "group": {}}
    regions: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in text.splitlines():
        line = line.split("//", 1)[0]
        if line.lstrip().startswith("#"):
            raise KitError(f"{path.name}: not a flat SFZ ({line.strip()})")
        for token in re.split(r"(<\w+>)", line):
            header = HEADER.fullmatch(token.strip())
            if header is not None:
                name = header.group(1)
                if name == "region":
                    current = {**levels["global"], **levels["master"], **levels["group"]}
                    regions.append(current)
                elif name in levels:
                    reset = list(levels)[list(levels).index(name):]
                    for level in reset:
                        levels[level] = {}
                    current = levels[name]
                else:
                    current = None
                continue
            for opcode, value in OPCODE.findall(token):
                if current is not None:
                    current[opcode] = value.strip()
    return tuple(regions)


def key_range(region: dict[str, str]) -> tuple[int, int, int]:
    """Low key, high key and pitch center of a region (`key` sets the three)."""
    if "key" in region:
        key = int(region["key"])
        return key, key, int(region.get("pitch_keycenter", key))
    low, high = int(region.get("lokey", 0)), int(region.get("hikey", 127))
    return low, high, int(region.get("pitch_keycenter", 60))


def piece_regions(piece: KitPiece, sounds: Path) -> list[dict[str, str]]:
    """The regions that play the piece's key. Raises KitError if there are none."""
    regions = [region for region in regions_of(sounds / piece.sfz)
               if key_range(region)[0] <= piece.key <= key_range(region)[1]]
    if not regions:
        raise KitError(f"{piece.sfz} has no region on key {piece.key}")
    return regions


def sample_path(piece: KitPiece, region: dict[str, str]) -> str:
    """The region's sample relative to the sounds folder, with forward slashes."""
    sample = region["sample"].replace("\\", "/")
    return Path(os.path.normpath(Path(piece.sfz).parent / sample)).as_posix()


def kit_files(kit: PercussionKit, sounds: Path) -> set[Path]:
    """The files of the flat pieces: their SFZ and the samples of their key (the base's are read from its SFZ)."""
    files: set[Path] = set()
    for _, piece in kit.flat_pieces():
        files.add(sounds / piece.sfz)
        files.update(sounds / sample_path(piece, region) for region in piece_regions(piece, sounds))
    return files


def flat_section(kit: PercussionKit, sounds: Path) -> str:
    """The flat pieces as SFZ text: a new control, global and master (so nothing of a base before them applies, and
    the pieces' level comes down to the kit's in one with a base), and a group per piece with its regions at the
    piece's note. The samples are read from `../kit-samples/`."""
    lines = ["<control>", f"default_path=../{KIT_SAMPLES_DIR}/", "<global>",
             *([f"global_volume={FLAT_PIECES_GAIN_DB}"] if kit.has_base else []), "<master>"]
    for note, piece in kit.flat_pieces():
        lines += ["<group>", f"// {Path(piece.sfz).name}, key {piece.key}"]
        for region in piece_regions(piece, sounds):
            _, _, center = key_range(region)
            lines += ["<region>", f"lokey={note}", f"hikey={note}", f"pitch_keycenter={note - (piece.key - center)}"]
            if piece.semitones:
                lines.append(f"transpose={int(region.get('transpose', 0)) + piece.semitones}")
            lines += [f"{opcode}={value}" for opcode, value in region.items()
                      if opcode not in (*KEY_OPCODES, "sample") and not (piece.semitones and opcode == "transpose")]
            lines.append(f"sample={sample_path(piece, region)}")
    return "\n".join(lines) + "\n"


def base_text(kit: PercussionKit, base: Path) -> str:
    """The base SFZ with the moved defines sent to free keys, right after the include that defines them. Raises
    KitError if one of them is not defined by an include of the base."""
    lines: list[str] = []
    found: set[str] = set()
    free_keys = {name: FIRST_FREE_KEY + index for index, name in enumerate(kit.moved_defines)}
    for line in base.read_text(encoding="utf-8").splitlines():
        lines.append(line)
        include = INCLUDE.match(line)
        if include is None:
            continue
        included = base.parent / include.group(1).replace("\\", "/")
        for defined in included.read_text(encoding="utf-8", errors="replace").splitlines():
            match = DEFINE.match(defined)
            if match is not None and match.group(1) in free_keys:
                found.add(match.group(1))
                lines.append(f"#define {match.group(1)} {free_keys[match.group(1)]}")
    missing = sorted(set(kit.moved_defines) - found)
    if missing:
        raise KitError(f"{base.name} does not define {missing}")
    return "\n".join(lines) + "\n"


def kit_sfz_text(kit: PercussionKit, sounds: Path, base: Path | None = None) -> str:
    """The SFZ of the kit: the base (if it has one) and then its flat pieces."""
    if kit.has_base and base is None:
        raise KitError("the kit plays pieces of a base SFZ it was not given")
    return (base_text(kit, base) if base is not None else "") + flat_section(kit, sounds)


def link_kit_samples(kit: PercussionKit, sounds: Path, folder: Path, link: Callable[[Path, Path], None]) -> None:
    """Links into `folder` (`kit-samples` of the staged SFZ) each sample folder of the flat pieces, at its path
    relative to the sounds folder; `link(target, link)` is the staging's link (a mirror where links are not
    allowed)."""
    sample_folders = {Path(sample_path(piece, region)).parent for _, piece in kit.flat_pieces()
                      for region in piece_regions(piece, sounds)}
    for relative in sorted(sample_folders):
        destination = folder / relative
        if destination.exists():
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        link(sounds / relative, destination)
