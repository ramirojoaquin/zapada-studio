"""The recording session without an interface: arming a track opens the input and shows its level, Record goes into
the armed track (or a new one) as a new version, and deleting lets the mixer go first and the files after, even when
the system keeps them open for a moment (Windows does not delete a file the mixer process is still reading)."""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pytest
from fake_audio_input import FakeInputBackend
from mix_work import make_mix_work
from take_helpers import save_in_new_track

from zapada.app.work import takes_session
from zapada.app.work.takes_session import TakesSession
from zapada.audio.audio_input import BLOCK_FRAMES, AudioInput
from zapada.audio.latency_calibration import SAMPLE_RATE
from zapada.audio.mix_state import MixState
from zapada.audio.takes import CapturedTake, TakesDocument, TakesError, read_takes, read_takes_document
from zapada.works.work import WorkPaths

WORK_RATE = 44_100
CREATED = datetime(2026, 12, 11, 5, 30, 0)


class ReloadingController:
    """The player as the session sees it: it records each reload of the takes and reads them from the work."""

    def __init__(self) -> None:
        self.reloads = 0
        self.paths: WorkPaths | None = None
        self.speed_percent = 100
        self.pitch_shift_semitones = 0
        self.is_playing = False
        self.position = 2.0

    def current_time(self) -> float:
        self.position += BLOCK_FRAMES / SAMPLE_RATE
        return self.position

    def reload_takes(self) -> None:
        self.reloads += 1

    def takes(self) -> TakesDocument:
        return TakesDocument() if self.paths is None else read_takes_document(self.paths)

    def is_mix_loaded(self) -> bool:
        return True

    def is_paused(self) -> bool:
        return not self.is_playing

    def toggle_pause(self) -> None:
        self.is_playing = not self.is_playing

    def mix_state(self) -> MixState:
        return MixState()


