"""Las líneas de una sección con clics reales sobre la ventana entera: Pistones apila una fila por línea con la
sección y lee 1 sola al elegir la línea en el menú Parte, el visor de voz pinta cada línea con su tono, y en el panel
Pistas cada línea tiene M, S y volumen bajo su sección y se puede elegir en Yo toco.

Usa la ventana y los clics de test_stage_e2e y test_mix_ui_e2e (reproductor doble, sin audio ni modelos)."""
from __future__ import annotations

import functools
from pathlib import Path

import numpy as np
import pytest
import soundfile
import test_stage_e2e
from mix_player_double import FakeMixPlayer
from PySide6.QtCore import QSettings
from test_section_split import SAMPLE_RATE, tone, two_voices
from test_stage_e2e import (
    bar,
    click,
    click_in_popup,
    click_menu_action,
    make_band_work,
    open_part_menu,
    open_work_in_part,
)

from zapada.app import main_window
from zapada.app.settings import AppSettings
from zapada.app.work.view_state import StageSlot
from zapada.app.work.work_view import WorkView
from zapada.transcription.section_split import split_section
from zapada.transcription.track_notes import record_track, track_notes_file, write_track_notes
from zapada.works.work import WorkPaths

# Las fixtures de test_stage_e2e (la ventana y el inglés automático), que pytest encuentra por nombre en el módulo.
english = test_stage_e2e.english
process_pool = test_stage_e2e.process_pool
window = test_stage_e2e.window

SECTION = "other"
LINES = {"other~1": SECTION, "other~2": SECTION}


def make_trumpets_work(root: Path) -> Path:
    """La obra sintética de banda con `other` transcripta como trompeta a 2 voces y ya partida en sus 2 líneas."""
    make_band_work(root)
    paths = WorkPaths(root)
    audio = tone(72, 4.0) + tone(64, 4.0)
    soundfile.write(paths.stems_dir / "trumpets.flac", np.stack([audio, audio], axis=1), SAMPLE_RATE)
    write_track_notes(track_notes_file(paths, SECTION), "track-other", two_voices(), None)
    record_track(paths, SECTION, {"source": "track-other", "instrument": "trumpet-bb", "engine": "basic-pitch",
                                  "origin": {"kind": "stem", "files": ["Transcripcion/stems/trumpets.flac"]}})
    assert split_section(paths, SECTION) == 2
    return root


def choose_viewer(qtbot, window, current: str, viewer: str) -> None:
    click(bar(window, current).viewer_button)
    menu = window.work_view.stage_slots.viewer_menu
    click_menu_action(qtbot, menu, menu.action_for(viewer))


def test_pistones_apila_las_lineas_de_la_seccion_y_lee_una_sola_desde_el_menu_parte(qtbot, window, tmp_path):
    root = make_trumpets_work(tmp_path / "banda")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    menu = open_part_menu(qtbot, window, "piano")
    assert {"other~1", "other~2"} <= set(menu.rows)
    click_in_popup(menu.rows[SECTION])
    choose_viewer(qtbot, window, "piano", "valves")
    assert stage.slots == (StageSlot("valves", SECTION),)
    canvas = view.fingering.canvases["valves"]
    # Las filas aparecen antes que sus líneas de digitación (se calculan aparte): se espera a las dos cosas.
    qtbot.waitUntil(lambda: len(canvas.rows) == 2 and all(len(row.line) == 8 for row in canvas.rows), timeout=15000)
    first, second = canvas.rows
    assert first.name.endswith(" 1") and second.name.endswith(" 2")
    assert first.line.steps[0].shown > second.line.steps[0].shown
    lane = canvas.layout()[1][1]
    with qtbot.waitSignal(canvas.seek_requested, timeout=2000):
        click(canvas, lane.center().toPoint())

    menu = open_part_menu(qtbot, window, "valves")
    click_in_popup(menu.rows["other~2"])
    assert stage.slots == (StageSlot("valves", "other~2"),)
    qtbot.waitUntil(lambda: not canvas.rows and len(view.fingering.line("valves")) == 8, timeout=15000)
    assert view.fingering.context("valves").instrument.id == "trumpet-bb"
    assert canvas.panel_state(0.2)[0] is not None


def test_el_visor_de_voz_pinta_cada_linea_de_la_seccion(qtbot, window, tmp_path):
    root = make_trumpets_work(tmp_path / "banda")
    open_work_in_part(qtbot, window, root)
    menu = open_part_menu(qtbot, window, "piano")
    click_in_popup(menu.rows[SECTION])
    choose_viewer(qtbot, window, "piano", "voice")
    songs = window.work_view.song_viewers
    qtbot.waitUntil(lambda: set(songs.voice_notes.lines.tolist()) == {1, 2}, timeout=15000)
    high = songs.voice_notes.pitches[songs.voice_notes.lines == 1]
    low = songs.voice_notes.pitches[songs.voice_notes.lines == 2]
    assert high.min() > low.max()


@pytest.fixture
def mix_window(qtbot, tmp_path, monkeypatch):
    def player_with_lines(parent):
        player = FakeMixPlayer(parent)
        player.lines = dict(LINES)
        return player

    monkeypatch.setattr(main_window, "WorkView", functools.partial(WorkView, mix_player_factory=player_with_lines))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    yield window
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


def test_cada_linea_tiene_su_fila_en_pistas_y_se_elige_en_yo_toco(qtbot, mix_window, tmp_path):
    root = make_trumpets_work(tmp_path / "banda")
    mix_window.open_work(root)
    qtbot.waitUntil(lambda: not mix_window.work_view.sources_task.is_running, timeout=15000)
    view = mix_window.work_view
    rail_button = view.sidebar._buttons["tracks"]
    if view.sidebar.current_page() != "tracks" or view.sidebar.is_collapsed():
        click(rail_button)
    panel, player = view.mix.panel, view.mix.player
    rows = panel.rows
    assert [track for track in rows if "~" in track] == ["other~1", "other~2"]
    if not rows["other~1"].isVisible():
        click(rows[SECTION].expand_button)
    for track in LINES:
        row = rows[track]
        panel.scroll.ensureWidgetVisible(row)
        click(row.mute_button)
        assert player.state.tracks[track].is_muted and row.mute_button.isChecked()
        click(row.mute_button)
        click(row.solo_button)
        assert player.state.tracks[track].is_soloed
        click(row.solo_button)
        assert not player.state.tracks[track].is_soloed

    control, popover = view.mix.control, view.mix.popover
    click(control.switch)
    assert popover.isVisible()
    click(popover.option("track:other~2"))
    assert player.state.your_part.track == "other~2" and popover.option("track:other~2").isChecked()
    popover.hide()
    click(control.switch)
    assert control.switch.isChecked() and player.state.is_your_part_enabled
