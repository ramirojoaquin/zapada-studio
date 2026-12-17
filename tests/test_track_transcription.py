"""transcribe-track stage: range per profile, a single voice, pitch curve, manifest, errors and the simulated
pitch engine (the real one only if engines/pitch is installed)."""
import io
import json
import os
from datetime import datetime
from pathlib import Path

import mido
import numpy as np
import pytest
import soundfile
from curated_work import write_curation, write_stem_curation
from fake_interpreter import write_fake_interpreter
from fixtures.fake_percussion_classifier import SpectrumClassifier
from midi_reading import read_midi_file
from work_factory import create_work

from zapada.errors import CodedError
from zapada.instruments.catalog import load_catalog
from zapada.progress import PREFIX, ProgressReporter
from zapada.runtime import engines
from zapada.separation.stems import STEMS_FROM_MIX, StemEntry, StemsManifest, write_manifest
from zapada.transcription import track_transcription
from zapada.transcription.note_choices import reduce_to_one_voice
from zapada.transcription.pitch_curve import build_pitch_curve, frame_pitches, limit_curve
from zapada.transcription.section_polyphony import SECTION_POLYPHONY
from zapada.transcription.track_notes import (
    backup_track_outputs,
    build_arguments,
    read_tracks_manifest,
    record_track,
    track_argument,
    transcription_mode,
)
from zapada.transcription.track_transcription import (
    EngineRequest,
    engine_command,
    filter_range,
    transcribe_track,
    velocity_from_amplitude,
)
from zapada.works.work import WorkPaths

RATE = 44100


@pytest.fixture(autouse=True)
def percussion_classifier_stand_in(monkeypatch):
    """The percussion sound classifier is a downloaded model: these tests hear the percussion with a stand-in that
    groups the sounds by their spectrum and names none."""
    monkeypatch.setattr(track_transcription, "load_classifier", SpectrumClassifier)
DRUM_PIECES = ("kick", "snare", "toms", "hi_hat", "ride", "crash")


def note(pitch: int, start: float, end: float, velocity: int = 80) -> dict:
    return {"pitch": pitch, "start": start, "end": end, "velocity": velocity, "hand": None}


AUDIBLE_DBFS = -50.0
DRUM_TRACKS = ("drums", *DRUM_PIECES)


def stem_audio(name: str, rms_dbfs: float, seconds: float) -> np.ndarray:
    """An even tone at the manifest level if the track sounds (so it passes the presence threshold); silence if it does
    not
    sound and in the drums (their hits come from the energy)."""
    frames = int(seconds * RATE)
    if rms_dbfs <= AUDIBLE_DBFS or name in DRUM_TRACKS:
        return np.zeros((frames, 2), np.float32)
    tone = np.sqrt(2) * 10 ** (rms_dbfs / 20) * np.sin(2 * np.pi * 220 * np.arange(frames) / RATE)
    return np.stack([tone, tone], axis=1).astype(np.float32)


def write_played(path: Path, events: list[dict], seconds: float = 4.0, dbfs: float = -20.0) -> None:
    """A track that plays the notes of `events` (a sine per note, in its span), so that the spectral tests
    of the presence threshold pass."""
    t = np.arange(int(seconds * RATE)) / RATE
    mono = np.zeros(len(t))
    for event in events:
        inside = (t >= event["start"]) & (t < event["end"])
        mono[inside] += np.sqrt(2) * 10 ** (dbfs / 20) * np.sin(2 * np.pi * 440 * 2 ** ((event["pitch"] - 69) / 12)
                                                                 * t[inside])
    soundfile.write(str(path), np.stack([mono, mono], axis=1).astype(np.float32), RATE)


def make_work(root: Path, tracks: dict[str, float], seconds: float = 4.0) -> WorkPaths:
    """Work with work.json and tracks with the RMS level of manifest that each one asks for (stem_audio)."""
    paths = create_work(root, title="Test")
    paths.stems_dir.mkdir(parents=True)
    entries = []
    for name, rms_dbfs in tracks.items():
        soundfile.write(str(paths.stems_dir / f"{name}.flac"), stem_audio(name, rms_dbfs, seconds), RATE)
        entries.append(StemEntry(name, f"{name}.flac", "test", rms_dbfs))
    write_manifest(paths.stems_manifest_file, StemsManifest(sample_rate=RATE, stems=entries))
    return paths


def events_of(stream: io.StringIO) -> list[dict]:
    return [json.loads(line.removeprefix(PREFIX)) for line in stream.getvalue().splitlines() if line.startswith(PREFIX)]


ENGINE_VERSIONS = {"basic-pitch": "0.4.0", "swift-f0": "0.3.0", "transkun": "2.0.1", "yourmt3": "moe-multi-nops"}


class FakeEngine:
    """Stands in for a notes engine: it reports its steps and returns fixed events (those of `events_by_engine` for
    the engines it names). With `polyphony`, when asked to measure whether the track is a section, it reports it and,
    if it is, answers like Basic Pitch."""

    def __init__(self, events: list[dict], curve: dict | None = None, polyphony: float | None = None,
                 events_by_engine: dict[str, list[dict]] | None = None,
                 curves_by_engine: dict[str, dict] | None = None) -> None:
        self.events = events
        self.curve = curve
        self.curves_by_engine = curves_by_engine or {}
        self.polyphony = polyphony
        self.events_by_engine = events_by_engine or {}
        self.calls: list[tuple[Path, bool]] = []
        self.requests: list[EngineRequest] = []

    def __call__(self, request: EngineRequest, reporter: ProgressReporter) -> dict:
        self.calls.append((request.audio, request.has_curve))
        self.requests.append(request)
        for step in ("load-model", "read-audio", "transcribe", "find-notes"):
            reporter.start(step)
            reporter.done(step)
        engine = request.engine
        payload = {}
        if request.checks_section and self.polyphony is not None:
            engine = "basic-pitch" if self.polyphony >= SECTION_POLYPHONY else engine
            payload["polyphony"] = self.polyphony
        payload |= {"engine": engine, "engine_version": ENGINE_VERSIONS[engine],
                    "events": self.events_by_engine.get(engine, self.events)}
        if request.has_curve:
            payload["pitch_curve"] = self.curves_by_engine.get(engine, self.curve)
        return payload


def raw(pitch: int, start: float, end: float, amplitude: float = 0.6) -> dict:
    return {"pitch": pitch, "start": start, "end": end, "amplitude": amplitude}


# --- Pure rules ---------------------------------------------------------------------------------------------------

