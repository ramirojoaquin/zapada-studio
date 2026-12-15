"""Splitting a transcribed section into lines (zapada.transcription.section_split): files, tracks.json and going back to
1
line."""
from __future__ import annotations

import json

import numpy as np
import soundfile

from zapada.instruments.catalog import load_catalog
from zapada.transcription.section_split import (
    is_line_track,
    is_section_instrument,
    line_audio_file,
    section_lines_of,
    split_section,
)
from zapada.transcription.track_notes import (
    is_curated_unit,
    read_tracks_manifest,
    record_track,
    track_notes_file,
    write_track_notes,
)
from zapada.works.work import WorkPaths

SAMPLE_RATE = 22050
SECTION = "other/trumpet"


def tone(pitch: int, seconds: float) -> np.ndarray:
    times = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    f0 = 440.0 * 2 ** ((pitch - 69) / 12)
    return sum(np.sin(2 * np.pi * f0 * harmonic * times) / harmonic for harmonic in range(1, 5)) * 0.1


def make_section(tmp_path, notes: list[dict]) -> WorkPaths:
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    paths.stems_dir.mkdir(parents=True)
    audio = tone(72, 4.0) + tone(64, 4.0)
    soundfile.write(paths.stems_dir / "trumpet.flac", np.stack([audio, audio], axis=1), SAMPLE_RATE)
    write_track_notes(track_notes_file(paths, SECTION), "track-other-trumpet", notes, None)
    record_track(paths, SECTION, {"source": "track-other-trumpet", "instrument": "trumpet-bb", "engine": "basic-pitch",
                                  "origin": {"kind": "curated-unit", "files": ["Transcription/stems/trumpet.flac"]}})
    return paths


def two_voices() -> list[dict]:
    return [{"pitch": pitch, "start": step * 0.5, "end": step * 0.5 + 0.45, "velocity": 90}
            for step in range(8) for pitch in (72, 64)]


def test_sections_are_voices_and_winds_never_drums_or_lines():
    catalog = load_catalog()
    assert is_section_instrument(catalog.get("trumpet-bb"), SECTION)
    assert is_section_instrument(catalog.get("choir"), "backing_vocals")
    assert not is_section_instrument(catalog.get("trumpet-bb"), "other/woodwind", has_children=True)
    assert not is_section_instrument(catalog.get("trumpet-bb"), "other/trumpet~1")
    assert not is_curated_unit("other/trumpet~1") and is_line_track("other/trumpet~1")


def test_a_two_voice_section_writes_its_lines(tmp_path):
    paths = make_section(tmp_path, two_voices())
    assert split_section(paths, SECTION) == 2
    tracks = read_tracks_manifest(paths)["tracks"]
    assert tracks[SECTION]["lines"] == 2 and tracks[SECTION]["voices"]["2"] > 0.9
    first = tracks["other/trumpet~1"]
    assert first["origin"] == {"kind": "section-line", "section": SECTION, "line": 1,
                               "files": ["Transcription/stems/lines/other-trumpet/line-1.flac"]}
    assert first["is_clean"] and first["notes"] == 8
    high = json.loads(track_notes_file(paths, "other/trumpet~1").read_text())["notes"]
    assert {note["pitch"] for note in high} == {72}
    assert line_audio_file(paths, SECTION, 2).is_file()
    assert section_lines_of(read_tracks_manifest(paths), {SECTION}) == (
        {"other/trumpet~1": SECTION, "other/trumpet~2": SECTION}, frozenset())
    assert section_lines_of(read_tracks_manifest(paths), set()) == ({}, frozenset())


def test_a_section_that_becomes_one_voice_drops_its_lines(tmp_path):
    paths = make_section(tmp_path, two_voices())
    split_section(paths, SECTION)
    melody = [note for note in two_voices() if note["pitch"] == 72]
    write_track_notes(track_notes_file(paths, SECTION), "track-other-trumpet", melody, None)
    assert split_section(paths, SECTION) == 1
    tracks = read_tracks_manifest(paths)["tracks"]
    assert set(tracks) == {SECTION} and "lines" not in tracks[SECTION]
    assert not line_audio_file(paths, SECTION, 1).exists()
    assert not track_notes_file(paths, "other/trumpet~1").exists()
