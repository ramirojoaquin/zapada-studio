"""Batería, voz, karaoke y la altura del pentagrama con clics reales sobre la ventana entera (VIS-16, VIS-17,
VIS-18, LYR-06, LYR-07): elegir la parte y el visor en sus menús, verlo con las notas, cambiar sus opciones y
encontrarlas al reabrir la obra o la app.

Sin GPU (offscreen) los widgets QRhi no pintan: lo que muestra un visor se mira dibujando su escena con el mismo
batch que mandaría a la GPU (`scene_image`). La reproducción corre el reloj de la vista como lo hace mpv."""
from __future__ import annotations

import functools
import json
from pathlib import Path

import numpy as np
import pytest
from mix_player_double import FakeMixPlayer
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QColor, QContextMenuEvent, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QSpinBox
from test_stage_e2e import (  # noqa: F401 (process_pool y english son fixtures autouse del módulo)
    bar,
    click,
    click_in_popup,
    click_menu_action,
    english,
    make_band_work,
    open_part_menu,
    open_work_in_part,
    process_pool,
)

from zapada.app import main_window
from zapada.app.settings import AppSettings
from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.drums.drum_viewer import DRUM_LANES
from zapada.app.viewers.piano.piano_roll import window_bounds
from zapada.app.viewers.viewer_engine import OffscreenImages, QuadPainter
from zapada.app.viewers.voice.karaoke_style import KaraokeStyle
from zapada.app.work.view_state import VIEW_FILE_NAME, read_view_file
from zapada.app.work.work_view import WorkView
from zapada.transcription.notes_io import write_notes_file

DRUM_NOTES = [{"pitch": pitch, "start": start, "end": start + 0.1, "velocity": 110, "hand": None}
              for start, pitch in ((1.0, 36), (1.5, 42), (2.0, 38), (2.5, 46), (3.0, 50), (3.2, 45))]
VOCAL_NOTES = [{"pitch": pitch, "start": start, "end": start + 0.8, "velocity": 80, "hand": None}
               for start, pitch in ((1.0, 60), (2.0, 64), (3.0, 67), (5.0, 65), (6.0, 62))]
CURVE = {"start": 0.0, "step": 0.1, "midi": [None] * 10 + [60.2] * 10 + [64.1] * 10 + [66.8] * 10}


def syllable(text: str, start: float, end: float) -> dict:
    return {"text": text, "start": start, "end": end, "interpolated": False}


LYRICS = {"version": 1, "alignment": "word", "verses": [
    {"start": 1.0, "end": 3.8, "words": [
        {"text": "la", "start": 1.0, "end": 1.8, "score": 0.9, "syllables": [syllable("la", 1.0, 1.8)]},
        {"text": "luna", "start": 2.0, "end": 3.8, "score": 0.9,
         "syllables": [syllable("lu", 2.0, 2.8), syllable("na", 3.0, 3.8)]}]},
    {"start": 5.0, "end": 6.8, "words": [
        {"text": "sale", "start": 5.0, "end": 6.8, "score": 0.9,
         "syllables": [syllable("sa", 5.0, 5.8), syllable("le", 6.0, 6.8)]}]},
    {"start": 7.5, "end": 8.5, "words": [
        {"text": "hoy", "start": 7.5, "end": 8.5, "score": 0.9, "syllables": [syllable("hoy", 7.5, 8.5)]}]},
]}


