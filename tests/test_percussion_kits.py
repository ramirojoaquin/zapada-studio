"""Percussion kits: every note a percussion lane writes, and every note of a catalog percussion instrument, plays a
stroke of its own instrument (checked by the SFZ file the stroke comes from), never a pitched sound; a note a kit has
no piece for goes to the closest piece of the same instrument; and the kit's SFZ is written from flat SFZs and a base.
Synthetic libraries, nothing downloaded."""
from __future__ import annotations

from pathlib import Path

import pytest

from zapada.audio import instrument_sounds
from zapada.audio.instrument_sounds import FAMILY_SOUNDS, INSTRUMENT_SOUNDS, PERCUSSION, sampled_note
from zapada.audio.percussion_kits import (
    KIT_SAMPLES_DIR,
    KitError,
    KitPiece,
    kit_files,
    kit_sfz_text,
    percussion_kit,
    regions_of,
)
from zapada.instruments.catalog import load_catalog
from zapada.instruments.percussion_sounds import (
    UNKNOWN_LANE_COUNT,
    lane_notes,
    load_families,
    load_lanes,
    load_sounds,
    unknown_lane,
)
from zapada.runtime import locations

SOUNDS_DIR_ENV = locations.LOCATIONS_BY_KEY[locations.SOUNDS].variable
NAKED_DRUMS = "Naked Drums"
# The SFZ (file name) whose strokes each lane must sound with in the kit of the drums and the percussion. The
# mallets and the steelpan have no unpitched stroke of their own: they keep their General MIDI stand-in, a wood block
# and an agogo (docs/formats.md, "Percussion notes").
LANE_SOURCES = {
    "crash": NAKED_DRUMS, "ride": NAKED_DRUMS, "hihat": NAKED_DRUMS, "side-stick": NAKED_DRUMS, "snare": NAKED_DRUMS,
    "toms": NAKED_DRUMS, "kick": NAKED_DRUMS, "kick-low-tom": NAKED_DRUMS,
    "triangle": "Triangles.sfz", "bells": "Sleigh Bells.sfz", "tambourine": "Tambourine 1.sfz",
    "shaker": "Shaker, Small.sfz", "cabasa": "Cabasa.sfz", "shakers": "Shaker, Small.sfz", "guiro": "Guiro.sfz",
    "claves": "Claves.sfz", "wood-block": "Woodblock.sfz", "claves-wood-block": "Claves.sfz",
    "cowbell": "Cowbells.sfz", "agogo": "Agogo Bells.sfz", "cowbell-agogo": "Cowbells.sfz",
    "mallets": "Woodblock.sfz", "steelpan": "Agogo Bells.sfz", "clap": "Claps.sfz",
    "timbales": ("Snare Drum, Modern 1.sfz", "Snare Drum, Modern 2.sfz"), "bongos": "Bongos.sfz",
    "congas": "Conga.sfz", "hand-drum": "Frame Drum.sfz", "cajon": "Cajon.sfz", "hand-drums": "Conga.sfz",
    "timpani": "Timpani 1 - Hit.sfz", "gong": "Gong 1.sfz",
}
# The lanes each catalog percussion instrument without pitch is heard with, and the SFZ of its strokes.
INSTRUMENT_LANES = {
    "congas": {"congas": "Conga.sfz", "hand-drums": "Conga.sfz"},
    "bongos": {"bongos": "Bongos.sfz"},
    "timbales": {"timbales": ("Snare Drum, Modern 1.sfz", "Snare Drum, Modern 2.sfz")},
    "cajon": {"cajon": "Cajon.sfz"},
    "bombo-leguero": {"kick": "Bass Drum 1.sfz", "kick-low-tom": "Bass Drum 1.sfz"},
    "guiro-maracas-claves-cowbell": {"guiro": "Guiro.sfz", "shaker": "Shaker, Small.sfz",
                                     "shakers": "Shaker, Small.sfz", "claves": "Claves.sfz",
                                     "claves-wood-block": "Claves.sfz", "cowbell": "Cowbells.sfz",
                                     "cowbell-agogo": "Cowbells.sfz"},
    "drum-kit": LANE_SOURCES,
    "percussion": LANE_SOURCES,
}


def every_note_of_lane(lane_id: str) -> set[int]:
    """The notes a lane writes: one per drum of the lane (a whole track of it), each of its sounds' notes (an
    articulation) and its family's note."""
    notes = set(lane_notes(lane_id)) | {sound.gm_note for sound in load_sounds() if sound.lane == lane_id}
    return notes | {family.gm_note for family in load_families() if family.id == lane_id}


def stroke_source(sound: instrument_sounds.InstrumentSound, note: int) -> str:
    """The SFZ file name of the stroke that plays a note, or Naked Drums for a piece of the kit's base."""
    piece = sound.kit.piece(sampled_note(sound, note))
    return NAKED_DRUMS if piece.is_base else Path(piece.sfz).name


