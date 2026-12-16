"""Mixer connected to the player, with headless mpv (ao=null) and the mixer in a thread with the null output: every
mix sounds through the own engine with a single stretcher ("All" with the original audio, any other with the tracks),
the rendered transcription, sync after seeks, Optimize proxy and invalidation, and state saved per work."""
import io
import json
import logging
import multiprocessing
import os
import statistics
import threading
import time
from types import SimpleNamespace

import pytest
from mix_work import make_mix_work, write_tone
from PySide6.QtCore import QObject, Signal

from zapada.app.player.controller import PlayerController
from zapada.app.player.listening import ListeningMode
from zapada.app.player.mpv_video import create_mpv
from zapada.app.player.track_mixer import TrackMixer
from zapada.app.tasks.jobs import JobStatus
from zapada.audio.mix_host import MixHost, serve_mix
from zapada.audio.mix_proxy import render_proxy
from zapada.audio.mix_state import (
    ORIGINAL_SOURCE,
    TRANSCRIPTION_SOURCE,
    MixPreset,
    PartMode,
    TrackSettings,
    load_mix_state,
)
from zapada.errors import NO_ERROR
from zapada.progress import ProgressReporter
from zapada.works import work

logger = logging.getLogger(__name__)

WORK_ID = "work-test"
SEEK_COUNT = 20

# How long a check that something does NOT change waits before looking.
STEADY_MILLISECONDS = 300

def start_thread_host():
    """The mixer in a thread of the test process (the output is the null one of conftest.py)."""
    app_end, mixer_end = multiprocessing.Pipe()
    thread = threading.Thread(target=serve_mix, args=(mixer_end, os.getppid(), MixHost()), daemon=True)
    thread.start()
    return app_end, thread.join


class FakeQueue(QObject):
    """Job queue that records what was queued; the test renders the proxy and reports the end."""

    job_finished = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.jobs: list[SimpleNamespace] = []
        self.cancelled: list[SimpleNamespace] = []

    def enqueue(self, label, arguments, work_root=None, stage=""):
        job = SimpleNamespace(label=label, arguments=arguments, stage=stage, status=JobStatus.QUEUED, error=NO_ERROR,
                              is_active=True)
        self.jobs.append(job)
        return job

    def cancel(self, job) -> None:
        job.status, job.is_active = JobStatus.CANCELLED, False
        self.cancelled.append(job)


@pytest.fixture
def mix_player(tmp_path, monkeypatch, qtbot):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "work", seconds=8.0, work_id=WORK_ID, with_video=True)
    controller = PlayerController(create_mpv(headless=True), track_mixer=TrackMixer(host_starter=start_thread_host))
    queue = FakeQueue()
    controller.attach_job_queue(queue)
    controller.load(paths.root / "Video" / "proxy.mkv")
    qtbot.waitUntil(lambda: controller.clock.duration > 7.0, timeout=10000)
    controller.open_mix(paths, WORK_ID)
    qtbot.waitUntil(lambda: controller._is_mix_loaded, timeout=10000)
    yield SimpleNamespace(controller=controller, paths=paths, queue=queue)
    controller.shutdown()


def has_video_shown_frame_after(controller: PlayerController, seek_at: float) -> bool:
    """mpv reported its position after the seek and after the last sync correction (which is another seek of its own).
    """
    last_jump = max(seek_at, controller._last_sync_correction)
    return controller._mpv_time is not None and controller._mpv_time[1] > last_jump


def wait_for_levels(qtbot, controller: PlayerController) -> dict:
    with qtbot.waitSignal(controller.track_levels_changed, timeout=5000) as signal:
        pass
    return signal.args[0]


def test_all_tracks_as_recorded_plays_the_original_through_the_mixer(open_stretcher_count, mix_player, qtbot):
    controller = mix_player.controller
    controller.resume()
    qtbot.wait(STEADY_MILLISECONDS)
    assert controller.is_original_active() and controller.is_mix_sounding
    assert controller.player.mute is True and list(controller.player.af) == []
    gains = controller._mixer_gains()
    assert gains[ORIGINAL_SOURCE] == 1.0 and all(gains[name] == 0.0 for name in ("vocals", "bass", "guitar"))
    # The tracks are read only for their meters: each one moves while the original sounds in their place.
    levels = wait_for_levels(qtbot, controller)
    qtbot.waitUntil(lambda: all(level > 0.0 for level in wait_for_levels(qtbot, controller).values()), timeout=3000)
    assert set(levels) == {"vocals", "bass", "guitar"}
    qtbot.waitUntil(lambda: open_stretcher_count() == 1, timeout=3000)



