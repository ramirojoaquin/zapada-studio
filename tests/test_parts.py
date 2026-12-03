"""Menú Parte (VIS-05) sin interfaz: qué partes lista una obra, con qué instrumento y si se pueden transcribir."""
import json
from pathlib import Path

from zapada.parts import MIX_PART, available_parts
from zapada.stems import StemEntry, StemsManifest, write_manifest
from zapada.track_notes import record_track
from zapada.work import WorkPaths

BAND = {"vocals": -20.0, "lead_vocals": -22.0, "backing_vocals": -26.0, "drums": -20.0, "kick": -21.0,
        "snare": -36.0, "toms": -32.0, "hi_hat": -38.0, "ride": -51.0, "crash": -59.0, "bass": -16.0,
        "guitar": -29.0, "piano": -34.0, "other": -70.0}


def make_work(root: Path, tracks: dict[str, float]) -> WorkPaths:
    paths = WorkPaths(root)
    paths.stems_dir.mkdir(parents=True)
    entries = [StemEntry(name, f"{name}.flac", "prueba", rms) for name, rms in tracks.items()]
    write_manifest(paths.stems_manifest_file, StemsManifest(sample_rate=44100, stems=entries))
    return paths


def by_track(parts) -> dict:
    return {part.track: part for part in parts}


def test_a_work_without_stems_has_one_mix_part(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    paths.audio_file.write_bytes(b"")
    [part] = available_parts(tmp_path)
    assert (part.track, part.instrument, part.stage, part.notes_source) == (MIX_PART, "piano", "transcribe-audio",
                                                                             "audio")
    assert not part.has_notes and part.can_transcribe
    paths.notes_file("audio").write_text("{}", encoding="utf-8")
    assert available_parts(tmp_path)[0].has_notes


def test_a_band_lists_its_parts_with_suggested_instruments(tmp_path):
    make_work(tmp_path, BAND)
    parts = available_parts(tmp_path)
    assert [part.track for part in parts] == ["lead_vocals", "backing_vocals", "drums", "bass", "guitar", "piano",
                                              "other"]
    found = by_track(parts)
    assert {track: part.suggested_instrument for track, part in found.items()} == {
        "lead_vocals": "tenor", "backing_vocals": "choir", "drums": "drum-kit", "bass": "bass-4-string",
        "guitar": "guitar", "piano": "piano", "other": "roll"}
    assert found["drums"].can_transcribe and found["drums"].notes_source == "track-drums"
    assert (found["piano"].stage, found["piano"].notes_source) == ("transcribe-piano-stem", "piano-stem")
    assert {part.stage for track, part in found.items() if track != "piano"} == {"transcribe-track"}
    assert (found["other"].can_transcribe, found["other"].reason) == (False, "track-silent")
    assert not any(part.has_notes for part in parts)


def test_a_transcribed_track_shows_its_notes_and_the_instrument_it_used(tmp_path):
    paths = make_work(tmp_path, BAND)
    paths.midi_dir.mkdir(parents=True)
    paths.notes_file("track-lead_vocals").write_text(json.dumps({"version": 1}), encoding="utf-8")
    record_track(paths, "lead_vocals", {"instrument": "soprano"})
    voice = by_track(available_parts(tmp_path))["lead_vocals"]
    assert voice.has_notes and voice.instrument == "soprano" and voice.suggested_instrument == "tenor"


def test_without_refined_stems_vocals_is_one_part_and_drums_cannot_be_transcribed(tmp_path):
    make_work(tmp_path, {"vocals": -20.0, "drums": -20.0, "bass": -18.0})
    found = by_track(available_parts(tmp_path))
    assert list(found) == ["vocals", "drums", "bass"]
    assert (found["drums"].can_transcribe, found["drums"].reason) == (False, "drums-not-separated")
    assert found["vocals"].can_transcribe and found["vocals"].suggested_instrument == "tenor"


def test_unknown_track_names_suggest_the_piano_roll(tmp_path):
    make_work(tmp_path, {"bass": -18.0, "synth_pad": -25.0})
    assert by_track(available_parts(tmp_path))["synth_pad"].suggested_instrument == "roll"