def test_notes_outside_the_instrument_range_are_dropped_and_counted():
    notes = [note(27, 0, 1), note(28, 1, 2), note(63, 2, 3), note(64, 3, 4)]
    kept, dropped = filter_range(notes, 28, 63)
    assert [entry["pitch"] for entry in kept] == [28, 63] and dropped == 2


def test_without_a_range_only_the_format_limits_apply():
    kept, dropped = filter_range([note(20, 0, 1), note(21, 0, 1), note(108, 0, 1), note(109, 0, 1)], None, None)
    assert [entry["pitch"] for entry in kept] == [21, 108] and dropped == 2


def test_one_voice_keeps_the_louder_of_two_simultaneous_notes():
    voice = reduce_to_one_voice([note(40, 1.0, 1.5, 60), note(52, 1.01, 1.5, 90)])
    assert [(entry["pitch"], entry["velocity"]) for entry in voice] == [(52, 90)]


def test_one_voice_cuts_the_previous_note_when_the_next_one_starts():
    voice = reduce_to_one_voice([note(40, 1.0, 2.0, 80), note(43, 1.5, 2.5, 70)])
    assert [(entry["pitch"], entry["start"], entry["end"]) for entry in voice] == [(40, 1.0, 1.5), (43, 1.5, 2.5)]


def test_one_voice_drops_a_weak_note_inside_a_louder_one():
    voice = reduce_to_one_voice([note(40, 1.0, 2.0, 100), note(52, 1.3, 1.6, 30)])
    assert [entry["pitch"] for entry in voice] == [40] and voice[0]["end"] == 2.0


def test_one_voice_drops_notes_left_too_short():
    voice = reduce_to_one_voice([note(40, 1.0, 2.0, 80), note(43, 1.04, 1.2, 70), note(45, 1.2, 1.5, 80)])
    assert [(entry["pitch"], entry["start"], entry["end"]) for entry in voice] == [(43, 1.04, 1.2), (45, 1.2, 1.5)]


def test_velocity_follows_the_amplitude_and_stays_in_midi_range():
    assert velocity_from_amplitude(0.5) == 64
    assert velocity_from_amplitude(0.0) == 1
    assert velocity_from_amplitude(1.4) == 127


@pytest.mark.parametrize("instrument_id, mode", [
    ("bass-4-string", "monophonic"), ("fretless-bass", "monophonic"), ("tenor", "monophonic"),
    ("trumpet-bb", "monophonic"), ("violin", "monophonic"), ("diatonic-harmonica", "monophonic"),
    ("timpani", "monophonic"), ("guitar", "polyphonic"), ("piano", "polyphonic"), ("choir", "polyphonic"),
    ("marimba", "polyphonic"), ("roll", "polyphonic"), ("drum-kit", "drum-hits"), ("congas", None),
])
def test_each_instrument_sheet_has_its_transcription_mode(instrument_id, mode):
    assert transcription_mode(load_catalog().get(instrument_id)) == mode


def test_pitch_curve_reads_the_contour_in_fractions_of_a_semitone():
    contour = np.zeros((4, 264), dtype=np.float32)
    contour[0, 118] = 0.9
    contour[1, 118], contour[1, 119] = 0.6, 0.6
    contour[2, 118] = 0.1
    pitches = frame_pitches(contour)
    assert pitches[0] == pytest.approx(60.0)
    assert pitches[1] == pytest.approx(60 + 0.5 / 3)
    assert np.isnan(pitches[2]) and np.isnan(pitches[3])
    curve = build_pitch_curve(contour, np.array([0.0, 0.0116, 0.0232, 0.0348]), step=0.0232)
    assert curve["midi"] == [60.0, None]
    assert limit_curve({"start": 0.0, "step": 0.1, "midi": [47.0, 48.4, 72.6, None]}, 48, 72)["midi"] == [
        None, 48.4, None, None]


# --- Manifest and fallback ------------------------------------------------------------------------------------------

def test_recording_a_track_keeps_the_other_entries(tmp_path):
    paths = WorkPaths(tmp_path)
    record_track(paths, "bass", {"notes": 1})
    record_track(paths, "guitar", {"notes": 2})
    record_track(paths, "bass", {"notes": 3})
    assert read_tracks_manifest(paths)["tracks"] == {"bass": {"notes": 3}, "guitar": {"notes": 2}}


