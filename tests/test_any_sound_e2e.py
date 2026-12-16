"""Change sound with a sound of any family, with real clicks over the real window: a vocal track plays with the
piano from the Keyboards submenu of its row and of its mixer strip (saved in the work's mix, rendered with the
piano and undone), and a drum track only offers percussion kits."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from mix_work import make_mix_work
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu
from test_mix_integration_e2e import TONES, click, open_tracks_panel
from test_part_audio import write_notes

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.track_visuals import family_label
from zapada.app.work import work_loader
from zapada.audio import part_audio
from zapada.audio.instrument_sounds import instrument_sound
from zapada.audio.mix_state import load_mix_state
from zapada.audio.soundfont import find_soundfont_file
from zapada.works.work import WorkPaths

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
def work_with_vocals_and_drums(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id="any-sound", with_video=True)
    write_notes(paths, "backing_vocals", [60, 62, 64, 65, 67, 69])
    write_notes(paths, "drums", [36, 38, 42, 38, 36, 42])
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


def open_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(lambda: window.work_view.controller._is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: window.work_view.controller.clock.duration > SECONDS - 1, timeout=15000)


def action_named(menu: QMenu, text: str) -> QAction:
    return next(action for action in menu.actions() if action.text() == text)


def submenu_named(menu: QMenu, family: str) -> QMenu:
    submenu = action_named(menu, family_label(family)).menu()
    assert submenu is not None
    return submenu


def pick_piano_from_keyboards(qtbot, menu: QMenu) -> None:
    """Real clicks: opens the Keyboards submenu on its entry and clicks Piano in it."""
    qtbot.waitUntil(menu.isVisible, timeout=3000)
    keyboards = action_named(menu, family_label("keyboard"))
    QTest.mouseMove(menu, menu.actionGeometry(keyboards).center())
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     menu.actionGeometry(keyboards).center())
    submenu = keyboards.menu()
    qtbot.waitUntil(submenu.isVisible, timeout=3000)
    piano = action_named(submenu, instrument_name("piano"))
    QTest.mouseClick(submenu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     submenu.actionGeometry(piano).center())
    qtbot.waitUntil(lambda: not menu.isVisible(), timeout=3000)


def test_a_vocal_track_plays_with_the_piano_from_its_row_and_undo_gives_its_own_sound_back(
        qtbot, window, work_with_vocals_and_drums):
    root = work_with_vocals_and_drums
    open_work(qtbot, window, root)
    controller, panel = window.work_view.controller, window.work_view.mix.panel
    open_tracks_panel(window)
    click(panel.rows["vocals"].expand_button)
    row = panel.rows["backing_vocals"]
    click(row.source_button)
    qtbot.waitUntil(lambda: row.sound_button.isVisibleTo(row), timeout=5000)
    qtbot.waitUntil(lambda: "backing_vocals" in controller._part_renders, timeout=RENDER_TIMEOUT_MS)
    first_render = controller._part_renders["backing_vocals"]

    click(row.sound_button)
    menu = panel.sound_menu
    qtbot.waitUntil(menu.isVisible, timeout=3000)
    own = [action.text() for action in menu.actions() if not action.isSeparator() and action.menu() is None]
    assert own[0] == "Its own sound" and "Choir" in own and "Piano" not in own
    families = [action.menu().objectName() for action in menu.actions() if action.menu() is not None]
    assert families[0] == "TrackSoundMenu-keyboard" and "TrackSoundMenu-voice" not in families
    pick_piano_from_keyboards(qtbot, menu)

    assert controller.track_sound("backing_vocals") == "piano"
    assert load_mix_state(WorkPaths(root)).tracks["backing_vocals"].sound == "piano"
    qtbot.waitUntil(lambda: controller._part_renders.get("backing_vocals") not in (None, first_render),
                    timeout=RENDER_TIMEOUT_MS)
    part = next(part for part in part_audio.list_note_parts(root) if part.track == "backing_vocals")
    assert part.sound_id == "piano"
    assert part_audio.resolve_part_sound(part).sound == instrument_sound("piano")
    qtbot.waitUntil(lambda: not row.loading_bar.isVisibleTo(row), timeout=RENDER_TIMEOUT_MS)

    click(row.sound_button)
    qtbot.waitUntil(panel.sound_menu.isVisible, timeout=3000)
    keyboards = submenu_named(panel.sound_menu, "keyboard")
    assert [action.text() for action in keyboards.actions() if action.isChecked()] == ["Piano"]
    assert not any(action.isChecked() for action in panel.sound_menu.actions())
    panel.sound_menu.hide()

    window.work_view.undo()
    qtbot.waitUntil(lambda: controller.track_sound("backing_vocals") == "", timeout=5000)
    qtbot.waitUntil(lambda: load_mix_state(WorkPaths(root)).tracks["backing_vocals"].sound == "", timeout=5000)
    part = next(part for part in part_audio.list_note_parts(root) if part.track == "backing_vocals")
    assert part.sound_id == ""


def test_a_drum_track_menu_has_only_percussion_kits_and_no_melodic_submenu(qtbot, window, work_with_vocals_and_drums):
    open_work(qtbot, window, work_with_vocals_and_drums)
    panel = window.work_view.mix.panel
    open_tracks_panel(window)
    row = panel.rows["drums"]
    click(row.source_button)
    qtbot.waitUntil(lambda: row.sound_button.isVisibleTo(row), timeout=RENDER_TIMEOUT_MS)
    click(row.sound_button)
    menu = panel.sound_menu
    qtbot.waitUntil(menu.isVisible, timeout=3000)
    assert not [action for action in menu.actions() if action.menu() is not None]
    names = [action.text() for action in menu.actions() if not action.isSeparator()]
    assert names[0] == "Its own sound" and instrument_name("congas") in names
    assert instrument_name("piano") not in names and instrument_name("marimba") not in names
    menu.hide()


def test_a_vocal_strip_of_the_mixer_picks_the_piano_from_the_keyboards_submenu(
        qtbot, window, work_with_vocals_and_drums):
    open_work(qtbot, window, work_with_vocals_and_drums)
    controller = window.work_view.controller
    open_tracks_panel(window)
    click(window.work_view.mix.panel.rows["vocals"].expand_button)
    click(window.work_view.mix.panel.rows["backing_vocals"].source_button)
    qtbot.waitUntil(lambda: "backing_vocals" in controller.part_render_tracks(), timeout=RENDER_TIMEOUT_MS)
    click(window.work_view.multitrack.view.mixer_chip)
    dock = window.work_view.multitrack.dock
    qtbot.waitUntil(dock.isVisible, timeout=3000)
    QApplication.processEvents()
    strip = dock.strips["backing_vocals"]
    qtbot.waitUntil(lambda: strip.sound_button.isVisibleTo(strip), timeout=5000)
    click(strip.sound_button)
    pick_piano_from_keyboards(qtbot, dock.sound_menu)
    assert controller.track_sound("backing_vocals") == "piano"
    assert strip.sound_button.text().startswith("Piano")

    drum_strip = dock.strips["drums"]
    click(window.work_view.mix.panel.rows["drums"].source_button)
    qtbot.waitUntil(lambda: drum_strip.sound_button.isVisibleTo(drum_strip), timeout=RENDER_TIMEOUT_MS)
    click(drum_strip.sound_button)
    qtbot.waitUntil(dock.sound_menu.isVisible, timeout=3000)
    assert not [action for action in dock.sound_menu.actions() if action.menu() is not None]
    dock.sound_menu.hide()
