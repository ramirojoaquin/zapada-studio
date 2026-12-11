"""Lyrics of a recorded track: the file next to its take, the `--track` argument of the lyrics command and the engine
choosing the audio and the output. No model is loaded: Whisper and the alignment are stubbed."""
from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest
from take_helpers import save_in_new_track
from test_engine_devices import load_engine_module

from zapada.audio.takes import (
    CapturedTake,
    create_track,
    delete_take_files,
    read_takes_document,
    remove_take,
    save_take,
    take_lyrics_path,
    take_path,
    update_track,
)
from zapada.errors import CodedError
from zapada.lyrics.document import read_lyrics_document
from zapada.runtime import engines
from zapada.works.work import WorkPaths

CREATED = datetime(2026, 12, 8, 15, 30, 12)
RATE = 44100
SAMPLE_RATE = 16000


def capture_of(start: float = 0.0) -> CapturedTake:
    return CapturedTake(np.full(4800, 0.1, dtype=np.float32), 48000, start)


@pytest.fixture
def paths(tmp_path) -> WorkPaths:
    work = WorkPaths(tmp_path / "work")
    work.work_file.parent.mkdir(parents=True)
    work.work_file.write_text(json.dumps({"title": "Work"}), encoding="utf-8")
    return work


@pytest.fixture
def lyrics_engine(monkeypatch):
    return load_engine_module(monkeypatch, "lyrics/transcribe_lyrics.py", "lyrics_track_under_test")


@pytest.fixture
def stubbed_whisper(lyrics_engine, monkeypatch):
    """Whisper and the alignment replaced: the audio loaded is the path it was asked for."""
    loaded = []

    class FakeModel:
        def transcribe(self, audio, batch_size, language):
            return {"segments": [{"text": "la la la", "start": 0.5, "end": 2.0}], "language": language}

    def load_audio(path):
        loaded.append(path)
        return np.zeros(SAMPLE_RATE, dtype=np.float32)

    monkeypatch.setattr(lyrics_engine, "whisperx", SimpleNamespace(
        load_audio=load_audio, load_model=lambda *args, **kwargs: FakeModel()))
    monkeypatch.setattr(lyrics_engine, "plan_devices", lambda torch_module: ("cpu", "cpu", "int8"))
    monkeypatch.setattr(lyrics_engine, "detect_language", lambda model, audio: ("en", 0.9))
    monkeypatch.setattr(lyrics_engine, "free_gpu_memory", lambda device: None)
    monkeypatch.setattr(lyrics_engine.align_models, "align_model_for", lambda language: None)
    return loaded


def test_the_lyrics_of_a_take_sit_next_to_it_and_go_with_it(paths):
    take = save_in_new_track(paths, "Voice", capture_of(), 0.0, RATE, CREATED)
    lyrics = take_lyrics_path(paths, take)
    assert lyrics.parent == take_path(paths, take).parent and lyrics.name == f"{take.id}.lyrics.json"
    lyrics.write_text("{}", encoding="utf-8")
    doomed, _ = remove_take(paths, take.id)
    delete_take_files(paths, doomed)
    assert not lyrics.exists() and not take_path(paths, take).exists()


def test_the_engine_transcribes_the_take_that_sounds_into_its_own_file(lyrics_engine, stubbed_whisper, paths):
    track = create_track(paths, "Voice", "voice-lead", CREATED)
    first = save_take(paths, track.id, "Take 1", capture_of(), 0.0, RATE, CREATED)
    second = save_take(paths, track.id, "Take 2", capture_of(), 0.0, RATE, CREATED)
    update_track(paths, track.id, active_take=first.id)
    work_lyrics = paths.lyrics_file
    work_lyrics.parent.mkdir(parents=True, exist_ok=True)
    work_lyrics.write_text("untouched", encoding="utf-8")
    assert lyrics_engine.run_track_lyrics(paths.root, track.term) == 0
    assert stubbed_whisper == [str(take_path(paths, first))]
    document = read_lyrics_document(take_lyrics_path(paths, first))
    assert document["verses"] and not take_lyrics_path(paths, second).exists()
    assert work_lyrics.read_text(encoding="utf-8") == "untouched"
    assert read_takes_document(paths).active_take(read_takes_document(paths).track(track.id)).id == first.id