def test_a_work_with_tracks_never_plays_the_rendered_transcription_and_drops_it_with_the_work(
        mix_player, qtbot, tmp_path):
    controller = mix_player.controller
    transcription = tmp_path / "transcription.wav"
    write_tone(transcription, 440.0, 8.0)
    controller.attach_transcription(transcription)
    qtbot.waitUntil(lambda: TRANSCRIPTION_SOURCE in controller._sent_sources and controller._is_mix_loaded,
                    timeout=10000)
    assert controller._mixer_gains()[TRANSCRIPTION_SOURCE] == 0.0
    controller.set_track_volume_percent("bass", 40)
    # The notes of the whole work would sound with another instrument: each track keeps its recording until its own
    # MIDI is ready.
    controller.set_listening_mode(ListeningMode.TRANSCRIPTION)
    gains = controller._mixer_gains()
    assert not controller.is_transcription_wanted() and gains[TRANSCRIPTION_SOURCE] == 0.0
    assert gains["bass"] == 0.4 and gains["vocals"] == 1.0 and controller.listening_gains() == (1.0, 0.0)
    controller.set_listening_mode(ListeningMode.ORIGINAL)
    assert controller._mixer_gains()[TRANSCRIPTION_SOURCE] == 0.0 and controller.start_optimize()
    other = make_mix_work(tmp_path / "other", seconds=4.0, work_id="other-work")
    controller.open_mix(other, "other-work")
    assert controller.transcription_path is None
    qtbot.waitUntil(lambda: controller._is_mix_loaded, timeout=10000)
    assert TRANSCRIPTION_SOURCE not in controller._sent_sources

def test_changing_a_track_switches_to_the_mix_with_a_single_stretcher(open_stretcher_count, mix_player, qtbot):
    controller = mix_player.controller
    controller.resume()
    with qtbot.waitSignal(controller.mix_state_changed) as changed:
        controller.set_track_volume_percent("bass", 50)
    assert changed.args[0].tracks == {"bass": TrackSettings(50)}
    assert controller.is_mix_sounding and not controller.is_original_active()
    assert controller.player.mute is True and controller._mixer_gains()[ORIGINAL_SOURCE] == 0.0
    levels = wait_for_levels(qtbot, controller)
    assert set(levels) == {"vocals", "bass", "guitar"} and all(0.0 <= level <= 1.0 for level in levels.values())
    # The pipeline that was sounding fades out over the next block and is closed outside the audio thread after it,
    # which a coarse clock (Windows) can leave for after the first levels: what stays is a single stretcher.
    qtbot.waitUntil(lambda: open_stretcher_count() == 1, timeout=3000)
    controller.set_speed_percent(80)
    controller.set_transpose(2)
    qtbot.wait(STEADY_MILLISECONDS)
    assert open_stretcher_count() == 1 and list(controller.player.af) == []
    controller.set_coupled(True)
    qtbot.waitUntil(lambda: open_stretcher_count() == 0, timeout=5000)
    assert list(controller.player.af) == []
    controller.set_coupled(False)
    controller.apply_preset(MixPreset.ALL)
    assert controller.is_mix_sounding and controller._mixer_gains()[ORIGINAL_SOURCE] == 1.0
    assert controller.player.mute is True and list(controller.player.af) == []


def test_presets_follow_play_along(mix_player):
    controller = mix_player.controller
    controller.set_my_part("guitar")
    controller.set_part_mode(PartMode.GUIDE)
    controller.apply_preset(MixPreset.WITHOUT_MY_PART)
    state = controller.mix_state()
    assert state.is_your_part_enabled and state.your_part.mode == PartMode.GUIDE
    assert controller.is_mix_sounding
    controller.apply_preset(MixPreset.ONLY_MY_PART)
    state = controller.mix_state()
    assert not state.is_your_part_enabled and state.tracks == {"guitar": TrackSettings(is_soloed=True)}
    controller.apply_preset(MixPreset.ALL)
    assert controller.is_original_active()
    with pytest.raises(ValueError):
        controller.set_track_muted("tuba", True)


