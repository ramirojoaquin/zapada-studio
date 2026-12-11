"""The Notes view of the score with real clicks: view selector, views turned off by origin, suggested and
chosen key, restoration on reopening and live MIDI keyboard. Nothing is sent to a MIDI output."""
from __future__ import annotations

import json
import random
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from test_midi_io import FakeBackend
from test_midi_quantization import grid_onsets, write_midi
from test_staff_pane import click_header, make_work, open_work, window  # noqa: F401

from zapada.audio.midi_io import AUTO_PORT, NoteEvent
from zapada.score.harmony import find_key
from zapada.transcription.notes_io import write_notes_file
from zapada.works.view_state import VIEW_FILE_NAME, read_view_file

pytestmark = pytest.mark.usefixtures("english", "process_pool")

LEFT_BUTTON = Qt.MouseButton.LeftButton
KEYBOARD_PORT = "Teclado:Teclado MIDI 1 24:0"
OUTPUT_PORT = "Salida:Salida 30:0"
# D major scale with the tonic and the fifth longer: the estimated key is D major.
D_MAJOR_NOTES = [{"pitch": pitch, "start": index * 0.5, "end": index * 0.5 + duration, "velocity": 80, "hand": "R"}
                 for index, (pitch, duration) in enumerate(
                     [(62, 1.5), (64, 0.5), (66, 0.5), (67, 0.5), (69, 1.5), (71, 0.5), (73, 0.5), (74, 1.5)])]


def make_kind_work(root: Path, kind: str, original: Path | None = None, notes=None) -> Path:
    make_work(root)
    document_path = root / "Transcription" / "work.json"
    document = json.loads(document_path.read_text(encoding="utf-8"))
    document["kind"] = kind
    document_path.write_text(json.dumps(document), encoding="utf-8")
    if original is not None:
        (root / "Video").mkdir(exist_ok=True)
        (root / "Video" / f"original{original.suffix}").write_bytes(original.read_bytes())
    if notes is not None:
        write_notes_file(root / "Transcription" / "midi" / "audio.notes.json", "audio", notes, [])
    return root


def open_key_popup(notes_view):
    """Opens the key grid with a click on the selector, like a person."""
    QTest.mouseClick(notes_view.key_select, LEFT_BUTTON)
    popup = notes_view.key_select.popup
    assert popup is not None and popup.isVisible()
    return popup


def view_file(root: Path):
    return read_view_file(root / "Transcription" / VIEW_FILE_NAME)


def layout_buttons(window):
    return window.work_view.score_view.layout_control


def test_notes_is_the_first_and_default_view_and_hides_page_controls(qtbot, window, tmp_path):
    open_work(qtbot, window, make_kind_work(tmp_path / "obra", "score"))
    click_header(window, "score")
    score_view = window.work_view.score_view
    assert list(layout_buttons(window)._buttons) == ["notes", "pages", "strip"]
    assert score_view.layout_name == "notes" and score_view.notes_view.isVisible()
    assert not score_view.zoom_in_button.isVisible()
    assert score_view.state != "ready" and score_view._requested_key is None  # the whole score was not engraved


def test_clicking_the_views_switches_and_persists(qtbot, window, tmp_path):
    root = make_kind_work(tmp_path / "obra", "score")
    open_work(qtbot, window, root)
    click_header(window, "score")
    score_view = window.work_view.score_view
    for layout in ("pages", "strip", "notes"):
        QTest.mouseClick(layout_buttons(window)._buttons[layout], LEFT_BUTTON)
        assert score_view.layout_name == layout
        assert view_file(root).score_layout == layout
    assert score_view.notes_view.isVisible()


