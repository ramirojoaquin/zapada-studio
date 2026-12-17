"""Part menu without an interface: which parts a work lists, with which instrument and whether they can be
transcribed."""
import json
from dataclasses import replace
from pathlib import Path

import pytest
from curated_work import write_curation, write_stem_curation

from zapada.audio.track_tree import TreeRow
from zapada.errors import CodedError
from zapada.separation.stem_naming import judge_stems
from zapada.separation.stems import STEMS_FROM_MIX, StemEntry, StemsManifest, write_manifest
from zapada.separation.track_classifier import CLASSES
from zapada.transcription.track_notes import record_track
from zapada.works.parts import (
    MIX_PART,
    Part,
    available_parts,
    find_solo_part,
    mix_stem_of,
    part_tree_rows,
    solo_part,
    sounding_parts,
)
from zapada.works.work import WorkPaths

BAND = {"vocals": -20.0, "lead_vocals": -22.0, "backing_vocals": -26.0, "drums": -20.0, "kick": -21.0,
        "snare": -36.0, "toms": -32.0, "hi_hat": -38.0, "ride": -51.0, "crash": -59.0, "bass": -16.0,
        "guitar": -29.0, "piano": -34.0, "other": -70.0}


def make_work(root: Path, tracks: dict[str, float]) -> WorkPaths:
    paths = WorkPaths(root)
    paths.stems_dir.mkdir(parents=True)
    entries = [StemEntry(name, f"{name}.flac", "test", rms) for name, rms in tracks.items()]
    write_manifest(paths.stems_manifest_file, StemsManifest(sample_rate=44100, stems=entries))
    return paths


def by_track(parts) -> dict:
    return {part.track: part for part in parts}


