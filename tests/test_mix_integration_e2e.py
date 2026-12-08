"""Mezclador de punta a punta (F5c): la ventana principal con el reproductor real (mpv con ao=null) y el mezclador en su
proceso con la salida nula (conftest.py), sobre una obra de banda con pistas sintéticas y su video.

Cada paso se hace con clics reales y verifica tres cosas: el estado del mezclador en el reproductor, que obra.json lo
guardó igual y que al volver a abrir la obra se restaura idéntico. También que los vúmetros reciben niveles mientras
suena la mezcla y que Optimizar corre como trabajo real (zapada-studio mix-proxy) visible en el panel de trabajos."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from mix_work import make_mix_work
from PySide6.QtCore import QSettings
from test_mix_ui_e2e import click, drag_slider, mixer_controls, right_click

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.work import work_loader
from zapada.audio.mix_proxy import STAGE_ID as MIX_PROXY_STAGE
from zapada.audio.mix_state import MixPreset, MixState, PartMode, TrackSettings, load_mix_state
from zapada.works import work
from zapada.works.work import WorkPaths

WORK_ID = "banda"
SECONDS = 20.0
# Las 14 pistas de una obra de banda refinada (F5), cada una con su tono para que suene y mida nivel.
TONES = {name: 110.0 + 40.0 * index for index, name in enumerate(
    ("vocals", "lead_vocals", "backing_vocals", "drums", "kick", "snare", "toms", "hi_hat", "ride", "crash", "bass",
     "guitar", "piano", "other"))}
DRUM_PIECES = ("kick", "snare", "toms", "hi_hat", "ride", "crash")
SAVE_TIMEOUT_MS = 3000
OPTIMIZE_TIMEOUT_MS = 120000


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


@pytest.fixture
def band_work(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    return make_mix_work(tmp_path / "banda", seconds=SECONDS, tones=TONES, work_id=WORK_ID, with_video=True).root


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    yield window
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


def open_band_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(window.work_view.controller.is_mix_loaded, timeout=15000)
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
    """obra.json termina guardando exactamente el estado del reproductor."""
    state = controller(window).mix_state()
    qtbot.waitUntil(lambda: load_mix_state(WorkPaths(root)) == state, timeout=SAVE_TIMEOUT_MS)
    return state


def assert_restored(qtbot, window, root: Path, state: MixState) -> None:
    """Al volver a abrir la obra, el reproductor y la interfaz arrancan con el mismo estado."""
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

    # Volumen: pasa a la mezcla en vivo y los vúmetros reciben niveles, también la madre (por sus hijas).
    drag_slider(controls(window, "guitar").volume.slider, 40)
    volume = controller(window).mix_state().tracks["guitar"].volume_percent
    assert abs(volume - 40) <= 2 and not controller(window).is_original_active()
    qtbot.waitUntil(lambda: controller(window).is_mix_sounding, timeout=5000)
    wait_for_levels(qtbot, window, ("guitar", "bass", "drums", "vocals"))
    assert_saved(qtbot, window, root)

    # M y S de una pista y de una madre; las familias abiertas también se guardan.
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

    # Los 3 presets, con la parte elegida en el panel de Yo toco.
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

    # Yo toco con la parte elegida: silenciada, guía y nivel de guía.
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

    # Optimizar: el trabajo real corre en la cola, se ve en el panel de trabajos y al terminar suena el proxy.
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