def test_pages_and_strip_are_disabled_on_an_audio_work_with_a_tooltip(qtbot, window, tmp_path):
    open_work(qtbot, window, make_kind_work(tmp_path / "obra", "audio"))
    click_header(window, "score")
    control = layout_buttons(window)
    for layout in ("pages", "strip"):
        assert not control._buttons[layout].isEnabled()
        assert control._buttons[layout].toolTip() == ("Audio transcription does not give reliable measures, meter "
                                                      "or key.")
    assert control._buttons["notes"].isEnabled()
    QTest.mouseClick(control._buttons["pages"], LEFT_BUTTON)
    assert window.work_view.score_view.layout_name == "notes"


def test_pages_and_strip_are_disabled_on_a_live_midi_work(qtbot, window, tmp_path):
    generator = random.Random(3)
    original = write_midi(tmp_path / "live.mid", sorted(generator.randrange(0, 40000) for _ in range(60)))
    open_work(qtbot, window, make_kind_work(tmp_path / "obra", "midi", original))
    click_header(window, "score")
    control = layout_buttons(window)
    for layout in ("pages", "strip"):
        assert not control._buttons[layout].isEnabled()
        assert control._buttons[layout].toolTip().startswith("This MIDI was played live")


def test_pages_and_strip_are_enabled_on_a_quantized_midi_and_on_a_score_work(qtbot, window, tmp_path):
    original = write_midi(tmp_path / "grid.mid", grid_onsets())
    open_work(qtbot, window, make_kind_work(tmp_path / "midi", "midi", original))
    click_header(window, "score")
    assert all(layout_buttons(window)._buttons[layout].isEnabled() for layout in ("pages", "strip"))
    open_work(qtbot, window, make_kind_work(tmp_path / "score", "score"))
    assert all(layout_buttons(window)._buttons[layout].isEnabled() for layout in ("pages", "strip"))


def test_a_saved_layout_disabled_for_the_work_falls_back_to_notes(qtbot, window, tmp_path):
    root = make_kind_work(tmp_path / "obra", "audio")
    (root / "Transcription" / VIEW_FILE_NAME).write_text(json.dumps({"version": 1, "score_layout": "strip"}),
                                                         encoding="utf-8")
    open_work(qtbot, window, root)
    assert window.work_view.score_view.layout_name == "notes"


def test_use_applies_the_suggested_key_persists_it_and_hides(qtbot, window, tmp_path):
    root = make_kind_work(tmp_path / "obra", "audio", notes=D_MAJOR_NOTES)
    open_work(qtbot, window, root)
    click_header(window, "score")
    notes_view = window.work_view.score_view.notes_view
    assert notes_view.suggested_key == find_key("D major")
    assert notes_view.use_button.isVisible() and notes_view.use_button.text() == "Use D major"
    assert not notes_view.key_select.check_label.isVisible()
    QTest.mouseClick(notes_view.use_button, LEFT_BUTTON)
    assert notes_view.key == find_key("D major") and notes_view.staff.key == find_key("D major")
    assert not notes_view.use_button.isVisible()
    assert view_file(root).staff_key == "D major"
    assert notes_view.key_select.value_label.text() == "D major" and notes_view.key_select.check_label.isVisible()


def test_use_inside_the_key_popup_applies_the_suggestion(qtbot, window, tmp_path):
    root = make_kind_work(tmp_path / "obra", "audio", notes=D_MAJOR_NOTES)
    open_work(qtbot, window, root)
    click_header(window, "score")
    notes_view = window.work_view.score_view.notes_view
    popup = open_key_popup(notes_view)
    QTest.mouseClick(popup.use_button, LEFT_BUTTON)
    assert notes_view.key == find_key("D major") and view_file(root).staff_key == "D major"
    assert not popup.isVisible()