def test_undo_and_redo_bring_back_the_mix_through_the_player(mix_player, qtbot):
    controller = mix_player.controller
    edits = []
    controller.mix_edited.connect(lambda: edits.append(True))
    controller.set_track_muted("vocals", True)
    for volume in (80, 60, 40):
        controller.set_track_volume_percent("bass", volume)
    controller.apply_preset(MixPreset.ALL)
    assert len(edits) == 3 and controller.is_original_active()
    assert controller.undo_mix()
    assert controller.mix_state().tracks == {"vocals": TrackSettings(is_muted=True), "bass": TrackSettings(40)}
    assert controller.is_mix_sounding
    assert controller.undo_mix() and controller.mix_state().tracks == {"vocals": TrackSettings(is_muted=True)}
    assert controller.undo_mix() and controller.mix_state().tracks == {}
    assert not controller.can_undo_mix() and not controller.undo_mix()
    assert controller.redo_mix() and controller.redo_mix() and controller.redo_mix()
    assert controller.is_original_active() and not controller.redo_mix()
    assert len(edits) == 3
    controller.undo_mix()
    qtbot.waitUntil(lambda: load_mix_state(mix_player.paths).tracks == controller.mix_state().tracks, timeout=3000)
    controller.open_mix(mix_player.paths, WORK_ID)
    assert not controller.can_undo_mix() and not controller.can_redo_mix()


# The shared CI runners give no real-time guarantee: there a late frame of 1 ms over budget failed it. It runs in the
# full suite on a machine of its own.
@pytest.mark.realtime
def test_the_video_follows_the_mix_after_seeks(mix_player, qtbot):
    """Drift between the video (mpv) and the mix measured 20 times, after each seek (see docs/app.md)."""
    controller = mix_player.controller
    controller.set_track_muted("vocals", True)
    with qtbot.waitSignal(controller.track_mixer.position_reported, timeout=5000):
        controller.resume()
    drifts = []
    for index in range(SEEK_COUNT):
        seek_at = time.monotonic()
        controller.seek(0.5 + (index * 2.7) % 6.0)
        # The drift is measured once mpv has shown the frame of the seek (or of the correction that followed it): before
        # that its position is the one before the seek and what would be measured is how long a loaded machine takes,
        # not the sync.
        qtbot.waitUntil(lambda: has_video_shown_frame_after(controller, seek_at), timeout=10000)
        reports = []

        def collect(seconds: float, stamp: float, _levels: dict, _master: tuple) -> None:
            reports.append((seconds, stamp))

        controller.track_mixer.position_reported.connect(collect)
        qtbot.waitUntil(lambda: len(reports) >= 3, timeout=3000)
        controller.track_mixer.position_reported.disconnect(collect)
        seconds, stamp = reports[-1]
        drifts.append(abs(controller.video_drift(seconds, stamp)))
        # One instant for both sides: reading the clock and the monotonic time apart lets a pause of a loaded runner
        # between the two calls count as drift.
        checked_at = time.monotonic()
        assert abs(controller.clock.now(checked_at) - seconds - (checked_at - stamp) * controller.clock.speed) < 0.05
    logger.info("Video to mix offset after %d seeks: median %.1f ms, maximum %.1f ms, %d corrections", SEEK_COUNT,
                statistics.median(drifts) * 1000, max(drifts) * 1000, controller.sync_corrections)
    assert statistics.median(drifts) < 0.04
    assert max(drifts) < 0.1