def pitched_sfz_files() -> set[str]:
    return {sound.sampled for sound in (*INSTRUMENT_SOUNDS.values(), *FAMILY_SOUNDS.values())
            if sound.sampled and not sound.is_percussion}


def test_every_lane_has_the_instrument_it_must_sound_with():
    assert {lane.id for lane in load_lanes()} == set(LANE_SOURCES)


@pytest.mark.parametrize("instrument_id", list(INSTRUMENT_LANES))
def test_each_note_of_each_lane_plays_a_stroke_of_its_own_instrument(instrument_id):
    sound = INSTRUMENT_SOUNDS[instrument_id]
    assert sound.is_percussion and sound.kit is not None
    wrong = []
    for lane_id, expected in INSTRUMENT_LANES[instrument_id].items():
        allowed = (expected,) if isinstance(expected, str) else expected
        wrong += [(lane_id, note, stroke_source(sound, note)) for note in sorted(every_note_of_lane(lane_id))
                  if stroke_source(sound, note) not in allowed]
    assert not wrong, wrong


def test_every_unpitched_catalog_percussion_is_a_kit_and_the_drums_family_too():
    unpitched = [instrument.id for instrument in load_catalog().by_family("percussion")
                 if instrument.range_low is None]
    assert set(unpitched) == set(INSTRUMENT_LANES)
    assert FAMILY_SOUNDS["percussion"] is PERCUSSION
    assert INSTRUMENT_SOUNDS["drum-kit"] is PERCUSSION and INSTRUMENT_SOUNDS["percussion"] is PERCUSSION


@pytest.mark.parametrize("instrument_id", list(INSTRUMENT_LANES))
def test_no_note_of_a_kit_plays_a_pitched_instrument_or_falls_silent(instrument_id):
    sound = INSTRUMENT_SOUNDS[instrument_id]
    pitched = pitched_sfz_files()
    for note in range(128):
        piece = sound.kit.piece(sampled_note(sound, note))
        assert piece.is_base or piece.sfz not in pitched, (note, piece)


def test_the_unnamed_lanes_sound_as_distinct_short_strokes_of_the_kit():
    sources = {stroke_source(PERCUSSION, note) for number in range(1, UNKNOWN_LANE_COUNT + 1)
               for note in lane_notes(unknown_lane(number).id)}
    assert len(sources) > 5 and not sources & {"Gong 1.sfz", "Timpani 1 - Hit.sfz", "Triangles.sfz"}


def test_the_articulations_of_a_lane_are_different_strokes():
    kit = PERCUSSION.kit
    assert kit.piece(62) != kit.piece(63) != kit.piece(64)
    assert kit.piece(62).key == 60 and kit.piece(63).key == 61  # VCSL's muted (HitFM) and open (HitN) conga
    assert kit.piece(73) != kit.piece(74) and kit.piece(80) != kit.piece(81)
    assert kit.piece(76).semitones == 0 and kit.piece(77).semitones < 0


def test_a_note_without_a_piece_goes_to_the_closest_piece_of_the_same_instrument():
    congas = INSTRUMENT_SOUNDS["congas"]
    assert [sampled_note(congas, note) for note in (65, 36, 127, 111, 89)] == [64, 62, 64, 63, 64]
    assert {stroke_source(congas, note) for note in range(128)} == {"Conga.sfz"}
    guiro = INSTRUMENT_SOUNDS["guiro-maracas-claves-cowbell"]
    assert stroke_source(guiro, 76) == "Claves.sfz" and stroke_source(guiro, 108) == "Shaker, Small.sfz"
    assert sampled_note(INSTRUMENT_SOUNDS["cajon"], 36) == 88
    assert sampled_note(PERCUSSION, 50) == 48 and sampled_note(PERCUSSION, 71) in PERCUSSION.kit.notes


def test_an_alias_must_land_on_a_piece_and_a_piece_of_the_base_on_its_own_key():
    with pytest.raises(KitError):
        percussion_kit({36: KitPiece("", 36)}, {35: 37})
    with pytest.raises(KitError):
        percussion_kit({35: KitPiece("", 36)})


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def flat_library(sounds: Path) -> None:
    write(sounds / "lib/Drums/Conga.sfz",
          "// generated\n<group>\nampeg_release=15\n<region>\nseq_length=2\nseq_position=1\nlovel=0\nhivel=63\n"
          "sample=Conga/open_v1_rr1.wav\npitch_keycenter=61\nlokey=61\nhikey=61\nvolume=20\n"
          "<region> lovel=64 hivel=127 sample=Conga/open_v2.wav key=61\n"
          "<region> sample=Conga/muted.wav key=60\n")
    for name in ("open_v1_rr1.wav", "open_v2.wav", "muted.wav"):
        write(sounds / "lib/Drums/Conga" / name, "RIFF")