def test_a_broken_manifest_is_a_coded_error(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    (paths.midi_dir / "tracks.json").write_text("{", encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        read_tracks_manifest(paths)
    assert caught.value.info.code == "tracks-manifest-unreadable"


def test_backup_copies_the_track_notes_and_the_manifest(tmp_path):
    paths = WorkPaths(tmp_path)
    assert backup_track_outputs(paths, "bass") is None
    paths.midi_dir.mkdir(parents=True)
    paths.notes_file("track-bass").write_text("{}", encoding="utf-8")
    paths.midi_file("track-bass").write_bytes(b"MThd")
    record_track(paths, "bass", {"notes": 0})
    target = backup_track_outputs(paths, "bass", datetime(2026, 12, 2, 10, 0, 0))
    assert target == paths.transcription_dir / "backups" / "20261202-100000-transcribe-track-bass"
    assert (target / "Transcription" / "midi" / "track-bass.notes.json").is_file()
    assert (target / "Transcription" / "midi" / "track-bass.mid").is_file()
    assert (target / "Transcription" / "midi" / "tracks.json").is_file()


def test_arguments_name_the_track_for_the_queue(tmp_path):
    arguments = build_arguments(tmp_path, "lead_vocals", "tenor")
    assert arguments == ["transcribe-track", str(tmp_path), "--track", "lead_vocals", "--instrument", "tenor",
                         "--instrument-choice", "user"]
    assert track_argument(arguments) == "lead_vocals"
    assert track_argument(["analyze", str(tmp_path)]) is None


# --- The stage with the simulated engine
# ---------------------------------------------------------------------------------

def test_a_bass_track_keeps_one_voice_in_range_and_records_where_it_came_from(tmp_path):
    paths = make_work(tmp_path / "work", {"bass": -20.0})
    engine = FakeEngine([raw(40, 1.0, 1.5, 0.8), raw(52, 1.0, 1.4, 0.3), raw(90, 2.0, 2.5), raw(43, 1.5, 2.0)])
    write_played(paths.stems_dir / "bass.flac", engine.events)
    stream = io.StringIO()
    entry = transcribe_track(paths.root, "bass", "bass-4-string", ProgressReporter(stream), engine)
    assert engine.calls == [(paths.stems_dir / "bass.flac", False)] * 2
    assert [request.engine for request in engine.requests] == ["swift-f0", "basic-pitch"]
    document = json.loads(paths.notes_file("track-bass").read_text(encoding="utf-8"))
    assert document["source"] == "track-bass" and document["pedal"] == [] and "pitch_curve" not in document
    assert [(entry_["pitch"], entry_["velocity"]) for entry_ in document["notes"]] == [(40, 102), (43, 76)]
    assert entry["mode"] == "monophonic" and entry["dropped_out_of_range"] == 1 and entry["notes"] == 2
    assert entry["engine"] == "swift-f0" and entry["engine_version"] == "0.3.0" and entry["stems"] == ["bass"]
    # Both engines gave the same notes: the scores tie and the family's prior keeps the track.
    assert entry["recommended_engine"] == "swift-f0" and entry["engine_choice"] == "automatic"
    assert set(entry["engine_scores"]) == {"swift-f0", "basic-pitch"}
    assert entry["engine_scores"]["swift-f0"]["score"] == entry["engine_scores"]["basic-pitch"]["score"]
    assert (engine.requests[0].range_low, engine.requests[0].range_high) == (26, 63)
    assert read_tracks_manifest(paths)["tracks"]["bass"] == entry
    assert entry["file"] == "Transcription/midi/track-bass.notes.json"
    midi_notes, _ = read_midi_file(paths.midi_file("track-bass"))
    assert [(note["pitch"], note["velocity"]) for note in midi_notes] == [(40, 102), (43, 76)]
    assert {message.channel for message in mido.MidiFile(str(paths.midi_file("track-bass"))).tracks[1]
            if message.type == "note_on"} == {0}
    events = events_of(stream)
    assert events[0]["event"] == "plan"
    assert [step["id"] for step in events[0]["steps"]] == [
        "check-track", "load-model", "read-audio", "transcribe", "find-notes", "check-presence", "choose-engine",
        "write-notes", "split-lines"]
    assert {step["group"] for step in events[0]["steps"]} == {"transcribe-track"}
    assert events[-1] == {"event": "done", "step": "split-lines"}


def test_a_voice_track_also_saves_its_pitch_curve_inside_the_range(tmp_path):
    paths = make_work(tmp_path / "work", {"lead_vocals": -22.0})
    curve = {"start": 0.0, "step": 0.0232, "midi": [None, 60.2, 90.0]}
    engine = FakeEngine([raw(60, 0.0, 0.5)], curve)
    transcribe_track(paths.root, "lead_vocals", "tenor", ProgressReporter(io.StringIO()), engine)
    assert engine.calls[0][1] is True
    document = json.loads(paths.notes_file("track-lead_vocals").read_text(encoding="utf-8"))
    assert document["pitch_curve"] == {"start": 0.0, "step": 0.0232, "midi": [None, 60.2, None]}


def gliding_curve(source: int, target: int) -> dict:
    """A SwiftF0 curve: `source` held 0.6 s, a smooth glide of 0.3 s and `target` held 0.6 s."""
    glide = source + (target - source) * (1 - np.cos(np.linspace(0, np.pi, 21)[1:-1])) / 2
    values = np.concatenate([np.full(38, float(source)), glide, np.full(38, float(target))])
    return {"start": 0.0, "step": 0.016, "midi": [round(float(value), 2) for value in values]}


def test_a_part_that_can_glide_keeps_swift_f0_curve_and_its_glides_whichever_engine_is_active(tmp_path):
    paths = make_work(tmp_path / "work", {"bass": -20.0})
    swift_curve = gliding_curve(40, 45)
    engine = FakeEngine([raw(40, 0.0, 0.7), raw(45, 0.75, 1.4)],
                        curves_by_engine={"swift-f0": swift_curve,
                                          "basic-pitch": {"start": 0.0, "step": 0.0232, "midi": [41.0]}})
    write_played(paths.stems_dir / "bass.flac", engine.events)
    transcribe_track(paths.root, "bass", "double-bass", ProgressReporter(io.StringIO()), engine)
    assert [(request.engine, request.has_curve) for request in engine.requests] == [
        ("swift-f0", True), ("basic-pitch", True)]
    entry = transcribe_track(paths.root, "bass", "double-bass", ProgressReporter(io.StringIO()), engine,
                             "basic-pitch")
    # The earlier SwiftF0 curve serves: SwiftF0 does not run again.
    assert entry["engine"] == "basic-pitch"
    assert [request.engine for request in engine.requests[2:]] == ["basic-pitch"]
    document = json.loads(paths.notes_file("track-bass").read_text(encoding="utf-8"))
    assert document["pitch_curve"] == swift_curve
    glide = document["notes"][0]["glide"]
    assert (document["notes"][0]["pitch"], glide["from"], glide["to"]) == (40, 40, 45)
    assert 0.5 < glide["start"] < glide["end"] < 1.0 and "glide" not in document["notes"][1]
    candidates = json.loads(paths.midi_dir.joinpath("track-bass.basic-pitch.candidates.json").read_text("utf-8"))
    assert candidates["pitch_curve"] == swift_curve and candidates["glides"] == [glide]
    messages = list(mido.MidiFile(str(paths.midi_file("track-bass"))).tracks[1])
    assert [(message.control, message.value) for message in messages[:6]] == [
        (101, 0), (100, 0), (6, 12), (38, 0), (101, 127), (100, 127)]
    bends = [message.pitch for message in messages if message.type == "pitchwheel"]
    assert max(bends) > 0 and bends[-1] == 0


def test_a_part_that_cannot_glide_keeps_no_curve_nor_glides(tmp_path):
    paths = make_work(tmp_path / "work", {"bass": -20.0})
    engine = FakeEngine([raw(40, 0.0, 0.7), raw(45, 0.75, 1.4)], gliding_curve(40, 45))
    write_played(paths.stems_dir / "bass.flac", engine.events)
    transcribe_track(paths.root, "bass", "bass-4-string", ProgressReporter(io.StringIO()), engine)
    document = json.loads(paths.notes_file("track-bass").read_text(encoding="utf-8"))
    assert "pitch_curve" not in document and all("glide" not in entry for entry in document["notes"])


def test_a_guitar_track_keeps_its_chords(tmp_path):
    paths = make_work(tmp_path / "work", {"guitar": -25.0})
    engine = FakeEngine([raw(52, 0.0, 1.0), raw(56, 0.0, 1.0), raw(59, 0.0, 1.0)])
    write_played(paths.stems_dir / "guitar.flac", engine.events, dbfs=-25.0)
    entry = transcribe_track(paths.root, "guitar", "guitar", ProgressReporter(io.StringIO()), engine)
    assert entry["mode"] == "polyphonic" and entry["notes"] == 3
    assert entry["engine"] == "basic-pitch" and entry["engine_version"] == "0.4.0"


def write_bowed(path: Path, pitch: int, reattack: float | None, seconds: float = 4.0) -> None:
    """A held bowed-like tone (5 harmonics) from 0.2 s to 3.8 s; with `reattack`, the bow changes there: the level
    falls 18 dB over 40 ms and comes back in 15 ms."""
    t = np.arange(int(seconds * RATE)) / RATE
    phase = 2 * np.pi * 440 * 2 ** ((pitch - 69) / 12) * t
    tone = 0.05 * sum(np.sin(harmonic * phase) / harmonic for harmonic in range(1, 6))
    envelope = ((t >= 0.2) & (t < 3.8)).astype(np.float64)
    if reattack is not None:
        fall, rise = (t >= reattack - 0.04) & (t < reattack), (t >= reattack) & (t < reattack + 0.015)
        envelope[fall] = np.linspace(1.0, 0.125, int(fall.sum()))
        envelope[rise] = np.linspace(0.125, 1.0, int(rise.sum()))
    mono = (tone * envelope).astype(np.float32)
    soundfile.write(str(path), np.stack([mono, mono], axis=1), RATE)


@pytest.mark.parametrize("reattack, pieces", [(None, [2]), (2.0, [1, 1])])
def test_a_held_note_the_engine_cut_is_joined_and_a_new_bow_stroke_is_not(tmp_path, reattack, pieces):
    paths = make_work(tmp_path / "work", {"guitar": -25.0})
    write_bowed(paths.stems_dir / "guitar.flac", 64, reattack)
    engine = FakeEngine([raw(64, 0.2, 2.0, 0.5), raw(64, 2.0, 3.8, 0.7)])
    entry = transcribe_track(paths.root, "guitar", "guitar", ProgressReporter(io.StringIO()), engine)
    notes = json.loads((paths.root / entry["file"]).read_text(encoding="utf-8"))["notes"]
    assert [note.get("pieces", 1) for note in notes] == pieces and entry["notes"] == len(pieces)
    assert notes[0]["start"] == 0.2 and notes[-1]["end"] == 3.8


def test_percussion_is_checked_as_a_pitched_track_and_a_drum_kit_as_hits(tmp_path):
    paths = make_work(tmp_path / "work", {"drums": -20.0})
    timpani = load_catalog().get("timpani")
    write_stem_curation(paths, {"drums": 0.0}, drums_kind="percussion")
    mode, files, _ = track_transcription.check_track(paths, "drums", timpani)
    assert mode == "monophonic" and files == {"drums": paths.stems_dir / "drums.flac"}
    with pytest.raises(CodedError) as caught:
        track_transcription.check_track(paths, "drums", load_catalog().get("drum-kit"))
    assert caught.value.info.code == "instrument-not-transcribable"
    write_stem_curation(paths, {"drums": 0.0}, drums_kind="drum-kit")
    with pytest.raises(CodedError) as caught:
        track_transcription.check_track(paths, "drums", timpani)
    assert caught.value.info.code == "instrument-not-transcribable"


@pytest.mark.parametrize("tracks, track, instrument, code", [
    ({"bass": -20.0}, "bass", "kazoo", "instrument-unknown"),
    ({"bass": -20.0}, "guitar", "guitar", "track-missing"),
    ({"bass": -70.0}, "bass", "bass-4-string", "track-silent"),
    ({"bass": -20.0}, "bass", "drum-kit", "instrument-not-transcribable"),
    ({"bass": -20.0}, "bass", "congas", "instrument-not-transcribable"),
    ({"drums": -20.0, "kick": -25.0}, "kick", "guitar", "instrument-not-transcribable"),
    ({"drums": -20.0}, "drums", "drum-kit", "drums-not-separated"),
    ({"drums": -80.0}, "drums", "drum-kit", "track-silent"),
])
def test_a_track_that_cannot_be_transcribed_fails_the_check_step_with_its_code(tmp_path, tracks, track, instrument,
                                                                               code):
    paths = make_work(tmp_path / "work", tracks)
    # The SW tracks more than 15 dB under the mix (at -20 dBFS) went to Discarded.
    levels = {name: level + 20.0 for name, level in tracks.items() if name in STEMS_FROM_MIX}
    write_stem_curation(paths, levels, discarded=tuple(name for name, level in levels.items() if level < -15.0))
    stream = io.StringIO()
    with pytest.raises(CodedError) as caught:
        transcribe_track(paths.root, track, instrument, ProgressReporter(stream), FakeEngine([]))
    assert caught.value.info.code == code
    failed = [event for event in events_of(stream) if event["event"] == "fail"]
    assert [(event["step"], event["error"]["code"]) for event in failed] == [("check-track", code)]
    assert not paths.notes_file(f"track-{track}").exists()


def test_drums_come_from_the_six_pieces_and_a_piece_alone_gives_only_its_notes(tmp_path):
    paths = make_work(tmp_path / "work", {"drums": -20.0, **{piece: -30.0 for piece in DRUM_PIECES}}, seconds=3.0)
    t = np.arange(int(0.3 * RATE)) / RATE
    for piece, frequency, times in (("kick", 60.0, (0.5, 1.5, 2.5)), ("snare", 200.0, (1.0, 2.0))):
        signal = np.zeros(3 * RATE, dtype=np.float32)
        for start in times:
            first = int(start * RATE)
            signal[first:first + len(t)] += np.sin(2 * np.pi * frequency * t) * np.exp(-t / 0.05)
        soundfile.write(str(paths.stem_file(piece)), np.stack([signal, signal], axis=1), RATE)
    stream = io.StringIO()
    entry = transcribe_track(paths.root, "drums", "drum-kit", ProgressReporter(stream))
    document = json.loads(paths.notes_file("track-drums").read_text(encoding="utf-8"))
    assert [(round(entry_["start"], 1), entry_["pitch"]) for entry_ in document["notes"]] == [
        (0.5, 36), (1.0, 38), (1.5, 36), (2.0, 38), (2.5, 36)]
    assert entry["mode"] == "drum-hits" and entry["engine"] == "drum-hits"
    assert entry["stems"] == [*DRUM_PIECES, "drums"] and entry["engine_version"] == "2" and entry["lanes"] == {}
    midi = mido.MidiFile(str(paths.midi_file("track-drums")))
    hits = [(message.channel, message.note) for message in midi.tracks[1] if message.type == "note_on"]
    assert hits == [(9, 36), (9, 38), (9, 36), (9, 38), (9, 36)]
    steps = [event["id"] for event in events_of(stream)[0]["steps"]]
    assert steps == ["check-track", "read-audio", "detect-hits", "find-sounds", "write-notes"]
    units = {event["unit"] for event in events_of(stream) if event["event"] == "progress"}
    assert units == {"tracks"}
    snare = transcribe_track(paths.root, "snare", "drum-kit", ProgressReporter(io.StringIO()))
    assert snare["notes"] == 2 and snare["source"] == "track-snare"
    assert set(read_tracks_manifest(paths)["tracks"]) == {"drums", "snare"}


def two_sound_track(seconds: float) -> np.ndarray:
    """A low drum every second and a bright click on the off-beats: 2 sounds the percussion keeps apart."""
    t = np.arange(int(0.25 * RATE)) / RATE
    drum = np.sin(2 * np.pi * 90 * t) * np.exp(-t / 0.08)
    click = np.random.default_rng(3).normal(0, 1, len(t)) * np.exp(-t / 0.01)
    click = np.diff(click, prepend=0.0) * 0.5
    signal = np.zeros(int(seconds * RATE))
    for index, start in enumerate(np.arange(0.5, seconds - 0.5, 0.5)):
        sound = drum if index % 2 == 0 else click
        first = int(start * RATE)
        signal[first:first + len(t)] += 0.5 * sound
    return np.stack([signal, signal], axis=1).astype(np.float32)


def test_percussion_gives_each_sound_its_lane_on_the_percussion_channel(tmp_path):
    paths = make_work(tmp_path / "work", {"drums": -20.0}, seconds=8.0)
    write_stem_curation(paths, {"drums": 0.0}, drums_kind="percussion")
    soundfile.write(str(paths.stem_file("drums")), two_sound_track(8.0), RATE)
    stream = io.StringIO()
    entry = transcribe_track(paths.root, "drums", "percussion", ProgressReporter(stream))
    assert entry["mode"] == "percussion-hits" and entry["engine"] == "percussion-hits"
    assert entry["engine_version"] == track_transcription.PERCUSSION_ENGINE_VERSION
    assert entry["stems"] == ["drums"] and entry["origin"]["kind"] == "stem"
    assert sorted(entry["lanes"].values()) == [7, 7] and entry["notes"] == 14
    midi = mido.MidiFile(str(paths.midi_file("track-drums")))
    assert {message.channel for message in midi.tracks[1] if message.type == "note_on"} == {9}
    steps = [event["id"] for event in events_of(stream)[0]["steps"]]
    assert steps == ["check-track", "read-audio", "find-sounds", "write-notes"]
    assert {event["unit"] for event in events_of(stream) if event["event"] == "progress"} == {"sounds"}


def test_the_kit_keeps_the_percussion_that_plays_beside_it(tmp_path):
    """A kick on the beats in its piece and, in the whole drums track, the same kick and a bright tone between beats:
    the tone becomes a percussion lane beside the kit; the kick heard again in the whole track does not."""
    paths = make_work(tmp_path / "work", {"drums": -20.0, **{piece: -30.0 for piece in DRUM_PIECES}}, seconds=10.0)
    t = np.arange(int(0.25 * RATE)) / RATE
    kick = np.sin(2 * np.pi * 60 * t) * np.exp(-t / 0.06)
    tone = np.sin(2 * np.pi * 2500 * t) * np.exp(-t / 0.03)
    kick_track, whole = np.zeros(10 * RATE), np.zeros(10 * RATE)
    for start in np.arange(1.0, 9.0, 1.0):
        first = int(start * RATE)
        kick_track[first:first + len(t)] += 0.6 * kick
        whole[first:first + len(t)] += 0.6 * kick
        whole[int((start + 0.5) * RATE):int((start + 0.5) * RATE) + len(t)] += 0.3 * tone
    for name, signal in (("kick", kick_track), ("drums", whole)):
        soundfile.write(str(paths.stem_file(name)), np.stack([signal, signal], axis=1).astype(np.float32), RATE)
    entry = transcribe_track(paths.root, "drums", "drum-kit", ProgressReporter(io.StringIO()))
    assert max(entry["lanes"].values()) == 8
    document = json.loads(paths.notes_file("track-drums").read_text(encoding="utf-8"))
    assert len([note for note in document["notes"] if note["pitch"] == 36]) == 8
    beside = {}
    for note in document["notes"]:
        if note["pitch"] != 36:
            beside.setdefault(note["pitch"], []).append(note["start"])
    assert any(np.allclose(starts, np.arange(1.5, 9.0, 1.0), atol=0.02) for starts in beside.values())
    on_kicks = [start for starts in beside.values() for start in starts if abs(start - round(start)) < 0.03]
    assert not on_kicks


@pytest.mark.parametrize(("track", "mode", "kind", "is_allowed"), [
    ("drums", "percussion-hits", "percussion", True),
    ("drums", "percussion-hits", "drum-kit", True),
    ("snare", "percussion-hits", "drum-kit", False),
    ("guitar", "percussion-hits", "drum-kit", False),
    ("drums", "drum-hits", "percussion", False),
    ("drums", "monophonic", "percussion", True),
    ("drums", "monophonic", "drum-kit", False),
])
def test_which_tracks_each_mode_reads(tmp_path, track, mode, kind, is_allowed):
    paths = make_work(tmp_path / "work", {"drums": -20.0})
    write_stem_curation(paths, {"drums": 0.0}, drums_kind=kind)
    curation = track_transcription.read_stem_curation(paths.curation_file)
    assert track_transcription.is_transcribable(track, mode, curation) is is_allowed


# --- The engine subprocess ----------------------------------------------------------------------------------------

def pitch_request(folder: Path, engine: str = "basic-pitch") -> EngineRequest:
    return EngineRequest(engine, folder / "a.flac", folder / "out.json", None, None, False)


def write_fake_engine(engine_dir: Path, lines: list[str], exit_code: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """An engine interpreter that prints `lines` and ends with `exit_code`, whatever script it is asked to run."""
    script = engine_dir / "fake_engine.py"
    script.write_text(f"import sys\nprint({chr(10).join(lines)!r})\nsys.exit({exit_code})\n", encoding="utf-8")
    interpreter = write_fake_interpreter(engine_dir, script)
    monkeypatch.setenv(engines.ENGINE_INTERPRETER_VARIABLE, str(interpreter))


def test_an_engine_that_dies_without_reporting_fails_its_current_step(tmp_path, monkeypatch):
    write_fake_engine(tmp_path, [f'{PREFIX}{{"event": "start", "step": "transcribe"}}', "out of memory"], 3,
                      monkeypatch)
    monkeypatch.setattr(track_transcription, "PITCH_ENGINE_DIR", tmp_path)
    stream = io.StringIO()
    with pytest.raises(CodedError) as caught:
        track_transcription.run_note_engine(pitch_request(tmp_path), ProgressReporter(stream))
    assert caught.value.info.code == "pitch-engine-failed"
    events = events_of(stream)
    assert events[0] == {"event": "start", "step": "transcribe"}
    assert events[1]["event"] == "fail" and events[1]["step"] == "transcribe"
    assert events[1]["error"]["code"] == "pitch-engine-failed" and events[1]["error"]["params"] == {"exit_code": 3}
    assert "out of memory" in events[1]["error"]["detail"]


def test_an_engine_that_reports_its_own_failure_is_not_reported_twice(tmp_path, monkeypatch):
    failure = {"event": "fail", "step": "load-model",
               "error": {"code": "pitch-model-invalid", "params": {"path": "x"}, "detail": ""}}
    write_fake_engine(tmp_path, [f"{PREFIX}{json.dumps(failure)}"], 1, monkeypatch)
    monkeypatch.setattr(track_transcription, "PITCH_ENGINE_DIR", tmp_path)
    stream = io.StringIO()
    with pytest.raises(CodedError):
        track_transcription.run_note_engine(pitch_request(tmp_path), ProgressReporter(stream))
    assert [event["error"]["code"] for event in events_of(stream) if event["event"] == "fail"] == [
        "pitch-model-invalid"]


def test_a_missing_engine_environment_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(track_transcription, "PITCH_ENGINE_DIR", tmp_path)
    monkeypatch.setenv(engines.ENGINE_INTERPRETER_VARIABLE, str(tmp_path / "missing"))
    with pytest.raises(CodedError) as caught:
        track_transcription.run_note_engine(pitch_request(tmp_path), ProgressReporter(io.StringIO()))
    assert caught.value.info.code == "command-not-run"


@pytest.mark.skipif(not engines.ENGINES["pitch"].is_available(),
                    reason="engines/pitch is not installed")
@pytest.mark.parametrize("engine", ["basic-pitch", "swift-f0"])
def test_the_real_engine_finds_a_held_tone(tmp_path, engine):
    seconds = 2.0
    t = np.arange(int(seconds * RATE)) / RATE
    tone = 0.3 * np.sin(2 * np.pi * 220.0 * t)
    tone[: int(0.5 * RATE)] = 0.0
    audio = tmp_path / "tone.flac"
    soundfile.write(str(audio), tone.astype(np.float32), RATE)
    stream = io.StringIO()
    request = EngineRequest(engine, audio, tmp_path / "out.json", 45, 69, True)
    payload = track_transcription.run_note_engine(request, ProgressReporter(stream))
    assert payload["engine"] == engine and payload["engine_version"]
    assert any(event["pitch"] == 57 and event["start"] == pytest.approx(0.5, abs=0.1) for event in payload["events"])
    voiced = [value for value in payload["pitch_curve"]["midi"] if value is not None]
    assert voiced and np.median(voiced) == pytest.approx(57.0, abs=0.1)
    assert [event["step"] for event in events_of(stream) if event["event"] == "done"] == [
        "load-model", "read-audio", "transcribe", "find-notes"]
    assert not os.path.exists(tmp_path / "out.json.tmp")


def test_a_curated_unit_of_other_is_transcribed_from_its_file_and_keeps_its_origin(tmp_path):
    paths = make_work(tmp_path / "work", {"other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    engine = FakeEngine([raw(62, 0.0, 0.4), raw(74, 0.05, 0.3, 0.2), raw(30, 0.5, 0.9)])
    write_played(paths.stems_dir / "heads" / "other" / "saxophone.flac", engine.events, seconds=1.0)
    entry = transcribe_track(paths.root, "other/saxophone", "alto-sax", ProgressReporter(io.StringIO()), engine)
    unit_file = paths.stems_dir / "heads" / "other" / "saxophone.flac"
    # A saxophone can glide: every engine is asked for the pitch curve.
    assert engine.calls == [(unit_file, True)] * 2
    assert [(request.engine, request.checks_section) for request in engine.requests] == [("basic-pitch", True),
                                                                                         ("swift-f0", False)]
    assert entry["source"] == "track-other-saxophone"
    assert entry["file"] == "Transcription/midi/track-other-saxophone.notes.json"
    assert entry["mode"] == "monophonic" and entry["notes"] == 1 and entry["dropped_out_of_range"] == 1
    assert entry["stems"] == ["other/saxophone"]
    assert entry["origin"] == {"kind": "curated-unit", "files": ["Transcription/stems/heads/other/saxophone.flac"],
                               "unit": "other/saxophone", "name": "Saxophone"}
    assert read_tracks_manifest(paths)["tracks"]["other/saxophone"] == entry
    document = json.loads(paths.notes_file("track-other-saxophone").read_text(encoding="utf-8"))
    assert document["source"] == "track-other-saxophone" and [note["pitch"] for note in document["notes"]] == [62]
    assert paths.midi_file("track-other-saxophone").is_file()


def transcribe_section_unit(tmp_path, polyphony: float, engine: str | None = None,
                            fake: FakeEngine | None = None) -> tuple[WorkPaths, FakeEngine, dict]:
    """The curated sax of the test work (monophonic wind profile) with 2 voices at once and the given polyphony."""
    paths = WorkPaths(tmp_path / "work")
    if fake is None:
        paths = make_work(paths.root, {"other": -20.0})
        write_curation(paths, seconds=0.2, with_question=False)
        fake = FakeEngine([raw(62, 0.0, 0.8), raw(66, 0.0, 0.8), raw(64, 1.0, 1.8), raw(69, 1.0, 1.8)],
                          polyphony=polyphony)
        write_played(paths.stems_dir / "heads" / "other" / "saxophone.flac", fake.events, seconds=2.0)
    fake.polyphony = polyphony
    entry = transcribe_track(paths.root, "other/saxophone", "alto-sax", ProgressReporter(io.StringIO()), fake, engine)
    return paths, fake, entry


def test_a_curated_head_measured_as_a_section_keeps_its_voices_with_basic_pitch(tmp_path):
    _, engine, entry = transcribe_section_unit(tmp_path, 0.8)
    assert [(request.engine, request.checks_section) for request in engine.requests] == [("basic-pitch", True)]
    assert entry["mode"] == "polyphonic" and entry["engine"] == "basic-pitch"
    assert entry["recommended_engine"] == "basic-pitch" and entry["polyphony"] == 0.8
    assert entry["notes"] == 4


def test_a_curated_head_measured_as_a_solo_line_stays_on_swift_f0_with_one_voice(tmp_path):
    _, engine, entry = transcribe_section_unit(tmp_path, 0.1)
    assert engine.requests[0].checks_section
    assert entry["mode"] == "monophonic" and entry["engine"] == "swift-f0"
    assert entry["recommended_engine"] == "swift-f0" and entry["polyphony"] == 0.1
    assert entry["notes"] == 2


def test_asking_for_swift_f0_on_a_section_gives_one_voice_and_keeps_the_measure(tmp_path):
    paths, fake, _ = transcribe_section_unit(tmp_path, 0.8)
    _, _, entry = transcribe_section_unit(tmp_path, 0.8, "swift-f0", fake)
    assert not fake.requests[-1].checks_section
    assert entry["mode"] == "monophonic" and entry["engine"] == "swift-f0" and entry["notes"] == 2
    assert entry["recommended_engine"] == "basic-pitch" and entry["polyphony"] == 0.8
    assert set(entry["candidates"]) == {"basic-pitch", "swift-f0"}
    assert read_tracks_manifest(paths)["tracks"]["other/saxophone"] == entry


def test_a_stem_is_never_measured_as_a_section(tmp_path):
    paths = make_work(tmp_path / "work", {"bass": -20.0})
    engine = FakeEngine([raw(40, 0.0, 1.0)], polyphony=0.9)
    write_played(paths.stems_dir / "bass.flac", engine.events)
    entry = transcribe_track(paths.root, "bass", "bass-4-string", ProgressReporter(io.StringIO()), engine)
    assert not engine.requests[0].checks_section
    assert entry["mode"] == "monophonic" and "polyphony" not in entry


def test_a_violin_head_measured_as_a_solo_line_goes_to_yourmt3_after_the_section_check(tmp_path):
    paths = make_work(tmp_path / "work", {"other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    fake = FakeEngine([raw(62, 0.0, 0.8), raw(64, 1.0, 1.8)], polyphony=0.1)
    write_played(paths.stems_dir / "heads" / "other" / "saxophone.flac", fake.events, seconds=2.0)
    entry = transcribe_track(paths.root, "other/saxophone", "violin", ProgressReporter(io.StringIO()), fake)
    assert [(request.engine, request.checks_section) for request in fake.requests] == [
        ("basic-pitch", True), ("yourmt3", False), ("swift-f0", False)]
    assert entry["mode"] == "monophonic" and entry["engine"] == "yourmt3" and entry["notes"] == 2
    assert entry["recommended_engine"] == "yourmt3" and entry["polyphony"] == 0.1
    assert set(entry["candidates"]) == set(entry["engine_scores"]) == {"basic-pitch", "yourmt3", "swift-f0"}


def test_a_violin_head_measured_as_a_section_stays_with_basic_pitch_and_never_runs_yourmt3(tmp_path):
    paths = make_work(tmp_path / "work", {"other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    fake = FakeEngine([raw(62, 0.0, 0.8), raw(66, 0.0, 0.8), raw(64, 1.0, 1.8), raw(69, 1.0, 1.8)], polyphony=0.8)
    write_played(paths.stems_dir / "heads" / "other" / "saxophone.flac", fake.events, seconds=2.0)
    entry = transcribe_track(paths.root, "other/saxophone", "violin", ProgressReporter(io.StringIO()), fake)
    assert [request.engine for request in fake.requests] == ["basic-pitch"]
    assert entry["mode"] == "polyphonic" and entry["engine"] == "basic-pitch" and entry["notes"] == 4
    assert "engine_scores" not in entry
    assert entry["recommended_engine"] == "basic-pitch" and entry["polyphony"] == 0.8


def test_asking_for_yourmt3_on_a_section_skips_the_check_and_keeps_the_measure(tmp_path):
    paths = make_work(tmp_path / "work", {"other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    fake = FakeEngine([raw(62, 0.0, 0.8), raw(66, 0.0, 0.8), raw(64, 1.0, 1.8), raw(69, 1.0, 1.8)], polyphony=0.8)
    write_played(paths.stems_dir / "heads" / "other" / "saxophone.flac", fake.events, seconds=2.0)
    transcribe_track(paths.root, "other/saxophone", "violin", ProgressReporter(io.StringIO()), fake)
    entry = transcribe_track(paths.root, "other/saxophone", "violin", ProgressReporter(io.StringIO()), fake, "yourmt3")
    assert [request.engine for request in fake.requests] == ["basic-pitch", "yourmt3"]
    assert entry["mode"] == "polyphonic" and entry["engine"] == "yourmt3" and entry["notes"] == 4
    assert entry["engine_choice"] == "user"
    assert entry["recommended_engine"] == "basic-pitch" and entry["polyphony"] == 0.8
    assert set(entry["candidates"]) == {"basic-pitch", "yourmt3"}


def test_a_violin_stem_runs_its_candidates_without_a_section_check(tmp_path):
    paths = make_work(tmp_path / "work", {"other": -20.0})
    fake = FakeEngine([raw(62, 0.0, 0.8), raw(64, 1.0, 1.8)], polyphony=0.9)
    write_played(paths.stems_dir / "other.flac", fake.events, seconds=2.0)
    entry = transcribe_track(paths.root, "other", "violin", ProgressReporter(io.StringIO()), fake)
    assert [(request.engine, request.checks_section) for request in fake.requests] == [
        ("yourmt3", False), ("swift-f0", False), ("basic-pitch", False)]
    assert entry["engine"] == "yourmt3" and "polyphony" not in entry


def test_the_section_check_reaches_the_pitch_engine_command(tmp_path):
    request = EngineRequest("swift-f0", tmp_path / "a.flac", tmp_path / "out.json", 55, 100, False, True)
    _, command = engine_command(request)
    assert "--section-check" in command
    _, command = engine_command(EngineRequest("swift-f0", tmp_path / "a.flac", tmp_path / "out.json", 55, 100, False))
    assert "--section-check" not in command


@pytest.mark.skipif(not engines.ENGINES["pitch"].is_available(),
                    reason="engines/pitch is not installed")
@pytest.mark.parametrize("frequencies, engine, is_section", [
    ((220.0,), "swift-f0", False),
    ((220.0, 277.18), "basic-pitch", True),
])
def test_the_real_engine_measures_a_section_and_picks_basic_pitch_for_it(tmp_path, frequencies, engine, is_section):
    seconds = 3.0
    t = np.arange(int(seconds * RATE)) / RATE
    tone = sum(0.2 * np.sin(2 * np.pi * frequency * t) for frequency in frequencies)
    audio = tmp_path / "tone.flac"
    soundfile.write(str(audio), tone.astype(np.float32), RATE)
    request = EngineRequest("swift-f0", audio, tmp_path / "out.json", 45, 81, False, True)
    payload = track_transcription.run_note_engine(request, ProgressReporter(io.StringIO()))
    assert payload["engine"] == engine
    assert (payload["polyphony"] >= SECTION_POLYPHONY) == is_section
    pitches = {event["pitch"] for event in payload["events"]}
    assert 57 in pitches and (61 in pitches) == is_section


def test_a_stem_and_the_drums_record_their_origin_too(tmp_path):
    paths = make_work(tmp_path / "work", {"bass": -20.0})
    entry = transcribe_track(paths.root, "bass", "bass-4-string", ProgressReporter(io.StringIO()), FakeEngine([]))
    assert entry["origin"] == {"kind": "stem", "files": ["Transcription/stems/bass.flac"]}


@pytest.mark.parametrize("track, instrument, code", [
    ("other/viola", "viola", "track-missing"),
    ("other/bells", "glockenspiel", "track-missing"),
    ("other/organ", "drum-kit", "instrument-not-transcribable"),
])
def test_a_unit_that_is_not_a_track_or_with_a_drum_sheet_fails_with_its_code(tmp_path, track, instrument, code):
    paths = make_work(tmp_path / "work", {"other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    with pytest.raises(CodedError) as caught:
        transcribe_track(paths.root, track, instrument, ProgressReporter(io.StringIO()), FakeEngine([]))
    assert caught.value.info.code == code


def test_a_unit_backup_folder_uses_a_dash_instead_of_the_slash(tmp_path):
    paths = make_work(tmp_path / "work", {"other": -20.0})
    paths.midi_dir.mkdir(parents=True)
    paths.notes_file("track-other-organ").write_text("{}", encoding="utf-8")
    target = backup_track_outputs(paths, "other/organ", datetime(2026, 12, 3, 10, 0, 0))
    assert target.name == "20261203-100000-transcribe-track-other-organ"
    assert (target / "Transcription" / "midi" / "track-other-organ.notes.json").is_file()


def plucked_string(frequency: float, seconds: float) -> np.ndarray:
    """A plucked string (Karplus-Strong), so that Transkun finds the note as on a guitar."""
    generator = np.random.default_rng(1)
    period = round(RATE / frequency)
    buffer = generator.uniform(-1.0, 1.0, period)
    output = np.zeros(int(seconds * RATE))
    for index in range(len(output)):
        output[index] = buffer[index % period]
        buffer[index % period] = 0.996 * 0.5 * (buffer[index % period] + buffer[(index + 1) % period])
    return 0.3 * output


@pytest.mark.gpu
@pytest.mark.skipif(not engines.ENGINES["transkun"].is_available(),
                    reason="engines/transkun is not installed")
def test_the_real_transkun_engine_finds_a_plucked_string(tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_DEVICE", "cpu")
    audio = tmp_path / "strings.flac"
    signal = np.concatenate([np.zeros(RATE // 4), plucked_string(110.0, 1.0), plucked_string(164.81, 1.0),
                             np.zeros(RATE // 4)])
    soundfile.write(str(audio), signal.astype(np.float32), RATE)
    stream = io.StringIO()
    request = EngineRequest("transkun", audio, tmp_path / "out.json", 40, 83, False)
    payload = track_transcription.run_note_engine(request, ProgressReporter(stream))
    assert payload["engine"] == "transkun" and payload["engine_version"] == "2.0.1"
    assert (45, 0.2) in [(event["pitch"], round(event["start"], 1)) for event in payload["events"]]
    assert all(0 < event["amplitude"] <= 1 for event in payload["events"])
    assert {"event": "device", "step": "transcribe", "device": "cpu", "fallback": True} in events_of(stream)
    assert [event["step"] for event in events_of(stream) if event["event"] == "done"] == [
        "load-model", "read-audio", "transcribe", "find-notes"]


@pytest.mark.parametrize("choice", ["user", "suggested"])
def test_the_entry_records_who_chose_the_instrument(tmp_path, choice):
    paths = make_work(tmp_path / "work", {"bass": -20.0})
    engine = FakeEngine([raw(40, 1.0, 1.5, 0.8)])
    write_played(paths.stems_dir / "bass.flac", engine.events)
    entry = transcribe_track(paths.root, "bass", "bass-4-string", ProgressReporter(io.StringIO()), engine,
                             instrument_choice=choice)
    assert entry["instrument_choice"] == choice
    assert read_tracks_manifest(paths)["tracks"]["bass"]["instrument_choice"] == choice


def test_a_hand_typed_instrument_counts_as_the_users_choice_and_the_queue_passes_it_on(tmp_path):
    paths = make_work(tmp_path / "work", {"bass": -20.0})
    engine = FakeEngine([raw(40, 1.0, 1.5, 0.8)])
    write_played(paths.stems_dir / "bass.flac", engine.events)
    assert transcribe_track(paths.root, "bass", "bass-4-string", ProgressReporter(io.StringIO()),
                            engine)["instrument_choice"] == "user"
    arguments = build_arguments(tmp_path, "bass", "bass-4-string", instrument_choice="suggested")
    assert arguments[arguments.index("--instrument-choice") + 1] == "suggested"


def test_the_solo_instrument_is_transcribed_from_the_original_mix(tmp_path):
    paths = make_work(tmp_path / "work", {"guitar": -20.0, "bass": -70.0})
    soundfile.write(str(paths.audio_file), stem_audio("guitar", -20.0, 4.0), RATE)
    engine = FakeEngine([raw(52, 0.0, 0.4)])
    entry = transcribe_track(paths.root, "guitar", "guitar", ProgressReporter(io.StringIO()), engine)
    assert engine.calls[0][0] == paths.audio_file
    assert entry["origin"] == {"kind": "mix", "files": ["Transcription/audio.wav"],
                               "track": {"kind": "stem", "files": ["Transcription/stems/guitar.flac"]}}


def test_a_part_of_a_work_with_several_instruments_reads_its_own_track(tmp_path):
    paths = make_work(tmp_path / "work", {"guitar": -20.0, "bass": -20.0})
    soundfile.write(str(paths.audio_file), stem_audio("guitar", -20.0, 4.0), RATE)
    engine = FakeEngine([raw(52, 0.0, 0.4)])
    entry = transcribe_track(paths.root, "guitar", "guitar", ProgressReporter(io.StringIO()), engine)
    assert engine.calls[0][0] == paths.stems_dir / "guitar.flac"
    assert entry["origin"]["kind"] == "stem"