def test_pause_and_resume_keep_the_mix_where_the_clock_is(mix_player, qtbot):
    controller = mix_player.controller
    controller.set_track_volume_percent("guitar", 20)
    with qtbot.waitSignal(controller.track_mixer.position_reported, timeout=5000):
        controller.resume()
    controller.pause()
    qtbot.waitUntil(lambda: not controller.clock.is_playing, timeout=3000)
    paused_at = controller.clock.now()
    controller.seek(paused_at + 1.0)
    qtbot.waitUntil(lambda: abs(controller.player.time_pos - (paused_at + 1.0)) < 0.05, timeout=3000)
    resumed_at = time.monotonic()
    controller.resume()
    with qtbot.waitSignal(controller.track_mixer.position_reported, timeout=3000) as report:
        pass
    seconds, stamp, _levels, _master = report.args
    # Judged at the report's own instant, not when the test gets it: a loaded runner can deliver it late. From the
    # resume to that instant the mix can only have advanced that long from where it was left.
    target = paused_at + 1.0
    assert target - 0.05 <= seconds <= target + (stamp - resumed_at) * controller.clock.speed + 0.05


def test_the_loop_reaches_the_mix(mix_player, qtbot):
    controller = mix_player.controller
    controller.set_track_volume_percent("bass", 10)
    controller.set_loop(2.0, 3.0)
    controller.seek(2.0)
    controller.resume()
    positions = []
    controller.track_mixer.position_reported.connect(lambda seconds, _stamp, _levels,
                                                     _master: positions.append(seconds))
    # Counted from the first report inside the loop: the ones before it may still be from before the seek, as many as
    # the mixer process takes to apply it on a loaded machine.
    def reports_in_loop() -> list[float]:
        start = next((index for index, seconds in enumerate(positions) if 2.0 <= seconds <= 3.0), len(positions))
        return positions[start:]

    # 2 passes of the 1 s loop at about 30 reports a second.
    qtbot.waitUntil(lambda: len(reports_in_loop()) >= 60, timeout=10000)
    outside = [seconds for seconds in reports_in_loop() if not 1.9 <= seconds <= 3.05]
    assert not outside, positions


def test_optimize_renders_plays_the_proxy_and_is_invalidated_by_a_change(mix_player, qtbot):
    controller, queue, paths = mix_player.controller, mix_player.queue, mix_player.paths
    assert controller.start_optimize() is False
    controller.set_track_volume_percent("vocals", 30)
    controller.set_speed_percent(80)
    assert controller.start_optimize() is True
    job = queue.jobs[-1]
    assert job.stage == "mix-proxy" and job.arguments[0] == "mix-proxy"
    output = work.mix_proxy_path(paths.root, WORK_ID, controller.current_proxy_key())
    assert job.arguments[job.arguments.index("--output") + 1] == str(output)
    reporter = ProgressReporter(io.StringIO())
    reporter.start("render-mix")
    render_proxy(paths.root, output, 0.8, 0, False, {"vocals": 0.3, "bass": 1.0, "guitar": 1.0}, reporter)
    job.status, job.is_active = JobStatus.DONE, False
    with qtbot.waitSignal(controller.optimize_ready, timeout=3000):
        queue.job_finished.emit(job)
    assert controller.is_optimized()
    controller.resume()
    levels = wait_for_levels(qtbot, controller)
    assert set(levels) == {"vocals", "bass", "guitar"}
    with qtbot.waitSignal(controller.optimize_invalidated, timeout=1000):
        controller.set_track_volume_percent("bass", 90)
    assert not controller.is_optimized()
    assert controller.start_optimize() is True
    pending = queue.jobs[-1]
    with qtbot.waitSignal(controller.optimize_invalidated, timeout=1000):
        controller.set_speed_percent(90)
    assert queue.cancelled == [pending]
    controller.set_speed_percent(80)
    controller.set_track_volume_percent("bass", 100)
    with qtbot.waitSignal(controller.optimize_ready, timeout=1000):
        assert controller.start_optimize() is True
    assert queue.jobs[-1] is pending


def test_an_optimize_job_that_ends_without_a_proxy_says_it_stopped(mix_player, qtbot):
    controller, queue = mix_player.controller, mix_player.queue
    controller.set_track_volume_percent("vocals", 30)
    for status in (JobStatus.CANCELLED, JobStatus.FAILED):
        assert controller.start_optimize() is True
        job = queue.jobs[-1]
        job.status, job.is_active = status, False
        with qtbot.waitSignal(controller.optimize_stopped, timeout=1000):
            queue.job_finished.emit(job)
        assert not controller.is_optimized()