def test_a_flat_piece_is_copied_at_its_note_with_its_layers_and_round_robins(tmp_path):
    flat_library(tmp_path)
    kit = percussion_kit({63: KitPiece("lib/Drums/Conga.sfz", 61), 64: KitPiece("lib/Drums/Conga.sfz", 61, -3)})
    text = kit_sfz_text(kit, tmp_path)
    assert f"default_path=../{KIT_SAMPLES_DIR}/" in text and "global_volume" not in text
    groups = text.split("<group>")[1:]
    first = groups[0].split("<region>")[1:]
    assert len(first) == 2 and "muted" not in groups[0]
    assert "lokey=63\nhikey=63\npitch_keycenter=63\n" in first[0]
    assert "seq_position=1" in first[0] and "lovel=64" in first[1] and "ampeg_release=15" in first[1]
    assert "sample=lib/Drums/Conga/open_v1_rr1.wav" in first[0]
    assert "transpose=-3" in groups[1] and "pitch_keycenter=64" in groups[1]
    assert kit_files(kit, tmp_path) == {tmp_path / "lib/Drums/Conga.sfz", tmp_path / "lib/Drums/Conga/open_v1_rr1.wav",
                                        tmp_path / "lib/Drums/Conga/open_v2.wav"}


def test_a_piece_without_regions_or_an_sfz_that_is_not_flat_is_refused(tmp_path):
    flat_library(tmp_path)
    with pytest.raises(KitError):
        kit_sfz_text(percussion_kit({70: KitPiece("lib/Drums/Conga.sfz", 70)}), tmp_path)
    write(tmp_path / "lib/Drums/Program.sfz", '#include "other.sfz"\n')
    with pytest.raises(KitError):
        regions_of(tmp_path / "lib/Drums/Program.sfz")


def base_library(sounds: Path) -> Path:
    write(sounds / "kit/User/keymap.txt", "#define $KEY_KICK 36\n#define $KEY_HH_CLS 54\n#define $PAN_HH 39\n")
    return write(sounds / "kit/User/kit.sfz", '#include "keymap.txt"\n#include "../Data/rest.txt"\n')


def test_a_kit_on_a_base_moves_the_keys_other_pieces_take_and_lowers_those_pieces(tmp_path):
    flat_library(tmp_path)
    base = base_library(tmp_path)
    write(tmp_path / "kit/Data/rest.txt", "<region> key=$KEY_KICK sample=k.wav\n")
    kit = percussion_kit({36: KitPiece("", 36), 54: KitPiece("lib/Drums/Conga.sfz", 61)},
                         moved_defines=("$KEY_HH_CLS",))
    text = kit_sfz_text(kit, tmp_path, base)
    assert text.startswith('#include "keymap.txt"\n#define $KEY_HH_CLS 0\n#include "../Data/rest.txt"\n')
    assert "$PAN_HH" not in text and "global_volume=-6" in text
    with pytest.raises(KitError):
        kit_sfz_text(percussion_kit({36: KitPiece("", 36)}, moved_defines=("$KEY_NONE",)), tmp_path, base)


def test_a_kit_is_installed_only_with_every_piece_and_stages_with_its_samples_linked(tmp_path):
    flat_library(tmp_path / "sounds")
    environ = {SOUNDS_DIR_ENV: str(tmp_path / "sounds")}
    kit = percussion_kit({63: KitPiece("lib/Drums/Conga.sfz", 61), 75: KitPiece("lib/Wood/Claves.sfz", 60)})
    sound = instrument_sounds.InstrumentSound(0, is_percussion=True, sampled="lib/Drums/Conga.sfz", kit=kit)
    assert not instrument_sounds.is_installed(sound, environ)
    assert instrument_sounds.resolve_sound_for(sound, environ=environ).sfz is None
    write(tmp_path / "sounds/lib/Wood/Claves.sfz", "<region> key=60 sample=Claves/hit.wav\n")
    write(tmp_path / "sounds/lib/Wood/Claves/hit.wav", "RIFF")
    resolved = instrument_sounds.resolve_sound_for(sound, environ=environ)
    assert resolved.is_sampled
    staged = instrument_sounds.stage_sfz(resolved, tmp_path / "scratch", environ)
    assert staged.name == "Conga.sfz" and "hint_ram_based=1" in staged.read_text(encoding="utf-8")
    samples = staged.parent.parent / KIT_SAMPLES_DIR
    assert (samples / "lib/Drums/Conga").is_symlink() and (samples / "lib/Wood/Claves/hit.wav").is_file()
    assert not (staged.parent / "Conga").exists()
