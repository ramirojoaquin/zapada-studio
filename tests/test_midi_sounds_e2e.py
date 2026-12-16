"""The MIDI sound of a track on demand, with real clicks over the real window: switching one track to MIDI renders only
that track while its row shows the progress and it keeps its recording, and the "Change sound" menu of the row sets
the sound the MIDI of the track uses (saved in the work's mix)."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from mix_work import make_mix_work
from PySide6.QtCore import QSettings
from test_mix_integration_e2e import TONES, click, open_tracks_panel, play
from test_part_audio import write_notes

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.work import work_loader
from zapada.audio import part_audio
from zapada.audio.mix_state import load_mix_state, part_term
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
def band_with_two_parts(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id="band-sounds", with_video=True)
    write_notes(paths, "bass", [40, 43, 45, 47, 48, 50])
    write_notes(paths, "guitar", [52, 55, 57, 59, 60, 62])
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


def track_row(window, track: str):
    return window.work_view.mix.panel.rows[track]


def test_switching_one_track_to_midi_renders_only_that_track_and_shows_its_progress(
        qtbot, window, band_with_two_parts):
    open_band_work(qtbot, window, band_with_two_parts)
    controller = window.work_view.controller
    open_tracks_panel(window)
    play(qtbot, window)
    bass_row, guitar_row = track_row(window, "bass"), track_row(window, "guitar")
    assert not bass_row.loading_bar.isVisibleTo(bass_row)

    click(bass_row.source_button)
    assert bass_row.loading_bar.isVisibleTo(bass_row) and bass_row.loading_label.text() == "Loading the MIDI sound..."
    assert not guitar_row.loading_bar.isVisibleTo(guitar_row)
    # While it loads the track keeps its recording and the transport goes on.
    assert part_term("bass") not in controller._mixer_gains()
    assert controller.is_mix_sounding

    qtbot.waitUntil(lambda: controller.part_render_tracks() == ("bass",), timeout=RENDER_TIMEOUT_MS)
    qtbot.waitUntil(lambda: not bass_row.loading_bar.isVisibleTo(bass_row), timeout=RENDER_TIMEOUT_MS)
    assert set(part_audio.current_renders(band_with_two_parts)) == {"bass"}
    qtbot.waitUntil(lambda: part_term("bass") in controller._mixer_gains(), timeout=10000)
    assert controller.is_mix_sounding


def test_change_sound_menu_sets_the_sound_of_the_track_and_renders_it_again(qtbot, window, band_with_two_parts):
    open_band_work(qtbot, window, band_with_two_parts)
    controller = window.work_view.controller
    panel = window.work_view.mix.panel
    open_tracks_panel(window)
    row = track_row(window, "bass")
    assert not row.sound_button.isVisibleTo(row)
    click(row.source_button)
    qtbot.waitUntil(lambda: controller.part_render_tracks() == ("bass",), timeout=RENDER_TIMEOUT_MS)
    first_render = controller._part_renders["bass"]
    assert row.sound_button.isVisibleTo(row)

    click(row.sound_button)
    menu = panel.sound_menu
    qtbot.waitUntil(menu.isVisible, timeout=3000)
    names = [action.text() for action in menu.actions() if not action.isSeparator()]
    assert names[0] == "Its own sound" and "Ukulele" in names
    assert [action.text() for action in menu.actions() if action.isChecked()] == ["Its own sound"]
    ukulele = next(action for action in menu.actions() if action.text() == "Ukulele")
    click(menu, menu.actionGeometry(ukulele).center())

    assert controller.track_sound("bass") == "ukulele"
    assert load_mix_state(WorkPaths(band_with_two_parts)).tracks["bass"].sound == "ukulele"
    assert row.loading_bar.isVisibleTo(row)
    qtbot.waitUntil(lambda: controller._part_renders.get("bass") not in (None, first_render),
                    timeout=RENDER_TIMEOUT_MS)
    qtbot.waitUntil(lambda: not row.loading_bar.isVisibleTo(row), timeout=RENDER_TIMEOUT_MS)

    click(row.sound_button)
    qtbot.waitUntil(panel.sound_menu.isVisible, timeout=3000)
    assert [action.text() for action in panel.sound_menu.actions() if action.isChecked()] == ["Ukulele"]
    panel.sound_menu.hide()


def test_the_viewer_bar_says_what_plays_and_its_midi_sound_sits_next_to_it(qtbot, window, band_with_two_parts):
    """The header of a viewer reads the same for every part: the part, the viewer and what plays (Recording or MIDI).
    Choosing MIDI there switches the track (as its mixer row does) and shows the sound chip next to it, which opens the
    same Change sound menu as the mixer."""
    open_band_work(qtbot, window, band_with_two_parts)
    view, controller = window.work_view, window.work_view.controller
    assert view.stage_slots.show_part_in_its_viewer("bass")
    viewer = view.stage.slots[0].viewer
    bar = view.stage.panes[viewer].bar
    qtbot.waitUntil(lambda: bar.source_control.current() == "original", timeout=5000)
    assert bar.part_button.text() and bar.viewer_button.text() and bar.plays_label.text() == "plays"
    assert bar.sound_button.isHidden()

    click(bar.source_control.button("midi"))
    assert "bass" in controller.midi_source_tracks()
    qtbot.waitUntil(lambda: not bar.sound_button.isHidden(), timeout=5000)
    assert bar.source_control.current() == "midi" and bar.sound_button.text() == "4-string bass"
    open_tracks_panel(window)
    assert track_row(window, "bass").source_button.isChecked()
    # The Tracks panel says what plays with the same words, before the MIDI of the bass is ready too.
    assert view.mix.panel.source_label.text().startswith("1 track plays as MIDI; the rest play their recording.")

    click(bar.sound_button)
    menu = view.part_sound_menu
    qtbot.waitUntil(menu.isVisible, timeout=3000)
    ukulele = next(action for action in menu.actions() if action.text() == "Ukulele")
    click(menu, menu.actionGeometry(ukulele).center())
    assert controller.track_sound("bass") == "ukulele"
    qtbot.waitUntil(lambda: bar.sound_button.text() == "Ukulele", timeout=5000)

    click(bar.source_control.button("original"))
    assert "bass" not in controller.midi_source_tracks()
    qtbot.waitUntil(bar.sound_button.isHidden, timeout=5000)
    assert view.mix.panel.source_label.text().startswith("Every track plays its recording.")