def test_a_track_without_a_take_fails_with_its_name(lyrics_engine, stubbed_whisper, paths):
    track = create_track(paths, "Empty voice", "voice-lead", CREATED)
    with pytest.raises(CodedError) as error:
        lyrics_engine.run_track_lyrics(paths.root, track.term)
    assert error.value.info.code == "recorded-track-empty" and error.value.info.params == {"track": "Empty voice"}
    assert stubbed_whisper == []


def test_an_unknown_track_is_reported(lyrics_engine, stubbed_whisper, paths):
    create_track(paths, "Voice", "voice-lead", CREATED)
    with pytest.raises(CodedError) as error:
        lyrics_engine.run_track_lyrics(paths.root, "take-nothing")
    assert error.value.info.code == "recorded-track-not-found"


def test_the_engine_parses_track_and_keeps_it_apart_from_the_other_modes(lyrics_engine, monkeypatch):
    seen = []
    monkeypatch.setattr(lyrics_engine, "run_track_lyrics", lambda root, term: seen.append((root.name, term)) or 0)
    monkeypatch.setattr("sys.argv", ["transcribe_lyrics.py", "work", "--track", "take-1", "--replace-edited"])
    assert lyrics_engine.main() == 0 and seen == [("work", "take-1")]
    monkeypatch.setattr("sys.argv", ["transcribe_lyrics.py", "work", "--track", "take-1", "--provided"])
    with pytest.raises(SystemExit):
        lyrics_engine.main()


def test_the_command_asks_for_takes_json_with_track_and_for_the_separation_otherwise(monkeypatch, tmp_path, capsys):
    seen = []
    monkeypatch.setattr(engines, "run_invocation", lambda invocation: seen.append(invocation.command[2:]) or 0)
    assert engines.run_lyrics([str(tmp_path), "--track", "take-1"]) == engines.EXIT_FAILURE
    assert "takes.json" in capsys.readouterr().err
    takes_file = WorkPaths(tmp_path).takes_file
    takes_file.parent.mkdir(parents=True)
    takes_file.write_text("{}", encoding="utf-8")
    assert engines.run_lyrics([str(tmp_path), "--track", "take-1"]) == 0
    assert seen == [[str(tmp_path.resolve()), "--track", "take-1"]]
    assert engines.run_lyrics([str(tmp_path)]) == engines.EXIT_FAILURE
    assert engines.parse_lyrics_arguments(["work", "--track", "take-1", "--provided"]) is None


def write_take_lyrics(paths: WorkPaths, take, text: str) -> None:
    from zapada.lyrics.document import LANGUAGE_FIXED, LyricsHeader, build_verse_lyrics_document, write_lyrics_document

    header = LyricsHeader("en", LANGUAGE_FIXED, None, "model", "int8", 1.0)
    segments = [{"text": text, "start": 0.2, "end": 1.0}]
    write_lyrics_document(take_lyrics_path(paths, take), build_verse_lyrics_document(segments, header))


def test_a_recorded_lane_reads_the_lyrics_of_the_take_that_sounds_and_other_lanes_do_not(tmp_path):
    from test_multitrack_model import BAND, make_work

    from zapada.app.mixer.multitrack_section import load_lanes_notes
    from zapada.works.multitrack import build_lanes

    paths = make_work(tmp_path, BAND)
    track = create_track(paths, "Voice", "voice-lead", CREATED)
    first = save_take(paths, track.id, "Take 1", capture_of(), 0.0, RATE, CREATED)
    second = save_take(paths, track.id, "Take 2", capture_of(), 0.0, RATE, CREATED)
    write_take_lyrics(paths, first, "hello there")
    lanes = [lane for lane in build_lanes(tmp_path) if lane.track in (track.term, "bass")]
    assert {lane.track for lane in lanes} == {track.term, "bass"}
    assert load_lanes_notes(paths, lanes)[track.term].syllables == []
    update_track(paths, track.id, active_take=first.id)
    loaded = load_lanes_notes(paths, lanes)
    assert [syllable.label.strip("-") for syllable in loaded[track.term].syllables] == ["hello", "there"]
    assert loaded["bass"].syllables == []
    update_track(paths, track.id, active_take=second.id)
    assert load_lanes_notes(paths, lanes)[track.term].syllables == []