def make_song_work(root: Path) -> Path:
    """Una obra de banda con la batería y la voz transcriptas, la curva de la voz, la letra y un saxo alto."""
    make_band_work(root)
    midi = root / "Transcripcion" / "midi"
    write_notes_file(midi / "track-drums.notes.json", "track-drums", DRUM_NOTES, [])
    vocals = midi / "track-lead_vocals.notes.json"
    write_notes_file(vocals, "track-lead_vocals", VOCAL_NOTES, [])
    document = json.loads(vocals.read_text(encoding="utf-8"))
    document["pitch_curve"] = CURVE
    vocals.write_text(json.dumps(document), encoding="utf-8")
    write_notes_file(midi / "track-other.notes.json", "track-other", VOCAL_NOTES, [])
    (midi / "tracks.json").write_text(json.dumps({"version": 1, "tracks": {
        "other": {"source": "track-other", "instrument": "alto-sax"}}}), encoding="utf-8")
    lyrics = root / "Transcripcion" / "lyrics"
    lyrics.mkdir()
    (lyrics / "lyrics.json").write_text(json.dumps(LYRICS), encoding="utf-8")
    return root


def build_window(qtbot, settings_path: Path, monkeypatch):
    monkeypatch.setattr(main_window, "WorkView",
                        functools.partial(WorkView, mix_player_factory=lambda parent: FakeMixPlayer(parent)))
    window = main_window.MainWindow(AppSettings(QSettings(str(settings_path), QSettings.Format.IniFormat)))
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    return window


def close_window(qtbot, window) -> None:
    for job in list(window.queue.jobs):
        window.queue.cancel(job)
    qtbot.waitUntil(lambda: not window.queue.running_jobs(), timeout=10000)
    window.work_view.shutdown()
    window.close()


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    window = build_window(qtbot, tmp_path / "settings.ini", monkeypatch)
    yield window
    close_window(qtbot, window)