def test_choosing_a_key_in_the_grid_persists_and_respells(qtbot, window, tmp_path):
    lone_f_sharp = {"pitch": 66, "start": 10.0, "end": 11.0, "velocity": 80, "hand": "R"}
    root = make_kind_work(tmp_path / "obra", "audio", notes=[*D_MAJOR_NOTES, lone_f_sharp])
    open_work(qtbot, window, root)
    click_header(window, "score")
    work_view = window.work_view
    notes_view = work_view.score_view.notes_view
    work_view.controller.clock.jump(10.5)  # only F#4 sounds: a single note is written according to the key
    work_view._repaint_visuals()
    assert [label.name for label in notes_view.staff.note_labels()[1]] == ["F#4"]
    popup = open_key_popup(notes_view)
    assert len(popup.key_buttons) == 24 and popup.none_button.property("selected")
    QTest.mouseClick(popup.key_buttons[find_key("Db major")], LEFT_BUTTON)
    assert notes_view.key == find_key("Db major") and view_file(root).staff_key == "Db major"
    assert notes_view.staff.key == find_key("Db major")
    assert [label.name for label in notes_view.staff.note_labels()[1]] == ["Gb4"]
    assert notes_view.key_select.value_label.text() == "Db major"
    popup = open_key_popup(notes_view)
    assert popup.key_buttons[find_key("Db major")].property("selected")
    QTest.mouseClick(popup.key_buttons[find_key("G major")], LEFT_BUTTON)
    assert view_file(root).staff_key == "G major"
    assert [label.name for label in notes_view.staff.note_labels()[1]] == ["F#4"]


def test_no_key_in_the_popup_clears_the_key(qtbot, window, tmp_path):
    root = make_kind_work(tmp_path / "obra", "audio", notes=D_MAJOR_NOTES)
    open_work(qtbot, window, root)
    click_header(window, "score")
    notes_view = window.work_view.score_view.notes_view
    QTest.mouseClick(notes_view.use_button, LEFT_BUTTON)
    assert view_file(root).staff_key == "D major"
    popup = open_key_popup(notes_view)
    QTest.mouseClick(popup.none_button, LEFT_BUTTON)
    assert notes_view.key is None and notes_view.staff.key is None
    assert view_file(root).staff_key == ""
    assert notes_view.key_select.value_label.text() == "No key" and notes_view.use_button.isVisible()


def test_the_key_popup_works_with_the_keyboard(qtbot, window, tmp_path):
    root = make_kind_work(tmp_path / "obra", "audio", notes=D_MAJOR_NOTES)
    open_work(qtbot, window, root)
    click_header(window, "score")
    notes_view = window.work_view.score_view.notes_view
    popup = open_key_popup(notes_view)
    assert popup.focusWidget() is popup.none_button
    QTest.keyClick(popup, Qt.Key.Key_Down)
    assert popup.focusWidget() is popup.use_button
    for key in (Qt.Key.Key_Down, Qt.Key.Key_Down, Qt.Key.Key_Right):
        QTest.keyClick(popup, key)
    assert popup.focusWidget() is popup.key_buttons[find_key("E minor")]
    QTest.keyClick(popup, Qt.Key.Key_Return)
    assert notes_view.key == find_key("E minor") and view_file(root).staff_key == "E minor"
    popup = open_key_popup(notes_view)
    QTest.keyClick(popup, Qt.Key.Key_Escape)
    assert not popup.isVisible() and notes_view.key == find_key("E minor")


def test_reopening_restores_the_view_and_the_key(qtbot, window, tmp_path):
    root = make_kind_work(tmp_path / "obra", "score")
    (root / "Transcription" / VIEW_FILE_NAME).write_text(json.dumps({"version": 1}), encoding="utf-8")
    open_work(qtbot, window, root)
    click_header(window, "score")
    QTest.mouseClick(layout_buttons(window)._buttons["strip"], LEFT_BUTTON)
    window.work_view.score_view.notes_view.choose_key(find_key("Eb major"))
    window.work_view.close_work()
    open_work(qtbot, window, root)
    score_view = window.work_view.score_view
    assert score_view.layout_name == "strip"
    assert score_view.notes_view.key == find_key("Eb major")
    assert score_view.notes_view.key_select.value_label.text() == "Eb major"


