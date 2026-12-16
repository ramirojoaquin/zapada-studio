"""MIDI audio of each part end to end: the main window with the real player (mpv with ao=null) and the
mixer with the null output (conftest.py, ZAPADA_AUDIO_DEVICE=null) on a band work where the bass already has
notes. With real clicks it switches to MIDI, `zapada-studio render-parts` renders the bass with FluidSynth in the
background and
the bass S leaves only its render sounding in the mixer."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from mix_work import make_mix_work
from PySide6.QtCore import QSettings
from test_mix_integration_e2e import TONES, click, controls, open_tracks_panel, play
from test_part_audio import write_notes

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.player.listening import ListeningMode
from zapada.app.settings import AppSettings
from zapada.app.work import work_loader
from zapada.audio import part_audio
from zapada.audio.mix_state import ORIGINAL_SOURCE, part_term
from zapada.audio.soundfont import find_soundfont_file

SECONDS = 6.0
RENDER_TIMEOUT_MS = 60000
pytestmark = pytest.mark.skipif(find_soundfont_file() is None or not shutil.which("fluidsynth") is not None,
                                reason="no FluidSynth or General MIDI soundfont")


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
def band_with_bass_notes(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id="band-midi", with_video=True)
    write_notes(paths, "bass", [40, 43, 45, 47, 48, 50])
    return paths.root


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
    qtbot.waitUntil(lambda: window.work_view.controller._is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: window.work_view.controller.clock.duration > SECONDS - 1, timeout=15000)


def choose_listening(qtbot, transport, mode: ListeningMode) -> None:
    """Chooses what is heard with real clicks: in a narrow bar the options are a single button with a menu."""
    listening = transport.listening
    if listening.dropdown.isVisible():
        click(listening.dropdown)
        menu = listening.dropdown_menu
        qtbot.waitUntil(menu.isVisible, timeout=3000)
        click(menu, menu.actionGeometry(listening._menu_actions[mode.value]).center())
    else:
        click(listening.button(mode.value))


def test_midi_renders_the_bass_part_and_its_solo_plays_only_its_render(qtbot, window, band_with_bass_notes):
    open_band_work(qtbot, window, band_with_bass_notes)
    view = window.work_view
    controller = view.controller
    assert controller.part_render_tracks() == ()
    choose_listening(qtbot, view.transport, ListeningMode.TRANSCRIPTION)
    qtbot.waitUntil(lambda: controller.part_render_tracks() == ("bass",), timeout=RENDER_TIMEOUT_MS)
    qtbot.waitUntil(lambda: controller.listening_mode == ListeningMode.TRANSCRIPTION, timeout=RENDER_TIMEOUT_MS)
    renders = part_audio.current_renders(band_with_bass_notes)
    assert set(renders) == {"bass"} and renders["bass"].parent.name == part_audio.RENDERS_DIR_NAME
    qtbot.waitUntil(lambda: controller._sent_part_renders == renders, timeout=10000)
    assert controller.is_part_midi_wanted() and controller.is_mix_sounding
    assert view.mix.panel.source_label.text().startswith("Every track plays as MIDI.")

    open_tracks_panel(window)
    click(controls(window, "bass").solo_button)
    assert controller.mix_state().tracks["bass"].is_soloed
    gains = controller._mixer_gains()
    assert gains[part_term("bass")] == 1.0
    assert all(gain == 0.0 for name, gain in gains.items() if name != part_term("bass"))
    play(qtbot, window)
    qtbot.waitUntil(lambda: controls(window, "bass").volume.meter.level > 0, timeout=10000)
    assert controls(window, "guitar").volume.meter.level == 0

    click(controls(window, "guitar").solo_button)
    assert controller._mixer_gains()[part_term("bass")] == 1.0
    click(controls(window, "bass").solo_button)
    assert controller._mixer_gains()[part_term("bass")] == 0.0
    click(controls(window, "guitar").solo_button)
    assert controller._mixer_gains()[part_term("bass")] == 1.0
    choose_listening(qtbot, view.transport, ListeningMode.ORIGINAL)
    assert not controller.is_part_midi_wanted() and controller._mixer_gains()[part_term("bass")] == 0.0
    gains = controller._mixer_gains()
    assert gains[ORIGINAL_SOURCE] == 1.0 and gains["bass"] == 0.0
    assert view.mix.panel.source_label.text().startswith("Every track plays its recording.")