def test_the_mix_state_is_saved_with_the_work_and_restored(mix_player, qtbot):
    controller, paths = mix_player.controller, mix_player.paths
    controller.set_track_muted("guitar", True)
    controller.set_track_solo("vocals", True)
    controller.set_my_part("bass", "fretless-bass")
    controller.set_guide_level(0.35)
    controller.set_expanded_tracks(["vocals"])
    qtbot.waitUntil(lambda: "mix" in json.loads(paths.work_file.read_text()), timeout=2000)
    saved = controller.mix_state()
    controller.close_mix()
    assert controller.mix_state().tracks == {}
    with qtbot.waitSignal(controller.mix_state_changed, timeout=2000) as restored:
        controller.open_mix(paths, WORK_ID)
    assert restored.args[0] == saved
    assert restored.args[0].your_part.guide_percent == 35
    assert restored.args[0].your_part.instrument == "fretless-bass"
    controller.set_my_part(None, "fretless-bass")
    assert controller.mix_state().your_part.instrument is None
    document = json.loads(paths.work_file.read_text())
    assert document["title"] == "Test" and document["mix"]["tracks"]["guitar"]["muted"] is True


def test_a_failing_mixer_returns_to_the_original_and_says_why(mix_player, qtbot):
    from zapada.errors import ErrorInfo

    controller = mix_player.controller
    controller.set_track_volume_percent("bass", 40)
    assert controller.is_mix_sounding
    with qtbot.waitSignal(controller.error_occurred, timeout=1000) as error:
        controller.track_mixer.failed.emit(ErrorInfo("mix-device-failed"))
    assert "audio output" in error.args[0]
    qtbot.waitUntil(lambda: controller.player.mute is False, timeout=2000)
    assert not controller.is_mix_sounding and not controller._is_mix_loaded
    assert list(controller.player.af) == [] and controller.player.audio_pitch_correction is True


def test_the_real_mixer_process_starts_loads_and_shuts_down(tmp_path, qtbot):
    paths = make_mix_work(tmp_path / "work", seconds=2.0)
    mixer = TrackMixer()
    stem_paths = {name: str(paths.stems_dir / f"{name}.wav") for name in ("vocals", "bass", "guitar")}
    with qtbot.waitSignal(mixer.loaded, timeout=20000) as loaded:
        mixer.send("load", stem_paths, 44100, {"vocals": 1.0}, (1.0, 0, False))
    assert loaded.args[0] == pytest.approx(2.0)
    mixer.shutdown()


def test_positions_reported_before_the_last_jump_arrived_are_dropped(qtbot):
    """A position still in the Pipe when the app jumps elsewhere would pull the clock and the video back."""
    mixer = TrackMixer(host_starter=start_thread_host)
    reported = []
    mixer.position_reported.connect(lambda seconds, _stamp, _levels, _master: reported.append(seconds))
    mixer.send("seek", 4.0, False)
    mixer.send("seek", 6.0, False)
    for seconds, seeks_received in ((2.0, 0), (4.0, 1), (6.0, 2)):
        mixer._replied.emit(("position", seconds, time.monotonic(), {}, (0.0, 0.0), seeks_received))
    assert reported == [6.0]
    mixer.shutdown()


class KillableHosts:
    """Starts the mixer in a thread like `start_thread_host` and lets it be killed: the thread ends and closes its end
    of the Pipe, as when the process dies."""

    def __init__(self) -> None:
        self.app_ends = []

    def __call__(self):
        app_end, mixer_end = multiprocessing.Pipe()

        def run() -> None:
            try:
                serve_mix(mixer_end, os.getppid(), MixHost())
            finally:
                mixer_end.close()

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.app_ends.append(app_end)
        return app_end, thread.join

    def kill_last(self) -> None:
        self.app_ends[-1].send(("shutdown",))


@pytest.fixture
def killable_player(tmp_path, monkeypatch, qtbot):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "work", seconds=8.0, work_id=WORK_ID, with_video=True)
    hosts = KillableHosts()
    controller = PlayerController(create_mpv(headless=True), track_mixer=TrackMixer(host_starter=hosts))
    controller.attach_job_queue(FakeQueue())
    controller.load(paths.root / "Video" / "proxy.mkv")
    qtbot.waitUntil(lambda: controller.clock.duration > 7.0, timeout=10000)
    controller.open_mix(paths, WORK_ID)
    qtbot.waitUntil(lambda: controller._is_mix_loaded, timeout=10000)
    yield SimpleNamespace(controller=controller, hosts=hosts)
    controller.shutdown()