def test_a_live_note_shows_on_the_staff_and_in_the_facts(qtbot, window, tmp_path):
    open_work(qtbot, window, make_kind_work(tmp_path / "obra", "audio"))
    click_header(window, "score")
    work_view = window.work_view
    notes_view = work_view.score_view.notes_view
    assert notes_view.poster.empty_label.isVisible() and notes_view.poster.empty_label.text() == "No notes"
    assert all(not label.text() for label in notes_view.facts.value_labels.values())
    work_view.midi.note_received.emit(NoteEvent(True, 67, 90))
    assert notes_view.staff.notes == ((67, 0),)
    assert [label.name for label in notes_view.staff.note_labels()[1]] == ["G4"]
    assert notes_view.poster.reading.symbol == "G" and notes_view.poster.symbol_label.text() == "G"
    assert not notes_view.poster.empty_label.isVisible()
    assert notes_view.facts.value_labels["bass"].text() == "G4"
    assert notes_view.facts.value_labels["sounding"].text() == "1 played"
    work_view.midi.note_received.emit(NoteEvent(False, 67, 0))
    assert notes_view.staff.notes == () and notes_view.poster.reading is None
    assert notes_view.facts.value_labels["sounding"].text() == ""


# A staccato chord like those of the piano transcription of a band work: notes of 33 to 48 ms.
STACCATO_NOTES = [{"pitch": pitch, "start": 1.0, "end": 1.0 + duration, "velocity": 90, "hand": None}
                  for pitch, duration in ((67, 0.033), (70, 0.048), (76, 0.048))]


def test_very_short_transcribed_notes_show_on_the_staff_while_the_keyboard_lights_them(qtbot, window, tmp_path):
    open_work(qtbot, window, make_kind_work(tmp_path / "obra", "audio", notes=STACCATO_NOTES))
    click_header(window, "score")
    work_view = window.work_view
    notes_view = work_view.score_view.notes_view
    assert work_view.keyboard.isVisible()
    work_view.controller.clock.jump(1.1)
    work_view._repaint_visuals()
    QTest.qWait(50)
    assert set(work_view.keyboard._playing_keys(1.1)) == {67, 70, 76}
    assert [pitch for pitch, _hand in notes_view.staff.notes] == [67, 70, 76]
    assert not notes_view.poster.empty_label.isVisible()
    assert notes_view.facts.value_labels["sounding"].text() == "3 played"
    work_view.controller.clock.jump(1.6)
    work_view._repaint_visuals()
    QTest.qWait(50)
    assert work_view.keyboard._playing_keys(1.6) == {}
    assert notes_view.staff.notes == ()
    assert notes_view.poster.empty_label.isVisible() and notes_view.poster.empty_label.text() == "No notes"


def test_staff_and_wait_mode_share_the_real_midi_service_without_sending_output(qtbot, window, tmp_path):
    open_work(qtbot, window, make_kind_work(tmp_path / "obra", "audio"))
    work_view = window.work_view
    backend = FakeBackend([KEYBOARD_PORT], [OUTPUT_PORT])
    midi = work_view.midi
    midi._backend_factory = lambda: backend
    midi.configure(AUTO_PORT, "Salida:Salida")
    notes_view = work_view.score_view.notes_view
    assert not midi.is_input_open()
    click_header(window, "score")
    assert notes_view.is_listening and midi.is_input_open() and backend.opened_inputs == [KEYBOARD_PORT]
    assert not midi.has_output()
    backend.callbacks[KEYBOARD_PORT]([0x90, 64, 90])
    assert notes_view.staff.notes == ((64, 0),)
    work_view.wait_session.set_enabled(True)
    assert not notes_view.is_listening and midi.is_input_open() and notes_view.staff.notes == ()
    work_view.wait_session.set_enabled(False)
    assert notes_view.is_listening and midi.is_input_open()
    click_header(window, "score")
    assert not notes_view.is_listening and not midi.is_input_open() and backend.opened_inputs == []
    assert all(message[1][0] & 0xF0 not in (0x80, 0x90) for message in backend.sent)  # never a note to the output
