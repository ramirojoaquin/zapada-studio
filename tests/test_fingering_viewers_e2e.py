"""Visores de digitación con clics reales sobre la ventana entera (VIS-14, VIS-15, VIS-20, VIS-22, VIS-23): el
menú Parte abre el saxo en Llaves con sus notas, el menú Visor lo lee en Pistones, Vara, Armónica y Bandoneón, y
las opciones (la ficha, Escrita o Altura real) se guardan por obra y vuelven a su valor con clic derecho.

Usa la ventana, la obra sintética de banda y los clics de test_stage_e2e (reproductor doble, sin audio ni modelos)."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_stage_e2e import (  # noqa: F401 (las fixtures se usan por nombre)
    bar,
    click,
    click_in_popup,
    click_menu_action,
    english,
    make_band_work,
    open_part_menu,
    open_work_in_part,
    process_pool,
    window,
)

from zapada.app.viewers.winds.fingering_lines import OPTION_INSTRUMENT, OPTION_PITCH, PITCH_CONCERT, PITCH_WRITTEN
from zapada.app.work.view_state import VIEW_FILE_NAME, StageSlot, read_view_file
from zapada.instruments.notes import parse_note
from zapada.transcription.notes_io import write_notes_file

SAX_NOTES = [{"pitch": parse_note(name), "start": 0.5 + index * 0.5, "end": 0.9 + index * 0.5, "velocity": 90,
              "hand": None} for index, name in enumerate(("C#4", "E4", "G4", "A4", "C5"))]
# El visor de cada familia leyendo la misma melodía del saxo, con la ficha por omisión de cada uno.
OTHER_VIEWERS = {"valves": "trumpet-bb", "slide": "trombone-tenor", "harmonica": "diatonic-harmonica",
                 "bandoneon": "bandoneon"}


def make_sax_work(root: Path) -> Path:
    """La obra sintética de banda con la pista `other` ya transcrita como saxo alto (tracks.json y sus notas)."""
    make_band_work(root)
    midi = root / "Transcripcion" / "midi"
    (midi / "tracks.json").write_text(json.dumps({"version": 1, "tracks": {"other": {"instrument": "alto-sax"}}}),
                                      encoding="utf-8")
    write_notes_file(midi / "track-other.notes.json", "track-other", SAX_NOTES, [])
    return root


def choose_in_combo(combo, value: str) -> None:
    """Abre la lista con un clic y baja con las flechas hasta `value` (Enter lo elige), como en la tablatura."""
    click(combo)
    popup = combo.view()
    assert popup.isVisible()
    steps = combo.findData(value) - combo.currentIndex()
    key = Qt.Key.Key_Down if steps > 0 else Qt.Key.Key_Up
    for _ in range(abs(steps)):
        QTest.keyClick(popup, key)
    QTest.keyClick(popup, Qt.Key.Key_Return)


def right_click(widget) -> None:
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def test_el_saxo_se_lee_en_llaves_y_en_los_otros_visores_de_digitacion(qtbot, window, tmp_path):
    root = make_sax_work(tmp_path / "banda")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    menu = open_part_menu(qtbot, window, "piano")
    assert menu.rows["other"].instrument_label.text() == "Alto saxophone"
    click_in_popup(menu.rows["other"])
    assert stage.slots == (StageSlot("piano", "other"),)
    click(bar(window, "piano").viewer_button)
    viewer_menu = view.stage_slots.viewer_menu
    assert viewer_menu.action_for("woodwind").text() == "Keys (its own viewer)"
    click_menu_action(qtbot, viewer_menu, viewer_menu.action_for("woodwind"))
    assert stage.slots == (StageSlot("woodwind", "other"),)
    assert stage.panes["woodwind"].isVisible() and bar(window, "woodwind").viewer_button.text() == "Keys"
    qtbot.waitUntil(lambda: len(view.fingering.line("woodwind")) == len(SAX_NOTES), timeout=15000)
    line = view.fingering.line("woodwind")
    assert line.steps[0].written == parse_note("Bb4") and line.steps[0].fingering.keys == {"lh1", "bis"}
    canvas = view.fingering.canvases["woodwind"]
    assert canvas.isVisible() and canvas.panel_state(0.6) == (line.steps[0], False)

    options = view.fingering.option_widgets["woodwind"]
    assert options.instrument_combo.isVisible() and options.instrument_combo.currentData() == "alto-sax"
    click(options.pitch_mode.button(PITCH_CONCERT))
    assert view.fingering.context("woodwind").pitch_mode == PITCH_CONCERT
    choose_in_combo(options.instrument_combo, "tenor-sax")
    assert view.fingering.context("woodwind").instrument.id == "tenor-sax"
    assert view.fingering.line("woodwind").steps[0].written == parse_note("D#5")

    for viewer, instrument_id in OTHER_VIEWERS.items():
        current = stage.shown_viewers()[0]
        click(bar(window, current).viewer_button)
        viewer_menu = view.stage_slots.viewer_menu
        click_menu_action(qtbot, viewer_menu, viewer_menu.action_for(viewer))
        assert stage.slots == (StageSlot(viewer, "other"),), viewer
        assert stage.panes[viewer].isVisible()
        qtbot.waitUntil(lambda viewer=viewer: len(view.fingering.line(viewer)) > 0, timeout=15000)
        assert view.fingering.context(viewer).instrument.id == instrument_id
        assert view.fingering.canvases[viewer].panel_state(0.6)[0] is not None, viewer
    assert "Harmonica in" not in bar(window, "bandoneon").notice_label.text()

    view_file = root / "Transcripcion" / VIEW_FILE_NAME
    saved = read_view_file(view_file).viewer_options
    assert saved == {"woodwind": {OPTION_INSTRUMENT: "tenor-sax", OPTION_PITCH: PITCH_CONCERT}}
    view.close_work()
    open_work_in_part(qtbot, window, root)
    assert stage.slots == (StageSlot("bandoneon", "other"),)
    click(bar(window, "bandoneon").viewer_button)
    viewer_menu = view.stage_slots.viewer_menu
    click_menu_action(qtbot, viewer_menu, viewer_menu.action_for("woodwind"))
    qtbot.waitUntil(lambda: len(view.fingering.line("woodwind")) == len(SAX_NOTES), timeout=15000)
    assert view.fingering.context("woodwind").instrument.id == "tenor-sax"
    assert options.instrument_combo.currentData() == "tenor-sax"
    assert options.pitch_mode.current() == PITCH_CONCERT
    right_click(options.instrument_combo)
    right_click(options.pitch_mode)
    assert view.fingering.context("woodwind").instrument.id == "alto-sax"
    assert view.fingering.context("woodwind").pitch_mode == PITCH_WRITTEN
    assert options.instrument_combo.currentData() == "alto-sax" and options.pitch_mode.current() == PITCH_WRITTEN
    assert read_view_file(view_file).viewer_options == {}


def test_la_armonica_avisa_la_tonalidad_sugerida(qtbot, window, tmp_path):
    root = make_sax_work(tmp_path / "banda")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["other"])
    click(bar(window, "piano").viewer_button)
    viewer_menu = view.stage_slots.viewer_menu
    click_menu_action(qtbot, viewer_menu, viewer_menu.action_for("harmonica"))
    qtbot.waitUntil(lambda: len(view.fingering.line("harmonica")) > 0, timeout=15000)
    notice = bar(window, "harmonica").notice_label.text()
    assert "suggested (calculated, may have errors)" in notice
    key_combo = view.fingering.option_widgets["harmonica"].key_combo
    assert key_combo.currentIndex() == 0 and key_combo.currentText().startswith("Auto (")
    choose_in_combo(key_combo, "G")
    assert view.fingering.context("harmonica").key_name == "G"
    assert "suggested" not in bar(window, "harmonica").notice_label.text()
    assert stage.shown_viewers() == ("harmonica",)
