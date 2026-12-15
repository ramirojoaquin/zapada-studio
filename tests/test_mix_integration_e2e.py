"""Mixer end to end: the main window with the real player (mpv with ao=null) and the mixer in its
process with the null output (conftest.py), over a band work with synthetic tracks and its video.

Each step is done with real clicks and checks three things: the mixer state in the player, that work.json saved it
the same and that on reopening the work it is restored identical. Also that the meters receive levels while
the mix sounds and that Optimize runs as a real job (zapada-studio mix-proxy) visible in the jobs panel."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from mix_work import make_mix_work
from PySide6.QtCore import QSettings
from test_mix_ui_e2e import click, drag_slider, mixer_controls, right_click

from zapada.app import main_window
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.audio.mix_state import MixPreset, MixState, PartMode, TrackSettings, load_mix_state
from zapada.works import work
from zapada.works.stages import MIX_PROXY_STAGE
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

WORK_ID = "band"
SECONDS = 20.0
# The 14 tracks of a band work with every track split, each with its tone so that it sounds and measures level.
TONES = {name: 110.0 + 40.0 * index for index, name in enumerate(
    ("vocals", "lead_vocals", "backing_vocals", "drums", "kick", "snare", "toms", "hi_hat", "ride", "crash", "bass",
     "guitar", "piano", "other"))}
DRUM_PIECES = ("kick", "snare", "toms", "hi_hat", "ride", "crash")
SAVE_TIMEOUT_MS = 3000
OPTIMIZE_TIMEOUT_MS = 120000


@pytest.fixture
def band_work(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    return make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id=WORK_ID, with_video=True).root


def cancel_jobs(qtbot, window) -> None:
    for job in list(window.queue.jobs):
        window.queue.cancel(job)
    qtbot.waitUntil(lambda: not window.queue.running_jobs(), timeout=10000)


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    # pytest-qt closes the window before this fixture's teardown: the jobs still running (the spectrograms a curation
    # change queues) are cancelled first, or closing would block on the question whether to quit.
    qtbot.addWidget(window, before_close_func=lambda window: cancel_jobs(qtbot, window))
    window.resize(1600, 1000)
    window.show()
    yield window
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


def open_band_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(lambda: window.work_view.controller._is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: window.work_view.controller.clock.duration > SECONDS - 1, timeout=15000)


def reopen(qtbot, window, root: Path) -> None:
    window.show_library()
    open_band_work(qtbot, window, root)


def controller(window):
    return window.work_view.controller


def mix(window):
    return window.work_view.mix


def rows(window):
    return window.work_view.mix.panel.rows


def controls(window, track: str):
    return mixer_controls(window, track)


def open_tracks_panel(window) -> None:
    sidebar = window.work_view.sidebar
    if sidebar.current_page() != "tracks" or sidebar.is_collapsed():
        click(sidebar._buttons["tracks"])
    assert sidebar.current_page() == "tracks" and not sidebar.is_collapsed()


def assert_saved(qtbot, window, root: Path) -> MixState:
    """work.json ends up saving exactly the state of the player."""
    state = controller(window).mix_state()
    qtbot.waitUntil(lambda: load_mix_state(WorkPaths(root)) == state, timeout=SAVE_TIMEOUT_MS)
    return state


def assert_restored(qtbot, window, root: Path, state: MixState) -> None:
    """On reopening the work, the player and the interface start with the same state."""
    reopen(qtbot, window, root)
    assert controller(window).mix_state() == state
    open_tracks_panel(window)
    for name, settings in state.tracks.items():
        assert controls(window, name).mute_button.isChecked() == settings.is_muted
        assert controls(window, name).solo_button.isChecked() == settings.is_soloed
        assert controls(window, name).volume.slider.value() == settings.volume_percent
    assert mix(window).control.switch.isChecked() == state.is_your_part_enabled


def play(qtbot, window) -> None:
    click(window.work_view.transport.play_button)
    qtbot.waitUntil(lambda: controller(window).clock.is_playing, timeout=5000)


def wait_for_levels(qtbot, window, names: tuple[str, ...]) -> None:
    qtbot.waitUntil(lambda: all(controls(window, name).volume.meter.level > 0 for name in names), timeout=5000)


def test_the_whole_mixer_works_on_the_real_player_and_survives_reopening(qtbot, window, band_work):
    root = band_work
    open_band_work(qtbot, window, root)
    assert mix(window).player is controller(window)
    assert controller(window).mix_state() == MixState()
    assert controller(window).is_original_active()
    open_tracks_panel(window)
    assert set(rows(window)) == set(TONES)
    lanes = window.work_view.multitrack.lanes
    assert mix(window).chips.tracks_chip.text() == f"{len(lanes)} tracks" and len(lanes) > 1
    play(qtbot, window)

    # Volume: it reaches the live mix and the meters receive levels, also the parent (through its children).
    drag_slider(controls(window, "guitar").volume.slider, 40)
    volume = controller(window).mix_state().tracks["guitar"].volume_percent
    assert abs(volume - 40) <= 2 and not controller(window).is_original_active()
    qtbot.waitUntil(lambda: controller(window).is_mix_sounding, timeout=5000)
    wait_for_levels(qtbot, window, ("guitar", "bass", "drums", "vocals"))
    assert_saved(qtbot, window, root)

    # M and S of a track and of a parent; the open families are also saved.
    for name in ("drums", "vocals"):
        click(rows(window)[name].expand_button)
    click(controls(window, "guitar").mute_button)
    assert controller(window).mix_state().tracks["guitar"].is_muted
    click(controls(window, "drums").mute_button)
    assert controller(window).mix_state().tracks["drums"].is_muted
    assert all(rows(window)[piece].mute_button.isChecked() for piece in DRUM_PIECES)
    state = assert_saved(qtbot, window, root)
    assert sorted(state.expanded) == ["drums", "vocals"]
    click(controls(window, "drums").mute_button)
    click(controls(window, "guitar").mute_button)
    click(controls(window, "bass").solo_button)
    assert controller(window).mix_state().tracks["bass"].is_soloed
    click(controls(window, "drums").solo_button)
    assert controller(window).mix_state().tracks["drums"].is_soloed
    wait_for_levels(qtbot, window, ("bass", "drums"))
    state = assert_saved(qtbot, window, root)
    assert_restored(qtbot, window, root, state)
    right_click(controls(window, "bass").solo_button)
    right_click(controls(window, "drums").solo_button)
    assert not any(settings.is_soloed for settings in controller(window).mix_state().tracks.values())

    # The 3 presets, with the part chosen in the Play along panel.
    popover = mix(window).popover
    click(mix(window).control.part_button)
    click(popover.option("track:bass"))
    popover.hide()
    presets = mix(window).panel.presets
    click(presets.button(MixPreset.ONLY_MY_PART))
    assert controller(window).mix_state().tracks == {"bass": TrackSettings(is_soloed=True)}
    assert_saved(qtbot, window, root)
    click(presets.button(MixPreset.WITHOUT_MY_PART))
    state = controller(window).mix_state()
    assert state.is_your_part_enabled and state.your_part.track == "bass" and state.your_part.mode == PartMode.MUTED
    assert mix(window).control.switch.isChecked()
    assert_saved(qtbot, window, root)
    click(presets.button(MixPreset.ALL))
    state = controller(window).mix_state()
    assert not state.is_your_part_enabled and state.tracks == {} and controller(window).is_original_active()
    assert_restored(qtbot, window, root, assert_saved(qtbot, window, root))

    # Play along with the part chosen: muted, guide and guide level.
    click(mix(window).control.switch)
    state = controller(window).mix_state()
    assert state.is_your_part_enabled and state.your_part.mode == PartMode.MUTED
    assert rows(window)["bass"].detail_label.text() == "Muted: you play it"
    assert_saved(qtbot, window, root)
    click(mix(window).control.part_button)
    click(popover.mode.button(PartMode.GUIDE))
    assert controller(window).mix_state().your_part.mode == PartMode.GUIDE
    drag_slider(popover.guide_slider, 35)
    assert abs(controller(window).mix_state().your_part.guide_percent - 35) <= 2
    assert_saved(qtbot, window, root)
    right_click(popover.guide_slider)
    assert controller(window).mix_state().your_part.guide_percent == 20
    drag_slider(popover.guide_slider, 30)
    popover.hide()
    state = assert_saved(qtbot, window, root)
    assert mix(window).control.part_button.text() == f"Bass: guide {state.your_part.guide_percent} %"
    assert_restored(qtbot, window, root, state)
    assert mix(window).control.part_button.text() == f"Bass: guide {state.your_part.guide_percent} %"

    # Optimize: the real job runs in the queue, shows in the jobs panel and when it finishes the proxy sounds.
    play(qtbot, window)
    wait_for_levels(qtbot, window, ("guitar",))
    optimize_button = mix(window).panel.optimize_button
    with qtbot.waitSignal(controller(window).optimize_ready, timeout=OPTIMIZE_TIMEOUT_MS):
        click(optimize_button)
        assert optimize_button.text() == "Optimizing..."
        job = window.queue.active_job(root, MIX_PROXY_STAGE)
        assert job is not None and job.label == "Optimize the mix"
        window.jobs_dock.show()
        row = window.jobs_panel.pipeline_view.rows[MIX_PROXY_STAGE]
        assert row.isVisible() and row.label.text() == "Optimize the mix" and row.action.text() == "Cancel"
    assert job.status == JobStatus.DONE, job.error
    assert controller(window).is_optimized() and optimize_button.text() == "Optimized"
    assert row.status.text().startswith("Done") and not row.action.isVisible()
    assert work.mix_proxy_path(root, WORK_ID, controller(window).current_proxy_key()).is_file()
    assert_restored(qtbot, window, root, assert_saved(qtbot, window, root))


def test_an_unreadable_saved_mix_says_why_and_starts_with_everything_sounding(qtbot, window, band_work):
    paths = WorkPaths(band_work)
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    document["mix"] = {"tracks": "not a mix"}
    paths.work_file.write_text(json.dumps(document), encoding="utf-8")
    with qtbot.waitSignal(window.work_view.message_posted, timeout=15000,
                          check_params_cb=lambda text: "track mix of this work is invalid" in text):
        open_band_work(qtbot, window, band_work)
    assert controller(window).mix_state() == MixState() and controller(window).is_original_active()
    assert not mix(window).control.switch.isChecked()
    assert mix(window).panel.presets.current() == MixPreset.ALL
