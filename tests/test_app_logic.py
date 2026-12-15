"""Window-less logic of the app: clock, note index, practice, jobs, MIDI and shortcuts."""
import re
from pathlib import Path

import numpy as np

from zapada.app.player.midi_render import cached_wav_path, is_cache_current
from zapada.app.player.practice import LoopBounds, PracticeSession, has_loop_wrapped
from zapada.app.shortcuts import SHORTCUTS
from zapada.app.viewers.note_index import NoteIndex
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.soundfont import build_fluidsynth_command
from zapada.instruments.keyboard_geometry import is_black_key
from zapada.works.media import MediaKind
from zapada.works.pipeline import import_steps
from zapada.works.work import WorkPaths

DOCS = Path(__file__).resolve().parents[1] / "docs" / "app.md"


def test_clock_interpolates_with_the_speed():
    clock = PlaybackClock(duration=100)
    clock.jump(10.0, monotonic=0.0)
    clock.set_speed(0.5, monotonic=0.0)
    clock.set_playing(True, monotonic=0.0)
    assert clock.now(monotonic=2.0) == 11.0
    clock.set_playing(False, monotonic=2.0)
    assert clock.now(monotonic=50.0) == 11.0


def test_clock_jumps_if_the_reading_differs_a_lot_and_corrects_smoothly_otherwise():
    clock = PlaybackClock(duration=100)
    clock.jump(0.0, monotonic=0.0)
    clock.set_playing(True, monotonic=0.0)
    clock.observe(30.0, monotonic=1.0)
    assert clock.now(monotonic=1.0) == 30.0
    clock.observe(31.02, monotonic=2.0)
    assert 30.99 < clock.now(monotonic=2.0) < 31.02


def test_clock_does_not_exceed_the_duration():
    clock = PlaybackClock(duration=5)
    clock.jump(4.0, monotonic=0.0)
    clock.set_playing(True, monotonic=0.0)
    assert clock.now(monotonic=10.0) == 5.0


def test_visible_window_of_the_piano_roll_only_brings_what_is_seen():
    notes = [{"pitch": 60 + i % 12, "start": i * 0.01, "end": i * 0.01 + 0.2, "velocity": 70} for i in range(10_000)]
    notes.append({"pitch": 40, "start": 0.0, "end": 100.0, "velocity": None})
    index = NoteIndex(notes)
    visible = index.visible(50.0, 52.0)
    assert 150 < len(visible) < 450
    assert np.all(visible.ends > 50.0) and np.all(visible.starts <= 52.0)
    assert 40 in set(visible.pitches.tolist())
    assert len(index.visible(500.0, 600.0)) == 0
    assert index.sounding_pitches(50.005) >= {40}


def test_black_keys():
    assert [is_black_key(p) for p in (60, 61, 62, 63, 64)] == [False, True, False, True, False]


def test_progressive_practice_goes_up_to_100():
    session = PracticeSession(start_percent=80, step_percent=10, repetitions=2)
    changes = [session.complete_repetition() for _ in range(6)]
    assert changes == [False, True, False, True, False, True]
    assert session.is_finished and session.speed_percent == 100
    assert session.complete_repetition() is False


def test_loop_wraparound_detection():
    limits = LoopBounds(10.0, 20.0)
    assert has_loop_wrapped(19.9, 10.1, limits)
    assert not has_loop_wrapped(15.0, 15.04, limits)
    assert not has_loop_wrapped(19.9, 19.95, limits)


def test_import_steps_separate_every_recording():
    assert import_steps(MediaKind.VIDEO) == ["separate-stems", "curate-stems", "analyze", "beats"]
    assert import_steps(MediaKind.AUDIO) == ["separate-stems", "curate-stems", "analyze", "beats"]
    assert import_steps(MediaKind.MIDI) == ["analyze"]
    assert import_steps(MediaKind.SCORE) == ["analyze"]


def test_wav_cache_depends_on_the_midi_date(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    paths.midi_file("piano-stem").write_bytes(b"MThd")
    assert not is_cache_current(paths, "piano-stem")
    cached_wav_path(paths, "piano-stem").write_bytes(b"RIFF")
    assert is_cache_current(paths, "piano-stem")
    paths.midi_file("piano-stem").touch()
    import os
    os.utime(cached_wav_path(paths, "piano-stem"), (1, 1))
    assert not is_cache_current(paths, "piano-stem")


def test_fluidsynth_command():
    soundfont, midi = Path("/sf.sf2"), Path("/a.mid")
    command = build_fluidsynth_command("fluidsynth", soundfont, midi, Path("/a.wav"))
    assert command[0] == "fluidsynth" and "-F" in command and command[-2:] == [str(soundfont), str(midi)]


def test_each_shortcut_is_in_the_guide():
    text = DOCS.read_text(encoding="utf-8")
    missing = [spec.label for spec in SHORTCUTS if spec.label not in text]
    assert not missing, f"missing in docs/app.md: {missing}"


def test_shortcuts_have_no_duplicates():
    keys = [key for spec in SHORTCUTS for key in spec.keys]
    assert len(keys) == len(set(keys))
    assert len({spec.action_id for spec in SHORTCUTS}) == len(SHORTCUTS)
    assert not re.search("[—–]", " ".join(spec.label for spec in SHORTCUTS))