def scene_image(widget) -> QImage:
    """Lo que el widget QRhi mandaría a la GPU, dibujado con QPainter (sin GPU, offscreen)."""
    images = OffscreenImages()
    batch = QuadBatch()
    widget.paint_scene(batch, images)
    image = QImage(widget.width(), widget.height(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(widget.clear_color())
    painter = QPainter(image)
    QuadPainter().paint(painter, batch, images.images)
    painter.end()
    return image


def x_at(scene, seconds: float) -> int:
    plot = scene.plot_rect()
    start, end = window_bounds(scene.clock.now(), scene.window_seconds)
    return round(plot.left() + (seconds - start) / (end - start) * plot.width())


def is_tinted(color: QColor) -> bool:
    """Algo dibujado con color (no los grises del fondo y la grilla)."""
    return max(color.red(), color.green(), color.blue()) - min(color.red(), color.green(), color.blue()) > 40


def is_tinted_near(image: QImage, x: int, y: int) -> bool:
    """Algo con color a 4 píxeles o menos (el centro de un tom lleva su número, en oscuro)."""
    return any(is_tinted(image.pixelColor(x + dx, y + dy)) for dx in range(-4, 5) for dy in range(-4, 5))


def choose_part(qtbot, window, viewer: str, track: str) -> None:
    menu = open_part_menu(qtbot, window, viewer)
    click_in_popup(menu.rows[track])


def choose_viewer(qtbot, window, current: str, viewer: str) -> None:
    click(bar(window, current).viewer_button)
    menu = window.work_view.stage_slots.viewer_menu
    click_menu_action(qtbot, menu, menu.action_for(viewer))


def test_la_bateria_cae_en_sus_carriles_y_sus_opciones_vuelven_al_reabrir(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "banda")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    choose_part(qtbot, window, "piano", "drums")
    assert stage.shown_viewers() == ("drum-kit",)
    assert bar(window, "drum-kit").part_button.text() == "Drums"
    assert bar(window, "drum-kit").viewer_button.text() == "Drums"
    qtbot.waitUntil(lambda: len(stage.drums.hits) == len(DRUM_NOTES), timeout=15000)
    view.controller.seek(1.5)
    drums = stage.drums
    image = scene_image(drums)
    for start, lane in ((1.0, "kick"), (1.5, "hihat"), (2.0, "snare"), (3.0, "toms")):
        y = round(drums.lane_rect(lane).center().y())
        assert is_tinted_near(image, x_at(drums, start), y), lane
    options = stage.drum_options
    click(options.layout_control.button("staff"))
    assert drums.layout_name == "staff"
    image = scene_image(drums)
    assert is_tinted_near(image, x_at(drums, 1.0), round(drums.staff_y(1)))
    click(options.pieces_button)
    qtbot.waitUntil(options.pieces_menu.isVisible)
    click_menu_action(qtbot, options.pieces_menu, options.lane_actions["kick"])
    assert drums.shown_lanes() == tuple(lane for lane in DRUM_LANES if lane != "kick")
    view_file = root / "Transcripcion" / VIEW_FILE_NAME
    saved = read_view_file(view_file).viewer_options
    assert saved["drum-kit"] == {"layout": "staff", "hidden_lanes": ["kick"]}
    view.close_work()
    open_work_in_part(qtbot, window, root)
    assert stage.shown_viewers() == ("drum-kit",)
    assert options.layout_control.current() == "staff" and not options.lane_actions["kick"].isChecked()
    assert drums.layout_name == "staff" and "kick" in drums.hidden_lanes


def test_el_kit_de_la_bateria_se_enciende_y_su_interruptor_se_guarda_y_vuelve_con_clic_derecho(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "banda")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    choose_part(qtbot, window, "piano", "drums")
    qtbot.waitUntil(lambda: len(stage.drums.hits) == len(DRUM_NOTES), timeout=15000)
    drums, options = stage.drums, stage.drum_options
    assert options.kit_button.text() == "Kit" and options.kit_button.isChecked() and drums.is_kit_visible
    view.controller.seek(1.02)
    kit = scene_image(drums).copy(0, 0, round(drums.kit_width()), drums.height())
    assert any(is_tinted(kit.pixelColor(x, y)) for x in range(0, kit.width(), 3) for y in range(0, kit.height(), 3))
    view.controller.seek(0.2)
    quiet = scene_image(drums).copy(0, 0, round(drums.kit_width()), drums.height())
    assert not any(is_tinted(quiet.pixelColor(x, y)) for x in range(0, quiet.width(), 3)
                   for y in range(0, quiet.height(), 3))
    with_kit_left = drums.plot_rect().left()
    click(options.kit_button)
    assert not options.kit_button.isChecked() and not drums.is_kit_visible
    assert drums.plot_rect().left() < with_kit_left
    view_file = root / "Transcripcion" / VIEW_FILE_NAME
    assert read_view_file(view_file).viewer_options["drum-kit"] == {"kit": False}
    window.actions_by_id["toggle_drum_kit"].trigger()
    assert options.kit_button.isChecked() and drums.is_kit_visible
    assert "drum-kit" not in read_view_file(view_file).viewer_options
    click(options.kit_button)
    view.close_work()
    open_work_in_part(qtbot, window, root)
    assert not options.kit_button.isChecked() and not drums.is_kit_visible
    assert not window.actions_by_id["toggle_drum_kit"].isChecked()
    right_click(options.kit_button)
    assert options.kit_button.isChecked() and drums.is_kit_visible
    assert "drum-kit" not in read_view_file(view_file).viewer_options


def test_la_voz_marca_la_silaba_actual_sobre_su_barra(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "banda")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    choose_part(qtbot, window, "piano", "lead_vocals")
    choose_viewer(qtbot, window, "piano", "voice")
    assert stage.shown_viewers() == ("voice",)
    assert bar(window, "voice").viewer_button.text() == "Voice"
    voice = stage.voice
    qtbot.waitUntil(lambda: len(voice.voice_notes) == len(VOCAL_NOTES) and voice.curve is not None
                    and len(voice.syllables) == 6, timeout=15000)
    view.controller.seek(2.3)
    image = scene_image(voice)
    bar_y = round(voice.pitch_y(64))
    accent = [image.pixelColor(x, y) for x in range(x_at(voice, 2.0), x_at(voice, 2.0) + 16)
              for y in range(bar_y - 26, bar_y - 6)]
    assert any(color.red() > 200 and 120 < color.green() < 190 and color.blue() < 90 for color in accent)
    click(stage.voice_options.lyrics_button)
    assert not voice.is_lyrics_visible
    assert read_view_file(root / "Transcripcion" / VIEW_FILE_NAME).viewer_options["voice"] == {"lyrics": False}
    assert stage.voice_options.my_voice_button.isEnabled() and not stage.voice_options.my_voice_button.isChecked()


def open_voice(qtbot, window, root: Path) -> None:
    open_work_in_part(qtbot, window, root)
    choose_part(qtbot, window, "piano", "lead_vocals")
    choose_viewer(qtbot, window, "piano", "voice")
    voice = window.work_view.stage.voice
    qtbot.waitUntil(lambda: len(voice.voice_notes) == len(VOCAL_NOTES), timeout=15000)


def test_el_teclado_de_la_voz_enciende_la_tecla_de_la_nota_que_suena(qtbot, window, tmp_path):
    open_voice(qtbot, window, make_song_work(tmp_path / "banda"))
    view, voice = window.work_view, window.work_view.stage.voice
    key_x = 10
    white_key = round(voice.pitch_y(64))  # mi: tecla blanca
    view.controller.seek(1.9)
    assert scene_image(voice).pixelColor(key_x, white_key) == theme.KEY_WHITE
    view.controller.seek(2.3)
    lit = scene_image(voice).pixelColor(key_x, white_key)
    assert lit == voice.note_color
    view.controller.seek(2.9)
    assert scene_image(voice).pixelColor(key_x, white_key) == theme.KEY_WHITE
    # El do queda rotulado en su tecla: hay tinta oscura sobre la tecla blanca de un do de la grilla.
    do_row = round(voice.pitch_y(60))
    inked = [scene_image(voice).pixelColor(x, y) for x in range(6, 30) for y in range(do_row - 5, do_row + 5)]
    assert any(color.red() < 80 for color in inked)


def test_el_selector_del_visor_de_voz_elige_rollo_karaoke_o_ambos_y_se_guarda(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "banda")
    open_voice(qtbot, window, root)
    stage = window.work_view.stage
    panel, options = stage.voice_panel, stage.voice_options
    view_file = root / "Transcripcion" / VIEW_FILE_NAME

    def saved_mode() -> str | None:
        return read_view_file(view_file).viewer_options.get("voice", {}).get("mode")

    # Con letra, por omisión Ambos: el rollo a la izquierda y el karaoke a su derecha, con la misma letra.
    assert [options.mode_control.button(key).text() for key in ("roll", "karaoke", "both")] == [
        "Roll", "Karaoke", "Both"]
    assert options.mode_control.current() == "both" and saved_mode() is None
    assert stage.voice.isVisibleTo(panel) and stage.voice_karaoke.isVisibleTo(panel)
    assert stage.voice.x() < stage.voice_karaoke.x()
    assert [line.text for line in stage.voice_karaoke.lines] == ["la luna", "sale", "hoy"]
    assert stage.voice.width() > stage.voice_karaoke.width()
    click(options.mode_control.button("karaoke"))
    assert not stage.voice.isVisibleTo(panel) and stage.voice_karaoke.isVisibleTo(panel)
    assert saved_mode() == "karaoke"
    assert not options.lyrics_button.isEnabled() and not options.zoom.zoom_in_button.isEnabled()
    click(options.mode_control.button("roll"))
    assert stage.voice.isVisibleTo(panel) and not stage.voice_karaoke.isVisibleTo(panel)
    assert saved_mode() == "roll" and options.lyrics_button.isEnabled()
    click(options.mode_control.button("both"))
    assert stage.voice.isVisibleTo(panel) and stage.voice_karaoke.isVisibleTo(panel)
    assert saved_mode() == "both"
    # El karaoke de la voz es el mismo componente con los ajustes de la app.
    style = KaraokeStyle(current_size=40)
    window.work_view.song_viewers.set_karaoke_style(style)
    assert stage.voice_karaoke.style == style
    # Clic derecho: vuelve a la omisión (Ambos con letra) y deja de guardarse.
    click(options.mode_control.button("roll"))
    right_click(options.mode_control)
    assert options.mode_control.current() == "both" and saved_mode() is None
    assert stage.voice_karaoke.isVisibleTo(panel)
    click(options.mode_control.button("karaoke"))
    window.work_view.close_work()
    open_work_in_part(qtbot, window, root)
    assert stage.shown_viewers() == ("voice",)
    assert options.mode_control.current() == "karaoke"
    assert not stage.voice.isVisibleTo(panel) and stage.voice_karaoke.isVisibleTo(panel)


def test_la_voz_sin_letra_abre_en_rollo_y_karaoke_avisa_que_no_hay_letra(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "banda")
    (root / "Transcripcion" / "lyrics" / "lyrics.json").unlink()
    open_voice(qtbot, window, root)
    stage = window.work_view.stage
    options, notice = stage.voice_options, bar(window, "voice").notice_label
    assert options.mode_control.current() == "roll" and not stage.voice_karaoke.isVisibleTo(stage.voice_panel)
    click(options.mode_control.button("karaoke"))
    assert stage.voice_karaoke.isVisibleTo(stage.voice_panel)
    assert notice.text() == "No lyrics yet: transcribe them from the Jobs panel"
    click(options.mode_control.button("roll"))
    assert notice.text() == ""


def test_las_acciones_de_la_paleta_cambian_el_modo_de_la_voz(qtbot, window, tmp_path):
    open_voice(qtbot, window, make_song_work(tmp_path / "banda"))
    stage = window.work_view.stage
    window.actions_by_id["voice_mode_karaoke"].trigger()
    assert stage.voice_options.mode_control.current() == "karaoke"
    assert window.actions_by_id["voice_mode_karaoke"].isChecked()
    assert not window.actions_by_id["voice_mode_both"].isChecked()
    window.actions_by_id["voice_mode_roll"].trigger()
    assert not stage.voice_karaoke.isVisibleTo(stage.voice_panel)


def fill_rows(image: QImage, color: QColor) -> list[int]:
    rows = []
    for y in range(image.height()):
        for x in range(0, image.width(), 2):
            pixel = image.pixelColor(x, y)
            if abs(pixel.red() - color.red()) + abs(pixel.green() - color.green()) + abs(pixel.blue() - color.blue()) < 40:
                rows.append(y)
                break
    return rows


def fill_count(image: QImage, color: QColor) -> int:
    return sum(1 for y in range(image.height()) for x in range(image.width())
               if abs(image.pixelColor(x, y).red() - color.red()) + abs(image.pixelColor(x, y).green() - color.green())
               + abs(image.pixelColor(x, y).blue() - color.blue()) < 40)


def test_el_karaoke_reproduce_con_la_linea_actual_en_el_centro_y_la_silaba_avanza(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "banda")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    choose_viewer(qtbot, window, "piano", "karaoke")
    assert stage.shown_viewers() == ("karaoke",)
    assert bar(window, "karaoke").viewer_button.text() == "Karaoke"
    karaoke = stage.karaoke
    assert [line.text for line in karaoke.lines] == ["la luna", "sale", "hoy"]
    assert bar(window, "karaoke").notice_label.text() == ""
    view.controller.seek(5.1)
    clock = view.controller.clock
    clock.set_playing(True)
    qtbot.wait(700)
    clock.set_playing(False)
    first_time = clock.now()
    assert 5.6 < first_time < 6.5
    fill = KaraokeStyle().color("fill_color")
    early = scene_image(karaoke)
    rows = fill_rows(early, fill)
    assert rows and abs((min(rows) + max(rows)) / 2 - karaoke.height() / 2) < 10
    clock.set_playing(True)
    qtbot.wait(400)
    clock.set_playing(False)
    later = scene_image(karaoke)
    assert clock.now() > first_time
    assert fill_count(later, fill) > fill_count(early, fill)
    assert window.actions_by_id["toggle_karaoke"].isChecked()


def right_click(widget) -> None:
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def set_spin(spin: QSpinBox, value: int) -> None:
    """Escribe el valor en el campo como una persona: lo selecciona entero, tipea y confirma."""
    spin.setFocus()
    spin.selectAll()
    QTest.keyClicks(spin, str(value))
    QTest.keyClick(spin, Qt.Key.Key_Return)


def choose_color(qtbot, button, color: str) -> None:
    click(button)
    qtbot.waitUntil(lambda: button.dialog is not None and button.dialog.isVisible())
    button.dialog.setCurrentColor(QColor(color))
    ok = button.dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
    click(ok)
    qtbot.waitUntil(lambda: not button.dialog.isVisible())


CHANGED = KaraokeStyle(2, 3, 40, 22, "#ff0000", "#00ff00", "#0000ff", "#ffff00", "#202020")


def test_los_ajustes_del_karaoke_se_guardan_en_la_app_y_restablecer_vuelve_a_fabrica(qtbot, tmp_path, monkeypatch):
    root = make_song_work(tmp_path / "banda")
    settings_path = tmp_path / "settings.ini"
    window = build_window(qtbot, settings_path, monkeypatch)
    open_work_in_part(qtbot, window, root)
    choose_viewer(qtbot, window, "piano", "karaoke")
    click(window.work_view.stage.karaoke_options.settings_button)
    dialog = window.work_view.song_viewers.settings_dialog
    qtbot.waitUntil(dialog.isVisible)
    for name in ("lines_before", "lines_after", "current_size", "other_size"):
        set_spin(dialog.spins[name], getattr(CHANGED, name))
    for name, button in dialog.color_buttons.items():
        choose_color(qtbot, button, getattr(CHANGED, name))
    assert window.work_view.stage.karaoke.style == CHANGED
    dialog.close()
    close_window(qtbot, window)
    reopened = build_window(qtbot, settings_path, monkeypatch)
    open_work_in_part(qtbot, reopened, root)
    assert reopened.work_view.stage.karaoke.style == CHANGED
    assert reopened.work_view.stage.shown_viewers() == ("karaoke",)
    click(reopened.work_view.stage.karaoke_options.settings_button)
    dialog = reopened.work_view.song_viewers.settings_dialog
    qtbot.waitUntil(dialog.isVisible)
    assert dialog.spins["current_size"].value() == 40 and dialog.color_buttons["fill_color"].color == "#ff0000"
    right_click(dialog.spins["lines_after"])
    assert reopened.work_view.stage.karaoke.style.lines_after == KaraokeStyle().lines_after
    click(dialog.reset_button)
    assert reopened.work_view.stage.karaoke.style == KaraokeStyle()
    assert AppSettings(QSettings(str(settings_path), QSettings.Format.IniFormat)).karaoke_style == KaraokeStyle()
    dialog.close()
    close_window(qtbot, reopened)


def test_el_saxo_alto_se_lee_en_altura_escrita_o_real(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "banda")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    choose_viewer(qtbot, window, "piano", "staff")
    choose_part(qtbot, window, "staff", "other")
    assert bar(window, "staff").part_button.text() == "Other"
    options = stage.staff_pitch_options
    qtbot.waitUntil(lambda: options.pitch_control.button("written").isEnabled(), timeout=15000)
    assert options.pitch_control.current() == "written"
    assert stage.score_view.notes_view._transpose == 9
    click(options.pitch_control.button("concert"))
    assert stage.score_view.notes_view._transpose == 0
    assert read_view_file(root / "Transcripcion" / VIEW_FILE_NAME).viewer_options["staff"] == {"pitch": "concert"}
    choose_part(qtbot, window, "staff", "piano")
    assert not options.pitch_control.button("written").isEnabled()
    assert stage.score_view.notes_view._transpose == 0
    QApplication.processEvents()
    assert theme.ACCENT.isValid() and np.isfinite(view.controller.current_time())