def test_pause_and_play_repeated_keep_the_mixer_working(mix_player, qtbot):
    controller = mix_player.controller
    controller.set_track_volume_percent("bass", 50)
    for _ in range(5):
        controller.resume()
        with qtbot.waitSignal(controller.track_mixer.position_reported, timeout=3000):
            pass
        controller.pause()
        qtbot.waitUntil(lambda: not controller.clock.is_playing, timeout=3000)
    controller.set_track_solo("guitar", True)
    controller.resume()
    with qtbot.waitSignal(controller.track_mixer.position_reported, timeout=3000):
        pass
    assert controller.is_mix_sounding and controller._is_mix_loaded


def test_a_dead_mixer_process_restarts_with_the_current_state(killable_player, qtbot):
    controller, hosts = killable_player.controller, killable_player.hosts
    controller.set_track_volume_percent("bass", 40)
    controller.set_track_muted("vocals", True)
    controller.set_track_solo("guitar", True)
    controller.set_speed_percent(80)
    controller.resume()
    with qtbot.waitSignal(controller.track_mixer.position_reported, timeout=3000):
        pass
    state_before = controller.mix_state()
    hosts.kill_last()
    qtbot.waitUntil(lambda: len(hosts.app_ends) == 2, timeout=5000)
    qtbot.waitUntil(lambda: controller._is_mix_loaded and controller.is_mix_sounding, timeout=10000)
    assert controller.mix_state() == state_before
    assert controller.independent_speed_percent == 80
    with qtbot.waitSignal(controller.track_mixer.position_reported, timeout=3000):
        pass
    assert controller.player.mute is True


def test_a_mixer_that_keeps_dying_is_given_up_and_the_interface_says_so(killable_player, qtbot):
    controller, hosts = killable_player.controller, killable_player.hosts
    controller.set_track_volume_percent("bass", 40)
    messages = []
    controller.error_occurred.connect(messages.append)
    for attempt in range(1, 4):
        hosts.kill_last()
        qtbot.waitUntil(lambda: len(hosts.app_ends) == attempt + 1, timeout=5000)
        qtbot.waitUntil(lambda: controller._is_mix_loaded, timeout=10000)
    assert not messages
    hosts.kill_last()
    qtbot.waitUntil(lambda: bool(messages), timeout=5000)
    assert "mixer stopped" in messages[0]
    assert not controller.is_mix_sounding and not controller._is_mix_loaded
    assert controller.player.mute is False


def test_a_pan_is_one_undo_step_goes_into_the_proxy_key_and_is_saved(mix_player, qtbot):
    controller = mix_player.controller
    key_centered = controller.current_proxy_key()
    for pan in (20, 50, -40):
        controller.set_track_pan_percent("bass", pan)
    assert controller.mix_state().tracks["bass"].pan_percent == -40
    assert controller.is_mix_sounding and controller.current_proxy_key() != key_centered
    qtbot.waitUntil(lambda: load_mix_state(mix_player.paths).tracks.get("bass") == TrackSettings(pan_percent=-40),
                    timeout=3000)
    assert controller.undo_mix() and "bass" not in controller.mix_state().tracks
    assert controller.current_proxy_key() == key_centered


def test_the_stereo_levels_and_the_master_arrive_while_a_mix_plays(mix_player, qtbot):
    controller = mix_player.controller
    stereo, masters = [], []
    controller.track_stereo_levels_changed.connect(stereo.append)
    controller.master_levels_changed.connect(masters.append)
    controller.set_track_pan_percent("bass", 100)
    controller.toggle_pause()
    qtbot.waitUntil(lambda: any(pair[0] > 0 or pair[1] > 0 for levels in stereo for pair in levels.values()),
                    timeout=8000)
    assert any(left > 0 or right > 0 for left, right in masters)
    qtbot.waitUntil(lambda: stereo[-1]["bass"][0] < 1e-3 < stereo[-1]["bass"][1], timeout=5000)