def test_a_work_without_stems_has_one_mix_part(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    paths.audio_file.write_bytes(b"")
    [part] = available_parts(tmp_path)
    assert (part.track, part.instrument, part.stage, part.notes_source) == (MIX_PART, "piano", "", "piano-stem")
    # A recording is transcribed track by track: its notes wait for the separation.
    assert not part.has_notes and not part.can_transcribe and part.reason == "work-not-separated"
    paths.notes_file("piano-stem").write_text("{}", encoding="utf-8")
    assert available_parts(tmp_path)[0].has_notes


def test_the_mix_part_without_audio_says_why_it_cannot_be_transcribed(tmp_path):
    WorkPaths(tmp_path).midi_dir.mkdir(parents=True)
    [part] = available_parts(tmp_path)
    assert (part.can_transcribe, part.reason) == (False, "audio-missing")


def test_a_band_lists_its_parts_with_suggested_instruments(tmp_path):
    make_work(tmp_path, BAND)
    parts = available_parts(tmp_path)
    assert [part.track for part in parts] == ["lead_vocals", "backing_vocals", "drums", "bass", "guitar", "piano",
                                              "other"]
    found = by_track(parts)
    assert {track: part.suggested_instrument for track, part in found.items()} == {
        "lead_vocals": "tenor", "backing_vocals": "choir", "drums": "drum-kit", "bass": "bass-4-string",
        "guitar": "guitar", "piano": "piano", "other": None}
    assert found["drums"].can_transcribe and found["drums"].notes_source == "track-drums"
    assert (found["piano"].stage, found["piano"].notes_source) == ("transcribe-piano-stem", "piano-stem")
    assert {part.stage for track, part in found.items() if track != "piano"} == {"transcribe-track"}
    # A work not curated yet: its SW tracks follow the level rule until curate-stems runs.
    assert (found["other"].can_transcribe, found["other"].reason) == (False, "track-silent")
    assert not any(part.has_notes for part in parts)


SW_LEVELS = {"vocals": -2.0, "drums": -2.0, "bass": 2.0, "guitar": -11.0, "piano": -16.0, "other": -52.0}


def test_the_sw_tracks_in_discarded_are_not_parts_and_a_recovered_one_is(tmp_path):
    paths = make_work(tmp_path, BAND)
    write_stem_curation(paths, SW_LEVELS, discarded=("piano", "other"))
    assert [part.track for part in available_parts(tmp_path)] == ["lead_vocals", "backing_vocals", "drums", "bass",
                                                                  "guitar"]
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    payload["user_decisions"].append({"key": "mix/piano", "action": "recover"})
    paths.curation_file.write_text(json.dumps(payload), encoding="utf-8")
    assert "piano" in by_track(available_parts(tmp_path))


def test_a_curation_of_an_older_format_lists_the_tracks_of_stems_json(tmp_path):
    paths = make_work(tmp_path, BAND)
    write_stem_curation(paths, SW_LEVELS, discarded=("piano", "other"))
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    paths.curation_file.write_text(json.dumps({**payload, "version": 1}), encoding="utf-8")
    assert [part.track for part in available_parts(tmp_path)] == ["lead_vocals", "backing_vocals", "drums", "bass",
                                                                  "guitar", "piano", "other"]
    assert [row.track for row in part_tree_rows(tmp_path, available_parts(tmp_path))][:2] == ["vocals", "lead_vocals"]


def test_a_broken_curation_still_raises(tmp_path):
    paths = make_work(tmp_path, BAND)
    paths.curation_file.parent.mkdir(parents=True, exist_ok=True)
    paths.curation_file.write_text("{", encoding="utf-8")
    with pytest.raises(CodedError):
        available_parts(tmp_path)


def test_a_silent_child_track_is_listed_but_not_transcribed(tmp_path):
    make_work(tmp_path, {**BAND, "backing_vocals": -70.0})
    found = by_track(available_parts(tmp_path))
    assert (found["backing_vocals"].can_transcribe, found["backing_vocals"].reason) == (False, "track-silent")


def test_percussion_is_one_part_with_every_sound_and_needs_no_drum_pieces(tmp_path):
    tracks = {name: level for name, level in BAND.items()
              if name not in ("kick", "snare", "toms", "hi_hat", "ride", "crash")}
    paths = make_work(tmp_path, tracks)
    write_stem_curation(paths, SW_LEVELS, drums_kind="percussion")
    drums = by_track(available_parts(tmp_path))["drums"]
    assert (drums.suggested_instrument, drums.can_transcribe, drums.reason) == ("percussion", True, "")
    write_stem_curation(paths, SW_LEVELS, drums_kind="drum-kit")
    drums = by_track(available_parts(tmp_path))["drums"]
    assert (drums.suggested_instrument, drums.reason) == ("drum-kit", "drums-not-separated")


def make_curated_work(root: Path, levels: dict[str, float], children: dict[str, float] | None = None) -> WorkPaths:
    """A work with the 6 SW tracks at `levels` relative to the mix (the ones not named, silent) and their curation,
    which sends to Discarded every track more than 15 dB below the mix; `children` adds child tracks (dBFS)."""
    levels = {name: levels.get(name, -60.0) for name in STEMS_FROM_MIX}
    paths = make_work(root, {**{name: -20.0 + level for name, level in levels.items()}, **(children or {})})
    write_stem_curation(paths, levels, discarded=tuple(name for name, level in levels.items() if level < -15.0))
    return paths


def test_a_single_track_with_sound_is_the_solo_part_and_a_solo_piano_reads_the_mix(tmp_path):
    paths = make_curated_work(tmp_path, {"piano": 0.0})
    [part] = available_parts(tmp_path)
    assert (part.track, part.is_solo, part.stage, part.notes_source) == ("piano", True, "transcribe-piano-stem",
                                                                          "piano-stem")
    assert not part.has_notes
    paths.midi_dir.mkdir(parents=True)
    paths.notes_file("piano-stem").write_text("{}", encoding="utf-8")
    assert available_parts(tmp_path)[0].has_notes and find_solo_part(tmp_path).track == "piano"


def test_a_solo_voice_keeps_its_track_and_engine_and_a_silent_backing_track_does_not_count(tmp_path):
    make_curated_work(tmp_path, {"vocals": 0.0}, children={"lead_vocals": -20.0, "backing_vocals": -70.0})
    found = by_track(available_parts(tmp_path))
    assert list(found) == ["lead_vocals", "backing_vocals"]
    lead = found["lead_vocals"]
    assert (lead.is_solo, lead.stage, lead.notes_source) == (True, "transcribe-track", "track-lead_vocals")
    assert not found["backing_vocals"].is_solo


def test_a_dominant_track_with_only_faint_leaks_is_still_a_solo(tmp_path):
    # A solo guitar whose low strings leave a phantom bass track (measured: guitar -0.3 dB, bass -16.8 dB).
    make_curated_work(tmp_path, {"guitar": -0.3, "bass": -14.0})
    found = by_track(available_parts(tmp_path))
    assert list(found) == ["bass", "guitar"]
    assert found["guitar"].is_solo and not found["bass"].is_solo
    assert find_solo_part(tmp_path).track == "guitar"


@pytest.mark.parametrize("levels", [
    {"guitar": -0.3, "lead_vocals": -8.0},
    {"guitar": -3.0, "bass": -14.0},
    {"vocals": -2.0, "drums": -2.0, "bass": 2.0, "guitar": -11.0},
], ids=["second-part-too-loud", "dominant-too-quiet", "band"])
def test_several_parts_without_a_clear_solo_have_none(tmp_path, levels):
    sw_levels = {("vocals" if name == "lead_vocals" else name): level for name, level in levels.items()}
    make_curated_work(tmp_path, sw_levels)
    assert not any(part.is_solo for part in available_parts(tmp_path))
    assert find_solo_part(tmp_path) is None


def test_two_voices_of_the_same_track_are_not_a_solo(tmp_path):
    make_curated_work(tmp_path, {"vocals": 0.0}, children={"lead_vocals": -20.0, "backing_vocals": -24.0})
    assert find_solo_part(tmp_path) is None


def test_the_solo_rule_reads_the_sounding_parts_as_transcribe_tracks_does():
    piano = Part(track="piano", suggested_instrument="piano", instrument="piano", notes_source="piano-stem",
                 has_notes=False, reason="", stage="transcribe-piano-stem")
    silent = replace(piano, track="bass", reason="track-silent")
    assert sounding_parts([piano, silent]) == [piano]
    assert solo_part([piano, silent], None) is piano
    assert solo_part([], None) is None
    assert mix_stem_of("other/violin") == "other" and mix_stem_of("kick") == "drums" and mix_stem_of("bass") == "bass"


def test_a_transcribed_track_shows_its_notes_and_the_instrument_it_used(tmp_path):
    paths = make_work(tmp_path, BAND)
    paths.midi_dir.mkdir(parents=True)
    paths.notes_file("track-lead_vocals").write_text(json.dumps({"version": 1}), encoding="utf-8")
    record_track(paths, "lead_vocals", {"instrument": "soprano"})
    voice = by_track(available_parts(tmp_path))["lead_vocals"]
    assert voice.has_notes and voice.instrument == "soprano" and voice.suggested_instrument == "tenor"


def test_without_split_stems_vocals_is_one_part_and_drums_cannot_be_transcribed(tmp_path):
    make_work(tmp_path, {"vocals": -20.0, "drums": -20.0, "bass": -18.0})
    found = by_track(available_parts(tmp_path))
    assert list(found) == ["vocals", "drums", "bass"]
    assert (found["drums"].can_transcribe, found["drums"].reason) == (False, "drums-not-separated")
    assert found["vocals"].can_transcribe and found["vocals"].suggested_instrument == "tenor"


def test_an_unknown_track_has_no_instrument_and_can_still_be_transcribed(tmp_path):
    make_work(tmp_path, {"bass": -18.0, "synth_pad": -25.0})
    part = by_track(available_parts(tmp_path))["synth_pad"]
    assert (part.suggested_instrument, part.instrument, part.can_transcribe) == (None, None, True)


def test_curated_units_of_other_replace_it_as_parts_with_their_name_and_sheet(tmp_path):
    paths = make_work(tmp_path, {"bass": -16.0, "other": -20.0, "guitar": -29.0})
    write_curation(paths, seconds=0.2, with_question=False)
    parts = available_parts(tmp_path)
    assert [part.track for part in parts] == ["bass", "guitar", "other/clarinet", "other/saxophone", "other/organ"]
    units = by_track(parts)
    saxophone = units["other/saxophone"]
    assert (saxophone.name, saxophone.family, saxophone.instrument) == ("Saxophone", "woodwind", "alto-sax")
    assert saxophone.notes_source == "track-other-saxophone" and saxophone.stage == "transcribe-track"
    assert saxophone.can_transcribe and not saxophone.has_notes
    assert units["other/clarinet"].instrument == "clarinet-bb" and units["other/organ"].instrument == "organ"
    # The split family is a group: listed only with the groups, never transcribed, with no instrument.
    with_groups = by_track(available_parts(tmp_path, with_groups=True))
    winds = with_groups["other/woodwind"]
    assert list(with_groups) == ["bass", "guitar", "other/woodwind", "other/clarinet", "other/saxophone", "other/organ"]
    assert (winds.is_group, winds.can_transcribe, winds.instrument, winds.name) == (True, False, None, "Woodwinds")


def test_a_joined_family_is_one_part_with_no_instrument_when_its_head_names_no_sheet(tmp_path):
    paths = make_work(tmp_path, {"other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False, is_winds_split=False)
    units = by_track(available_parts(tmp_path))
    assert list(units) == ["other/woodwind", "other/organ"]
    assert (units["other/woodwind"].instrument, units["other/woodwind"].can_transcribe) == (None, True)


def test_a_transcribed_unit_has_notes_and_one_without_its_file_cannot_be_transcribed(tmp_path):
    paths = make_work(tmp_path, {"other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    paths.midi_dir.mkdir(parents=True, exist_ok=True)
    paths.notes_file("track-other-organ").write_text("{}", encoding="utf-8")
    record_track(paths, "other/organ", {"instrument": "electric-organ"})
    (paths.stems_dir / "heads" / "other" / "clarinet.flac").unlink()
    units = by_track(available_parts(tmp_path))
    assert units["other/organ"].has_notes and units["other/organ"].instrument == "electric-organ"
    assert not units["other/clarinet"].can_transcribe and units["other/clarinet"].reason == "track-missing"


def curated_unit_instrument(tmp_path, entry: dict | None) -> tuple[str, str]:
    paths = make_work(tmp_path, {"other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    if entry is not None:
        record_track(paths, "other/saxophone", entry)
    part = by_track(available_parts(tmp_path))["other/saxophone"]
    return part.instrument, part.instrument_choice


def test_an_instrument_the_user_chose_stays_even_when_the_suggestion_differs(tmp_path):
    assert curated_unit_instrument(tmp_path, {"instrument": "tenor-sax", "instrument_choice": "user"}) == (
        "tenor-sax", "user")


def test_an_automatic_instrument_follows_the_current_suggestion(tmp_path):
    assert curated_unit_instrument(tmp_path, {"instrument": "roll", "instrument_choice": "suggested"}) == (
        "alto-sax", "suggested")


def test_an_instrument_the_person_chose_is_kept(tmp_path):
    assert curated_unit_instrument(tmp_path, {"instrument": "tenor-sax"}) == ("tenor-sax", "user")


def test_an_untranscribed_part_uses_the_suggestion(tmp_path):
    assert curated_unit_instrument(tmp_path, None) == ("alto-sax", "suggested")


def test_a_track_part_resolves_the_instrument_the_same_way(tmp_path):
    paths = make_work(tmp_path, {"lead_vocals": -22.0, "vocals": -20.0, "drums": -20.0, "bass": -16.0})
    record_track(paths, "bass", {"instrument": "bass-5-string", "instrument_choice": "user"})
    record_track(paths, "lead_vocals", {"instrument": "soprano", "instrument_choice": "suggested"})
    found = by_track(available_parts(tmp_path))
    assert (found["bass"].instrument, found["bass"].instrument_choice) == ("bass-5-string", "user")
    assert (found["lead_vocals"].instrument, found["lead_vocals"].instrument_choice) == ("tenor", "suggested")


def test_the_part_tree_puts_the_units_at_the_top_and_the_split_groups_as_titles(tmp_path):
    paths = make_work(tmp_path, {**BAND, "other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    parts = available_parts(tmp_path)
    rows = part_tree_rows(tmp_path, parts)
    assert [(row.track, row.depth, row.is_title) for row in rows] == [
        ("vocals", 0, True), ("lead_vocals", 1, False), ("backing_vocals", 1, False), ("drums", 0, False),
        ("bass", 0, False), ("guitar", 0, False), ("piano", 0, False), ("other/woodwind", 0, True),
        ("other/clarinet", 1, False), ("other/saxophone", 1, False), ("other/organ", 0, False)]
    assert {row.track for row in rows if not row.is_title} == {part.track for part in parts}


def test_the_part_tree_of_a_work_without_stems_is_its_mix_part(tmp_path):
    WorkPaths(tmp_path).transcription_dir.mkdir(parents=True)
    assert part_tree_rows(tmp_path, available_parts(tmp_path)) == (TreeRow(MIX_PART, 0),)


def test_a_bass_track_the_classifier_hears_as_a_double_bass_is_transcribed_as_one_unless_chosen(tmp_path):
    paths = make_work(tmp_path, BAND)
    write_stem_curation(paths, SW_LEVELS)
    assert by_track(available_parts(tmp_path))["bass"].instrument == "bass-4-string"
    scores = {label: 0.0 for label in CLASSES} | {"bowed_strings": 0.66, "double-bass": 0.64}
    naming = judge_stems({"model": "m", "tracks": {"mix/bass": {
        "scores": scores, "presence": 0.97, "windows": 24, "name": {"head": "double-bass", "confidence": 0.644}}}})
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    payload["mix"]["naming"] = naming
    paths.curation_file.write_text(json.dumps(payload), encoding="utf-8")
    bass = by_track(available_parts(tmp_path))["bass"]
    assert (bass.instrument, bass.suggested_instrument) == ("double-bass", "double-bass")