@pytest.fixture
def session(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(takes_session, "DELETE_RETRY_MILLISECONDS", 10)
    paths = WorkPaths(tmp_path / "work")
    session = TakesSession(ReloadingController(), object(), lambda: 0.0)
    session.open_work(paths)
    return session, paths


@pytest.fixture
def recording(qtbot, tmp_path):
    """A session over a work with separated tracks and a fake microphone."""
    paths = make_mix_work(tmp_path / "work", seconds=4.0)
    controller = ReloadingController()
    controller.paths = paths
    backend = FakeInputBackend(sample_rate=SAMPLE_RATE)
    session = TakesSession(controller, AudioInput(backend), lambda: 0.0)
    session.open_work(paths)
    yield session, paths, backend
    session.close_work()


def save_one_take(paths: WorkPaths):
    capture = CapturedTake(np.full(4800, 0.1, dtype=np.float32), SAMPLE_RATE, 0.0)
    return save_in_new_track(paths, "Toma 1", capture, 0.0, WORK_RATE, CREATED)


def hold_files(monkeypatch, failures: int) -> list:
    """Makes the first `failures` deletions fail as an open file does on Windows; returns the attempts."""
    attempts: list = []
    delete_files = takes_session.delete_take_files

    def delete_when_released(paths, take) -> None:
        attempts.append(take.id)
        if len(attempts) <= failures:
            raise TakesError("takes-unsaveable", "the file is open in another process")
        delete_files(paths, take)

    monkeypatch.setattr(takes_session, "delete_take_files", delete_when_released)
    return attempts


def test_a_take_still_open_is_deleted_once_the_mixer_lets_go_of_it(qtbot, session, monkeypatch):
    session, paths = session
    take = save_one_take(paths)
    attempts = hold_files(monkeypatch, failures=3)
    errors: list[str] = []
    session.error_occurred.connect(errors.append)
    session.delete_take(take.id)
    assert read_takes(paths) == [] and session.controller.reloads == 1
    qtbot.waitUntil(lambda: not (paths.takes_dir / take.file).exists(), timeout=2000)
    assert len(attempts) == 4 and errors == []


def test_a_take_that_never_lets_go_reports_the_error_and_leaves_the_list_without_it(qtbot, session, monkeypatch):
    session, paths = session
    take = save_one_take(paths)
    attempts = hold_files(monkeypatch, failures=takes_session.DELETE_ATTEMPTS)
    errors: list[str] = []
    session.error_occurred.connect(errors.append)
    session.delete_take(take.id)
    qtbot.waitUntil(lambda: len(errors) == 1, timeout=2000)
    assert len(attempts) == takes_session.DELETE_ATTEMPTS and read_takes(paths) == []


def test_adding_a_track_arms_it_and_the_input_level_arrives(qtbot, recording):
    session, _paths, backend = recording
    armed: list[str] = []
    session.armed_changed.connect(armed.append)
    track = session.add_track("Mi guitarra", "acoustic-guitar")
    assert session.armed_track == track.id and armed == [track.term] and backend.running_streams == 1
    with qtbot.waitSignal(session.input_level_changed, check_params_cb=lambda level: level > 0.4, timeout=2000):
        backend.active_stream.push(np.full(BLOCK_FRAMES, 0.5, dtype=np.float32))
    session.toggle_arm(track.id)
    assert session.armed_track == "" and armed == [track.term, ""] and backend.running_streams == 0


def test_recording_without_an_armed_track_adds_one_and_each_recording_is_a_new_version(qtbot, recording):
    session, paths, backend = recording
    saved: list[tuple[str, str]] = []
    session.take_saved.connect(lambda name, file: saved.append((name, file)))
    for _ in range(2):
        session.start_recording()
        assert session.is_recording() and session.controller.is_playing
        backend.active_stream.push(np.full(BLOCK_FRAMES * 8, 0.3, dtype=np.float32))
        start, block_seconds, peaks = session.recorded_peaks()
        assert len(peaks) == 8 and block_seconds == pytest.approx(BLOCK_FRAMES / SAMPLE_RATE)
        assert peaks.max() == pytest.approx(0.3) and start > 1.9
        session.stop_recording()
        session.controller.is_playing = False
    document = read_takes_document(paths)
    (track,) = document.tracks
    versions = document.takes_of(track.id)
    assert track.name == "My take 1" and [take.name for take in versions] == ["Take 1", "Take 2"]
    assert track.active_take == versions[1].id and session.armed_track == track.id
    assert saved[-1] == ("My take 1", str(paths.takes_dir / versions[1].file))
    session.choose_take(track.id, versions[0].id)
    assert session.sounding_file(track.id) == paths.takes_dir / versions[0].file


def test_recording_is_refused_when_the_work_is_slowed_down(qtbot, recording):
    session, paths, _backend = recording
    session.controller.speed_percent = 75
    errors: list[str] = []
    session.error_occurred.connect(errors.append)
    session.start_recording()
    assert not session.is_recording() and len(errors) == 1 and read_takes_document(paths).tracks == ()


def test_removing_the_armed_track_disarms_it_and_deletes_its_versions(qtbot, recording):
    session, paths, backend = recording
    track = session.add_track("Voz", "tenor")
    session.start_recording()
    backend.active_stream.push(np.full(BLOCK_FRAMES * 4, 0.3, dtype=np.float32))
    session.stop_recording()
    (take,) = read_takes(paths)
    session.remove_track(track.id)
    assert session.armed_track == "" and backend.running_streams == 0
    assert read_takes_document(paths).tracks == ()
    qtbot.waitUntil(lambda: not (paths.takes_dir / take.file).exists(), timeout=2000)


def test_renaming_and_choosing_the_instrument_are_saved(qtbot, recording):
    session, paths, _backend = recording
    track = session.add_track("", "")
    assert track.name == "My take 1"
    session.rename_track(track.id, "  Bajo  ")
    session.set_instrument(track.id, "bass-4-string")
    reread = read_takes_document(paths).track(track.id)
    assert (reread.name, reread.instrument) == ("Bajo", "bass-4-string")
