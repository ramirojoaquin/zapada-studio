"""Drums, voice, karaoke and staff pitch with real clicks on the whole window: choosing the part and the viewer in their
menus, seeing it with the notes, changing its options and finding them again on reopening the work or the app.

Without a GPU (offscreen) the QRhi widgets do not paint: what a viewer shows is checked by drawing its scene with the
same
batch it would send to the GPU (`scene_image`). Playback runs the view clock the way mpv does."""
from __future__ import annotations

import functools
import json
from pathlib import Path

import numpy as np
import pytest
from mix_player_double import FakeMixPlayer
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QSpinBox
from test_stage_e2e import (  # noqa: F401
    bar,
    click,
    click_in_popup,
    click_menu_action,
    english,
    make_band_work,
    open_part_menu,
    open_work_in_part,
)
from ui_clicks import reveal, right_click

from zapada.app import main_window
from zapada.app.settings import AppSettings
from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.approach_cues import UPCOMING, CueMode
from zapada.app.viewers.drums.drum_viewer import DRUM_LANES
from zapada.app.viewers.time_window import window_bounds
from zapada.app.viewers.viewer_engine import OffscreenImages, QuadPainter
from zapada.app.viewers.voice.karaoke_style import KaraokeStyle
from zapada.app.work.work_view import WorkView
from zapada.transcription.notes_io import write_notes_file
from zapada.works.view_state import VIEW_FILE_NAME, read_view_file

pytestmark = pytest.mark.usefixtures("process_pool")

DRUM_NOTES = [{"pitch": pitch, "start": start, "end": start + 0.1, "velocity": 110, "hand": None}
              for start, pitch in ((1.0, 36), (1.5, 42), (2.0, 38), (2.5, 46), (3.0, 50), (3.2, 45))]
VOCAL_NOTES = [{"pitch": pitch, "start": start, "end": start + 0.8, "velocity": 80, "hand": None}
               for start, pitch in ((1.0, 60), (2.0, 64), (3.0, 67), (5.0, 65), (6.0, 62))]
CURVE = {"start": 0.0, "step": 0.1, "midi": [None] * 10 + [60.2] * 10 + [64.1] * 10 + [66.8] * 10}


def syllable(text: str, start: float, end: float) -> dict:
    return {"text": text, "start": start, "end": end, "interpolated": False}


LYRICS = {"version": 1, "alignment": "word", "verses": [
    {"start": 1.0, "end": 3.8, "words": [
        {"text": "the", "start": 1.0, "end": 1.8, "score": 0.9, "syllables": [syllable("the", 1.0, 1.8)]},
        {"text": "moon", "start": 2.0, "end": 3.8, "score": 0.9,
         "syllables": [syllable("mo", 2.0, 2.8), syllable("on", 3.0, 3.8)]}]},
    {"start": 5.0, "end": 6.8, "words": [
        {"text": "rises", "start": 5.0, "end": 6.8, "score": 0.9,
         "syllables": [syllable("ri", 5.0, 5.8), syllable("ses", 6.0, 6.8)]}]},
    {"start": 7.5, "end": 8.5, "words": [
        {"text": "today", "start": 7.5, "end": 8.5, "score": 0.9, "syllables": [syllable("today", 7.5, 8.5)]}]},
]}


def make_song_work(root: Path) -> Path:
    """A band work with the drums and the voice transcribed, the voice curve, the lyrics and an alto sax."""
    make_band_work(root)
    midi = root / "Transcription" / "midi"
    write_notes_file(midi / "track-drums.notes.json", "track-drums", DRUM_NOTES, [])
    vocals = midi / "track-lead_vocals.notes.json"
    write_notes_file(vocals, "track-lead_vocals", VOCAL_NOTES, [])
    document = json.loads(vocals.read_text(encoding="utf-8"))
    document["pitch_curve"] = CURVE
    vocals.write_text(json.dumps(document), encoding="utf-8")
    write_notes_file(midi / "track-other.notes.json", "track-other", VOCAL_NOTES, [])
    (midi / "tracks.json").write_text(json.dumps({"version": 1, "tracks": {
        "other": {"source": "track-other", "instrument": "alto-sax"}}}), encoding="utf-8")
    lyrics = root / "Transcription" / "lyrics"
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
    """What the QRhi widget would send to the GPU, drawn with QPainter (without a GPU, offscreen)."""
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
    """Something drawn with color (not the grays of the background and the grid)."""
    return max(color.red(), color.green(), color.blue()) - min(color.red(), color.green(), color.blue()) > 40


def is_tinted_near(image: QImage, x: int, y: int) -> bool:
    """Something with color within 4 pixels (the center of a tom carries its number, in dark)."""
    return any(is_tinted(image.pixelColor(x + dx, y + dy)) for dx in range(-4, 5) for dy in range(-4, 5))


def choose_part(qtbot, window, viewer: str, track: str) -> None:
    menu = open_part_menu(qtbot, window, viewer)
    click_in_popup(menu.rows[track])


def choose_viewer(qtbot, window, current: str, viewer: str) -> None:
    click(bar(window, current).viewer_button)
    menu = window.work_view.stage_slots.viewer_menu
    click_menu_action(qtbot, menu, menu.action_for(viewer))


def test_the_drums_fall_in_their_lanes_and_their_options_return_on_reopening(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "band")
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
    # Lanes or Staff are the own drawings of the Notes control, before Roll and Falling.
    notes = stage.notes_options["drum-kit"]
    assert [notes.control.button(key).text() for key in ("own:lanes", "own:staff", "scroll", "falling")] == [
        "Lanes", "Staff", "Roll", "Falling"]
    reveal(notes.control.button("own:staff"))
    click(notes.control.button("own:staff"))
    assert drums.layout_name == "staff"
    image = scene_image(drums)
    assert is_tinted_near(image, x_at(drums, 1.0), round(drums.staff_y(1)))
    click(options.pieces_button)
    qtbot.waitUntil(options.pieces_menu.isVisible)
    click_menu_action(qtbot, options.pieces_menu, options.lane_actions["kick"])
    assert drums.shown_lanes() == tuple(lane for lane in DRUM_LANES if lane != "kick")
    view_file = root / "Transcription" / VIEW_FILE_NAME
    saved = read_view_file(view_file).viewer_options
    assert saved["drum-kit"] == {"layout": "staff", "hidden_lanes": ["kick"]}
    view.close_work()
    open_work_in_part(qtbot, window, root, "drums")
    assert stage.shown_viewers() == ("drum-kit",)
    assert notes.control.current() == "own:staff" and not options.lane_actions["kick"].isChecked()
    assert drums.layout_name == "staff" and "kick" in drums.hidden_lanes


def test_the_drum_kit_lights_and_its_switch_is_saved_and_resets_with_a_right_click(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    choose_part(qtbot, window, "piano", "drums")
    qtbot.waitUntil(lambda: len(stage.drums.hits) == len(DRUM_NOTES), timeout=15000)
    drums, options = stage.drums, stage.drum_options
    assert options.kit_button.text() == "Kit" and options.kit_button.isChecked() and drums.is_kit_visible
    view.controller.seek(1.02)
    kit = scene_image(drums).copy(0, 0, round(drums.kit_width()), drums.height())
    assert any(is_tinted(kit.pixelColor(x, y)) for x in range(0, kit.width(), 3) for y in range(0, kit.height(), 3))
    view.controller.seek(0.7)

    def is_kit_tinted() -> bool:
        image = scene_image(drums).copy(0, 0, round(drums.kit_width()), drums.height())
        return any(is_tinted(image.pixelColor(x, y)) for x in range(0, image.width(), 3)
                   for y in range(0, image.height(), 3))

    # Before the first hit only the coming one's cue, inside its window, tints the kit; without it the kit is quiet.
    assert is_kit_tinted()
    UPCOMING.cue = CueMode.OFF
    assert not is_kit_tinted()
    UPCOMING.cue = CueMode.RING
    with_kit_left = drums.plot_rect().left()
    click(options.kit_button)
    assert not options.kit_button.isChecked() and not drums.is_kit_visible
    assert drums.plot_rect().left() < with_kit_left
    view_file = root / "Transcription" / VIEW_FILE_NAME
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


def test_the_voice_marks_the_current_syllable_over_its_bar(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    choose_part(qtbot, window, "piano", "lead_vocals")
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
    assert read_view_file(root / "Transcription" / VIEW_FILE_NAME).viewer_options["voice"] == {"lyrics": False}
    assert stage.voice_options.my_voice_button.isEnabled() and not stage.voice_options.my_voice_button.isChecked()


def open_voice(qtbot, window, root: Path) -> None:
    open_work_in_part(qtbot, window, root)
    choose_part(qtbot, window, "piano", "lead_vocals")
    voice = window.work_view.stage.voice
    qtbot.waitUntil(lambda: len(voice.voice_notes) == len(VOCAL_NOTES), timeout=15000)


def test_the_voice_keyboard_lights_the_key_of_the_sounding_note(qtbot, window, tmp_path):
    open_voice(qtbot, window, make_song_work(tmp_path / "band"))
    view, voice = window.work_view, window.work_view.stage.voice
    key_x = 10
    # The rows of the E key (a white one). A row is a few pixels tall and its last pixel is the separator, so the key is
    # read on every pixel of its row, not on the one the rounding of its center happens to pick.
    half_row = voice.row_height() / 2
    key_rows = range(int(voice.pitch_y(64) - half_row), int(voice.pitch_y(64) + half_row) + 1)

    def key_colors() -> set[str]:
        image = scene_image(voice)
        return {image.pixelColor(key_x, y).name() for y in key_rows}

    view.controller.seek(1.9)
    assert theme.KEY_WHITE.name() in key_colors() and voice.note_color.name() not in key_colors()
    view.controller.seek(2.3)
    assert voice.note_color.name() in key_colors()
    view.controller.seek(2.9)
    assert theme.KEY_WHITE.name() in key_colors() and voice.note_color.name() not in key_colors()
    # The C is labeled on its key: there is dark ink on the white key of a grid C.
    do_row = round(voice.pitch_y(60))
    inked = [scene_image(voice).pixelColor(x, y) for x in range(6, 30) for y in range(do_row - 5, do_row + 5)]
    assert any(color.red() < 80 for color in inked)


def test_the_voice_viewer_notes_and_karaoke_toggles_choose_its_parts_and_are_saved(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "band")
    open_voice(qtbot, window, root)
    stage = window.work_view.stage
    panel, options = stage.voice_panel, stage.voice_options
    view_file = root / "Transcription" / VIEW_FILE_NAME

    def saved_mode() -> str | None:
        return read_view_file(view_file).viewer_options.get("voice", {}).get("mode")

    def shown_parts() -> tuple[bool, bool]:
        return options.notes_button.isChecked(), options.karaoke_button.isChecked()

    # With lyrics, both parts by default: the roll on the left and the karaoke to its right, with the same lyrics.
    assert [options.notes_button.text(), options.karaoke_button.text()] == ["Notes", "Karaoke"]
    assert shown_parts() == (True, True) and saved_mode() is None
    assert stage.voice.isVisibleTo(panel) and stage.voice_karaoke.isVisibleTo(panel)
    assert stage.voice.x() < stage.voice_karaoke.x()
    assert [line.text for line in stage.voice_karaoke.lines] == ["the moon", "rises", "today"]
    assert stage.voice.width() > stage.voice_karaoke.width()
    click(options.notes_button)
    assert not stage.voice.isVisibleTo(panel) and stage.voice_karaoke.isVisibleTo(panel)
    assert saved_mode() == "karaoke" and shown_parts() == (False, True)
    assert not options.lyrics_button.isEnabled() and not options.zoom.zoom_in_button.isEnabled()
    # At least one part stays: the only one shown cannot be turned off.
    assert not options.karaoke_button.isEnabled()
    click(options.notes_button)
    click(options.karaoke_button)
    assert stage.voice.isVisibleTo(panel) and not stage.voice_karaoke.isVisibleTo(panel)
    assert saved_mode() == "roll" and options.lyrics_button.isEnabled() and not options.notes_button.isEnabled()
    click(options.karaoke_button)
    assert stage.voice.isVisibleTo(panel) and stage.voice_karaoke.isVisibleTo(panel)
    assert saved_mode() == "both" and shown_parts() == (True, True)
    # The voice karaoke is the same component with the app settings.
    style = KaraokeStyle(current_size=40)
    window.work_view.song_viewers.set_karaoke_style(style)
    assert stage.voice_karaoke.style == style
    # Right click: goes back to the default (Both with lyrics) and stops being saved.
    click(options.karaoke_button)
    right_click(options.notes_button)
    assert shown_parts() == (True, True) and saved_mode() is None
    assert stage.voice_karaoke.isVisibleTo(panel)
    click(options.notes_button)
    window.work_view.close_work()
    open_work_in_part(qtbot, window, root, "lead_vocals")
    if stage.shown_viewers() != ("voice",):
        choose_viewer(qtbot, window, stage.shown_viewers()[0], "voice")
    assert stage.shown_viewers() == ("voice",)
    assert shown_parts() == (False, True)
    assert not stage.voice.isVisibleTo(panel) and stage.voice_karaoke.isVisibleTo(panel)


def test_the_voice_without_lyrics_opens_in_roll_and_karaoke_says_there_are_no_lyrics(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "band")
    (root / "Transcription" / "lyrics" / "lyrics.json").unlink()
    open_voice(qtbot, window, root)
    stage = window.work_view.stage
    options, notice = stage.voice_options, bar(window, "voice").notice_label
    assert options.notes_button.isChecked() and not options.karaoke_button.isChecked()
    assert not stage.voice_karaoke.isVisibleTo(stage.voice_panel)
    click(options.karaoke_button)
    assert stage.voice_karaoke.isVisibleTo(stage.voice_panel)
    assert notice.text() == "No lyrics yet: transcribe them from the Jobs panel"
    click(options.karaoke_button)
    assert notice.text() == ""


def test_the_palette_actions_change_the_voice_mode(qtbot, window, tmp_path):
    open_voice(qtbot, window, make_song_work(tmp_path / "band"))
    stage = window.work_view.stage
    window.actions_by_id["voice_mode_karaoke"].trigger()
    assert not stage.voice_options.notes_button.isChecked() and stage.voice_options.karaoke_button.isChecked()
    assert window.actions_by_id["voice_mode_karaoke"].isChecked()
    assert not window.actions_by_id["voice_mode_both"].isChecked()
    window.actions_by_id["voice_mode_roll"].trigger()
    assert not stage.voice_karaoke.isVisibleTo(stage.voice_panel)


def fill_rows(image: QImage, color: QColor) -> list[int]:
    rows = []
    for y in range(image.height()):
        for x in range(0, image.width(), 2):
            pixel = image.pixelColor(x, y)
            if (abs(pixel.red() - color.red()) + abs(pixel.green() - color.green())
                    + abs(pixel.blue() - color.blue()) < 40):
                rows.append(y)
                break
    return rows


def fill_count(image: QImage, color: QColor) -> int:
    return sum(1 for y in range(image.height()) for x in range(image.width())
               if abs(image.pixelColor(x, y).red() - color.red()) + abs(image.pixelColor(x, y).green() - color.green())
               + abs(image.pixelColor(x, y).blue() - color.blue()) < 40)


def test_karaoke_keeps_the_current_line_centered_and_the_syllable_fills_with_time(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    choose_viewer(qtbot, window, "piano", "karaoke")
    assert stage.shown_viewers() == ("karaoke",)
    assert bar(window, "karaoke").viewer_button.text() == "Karaoke"
    karaoke = stage.karaoke
    assert [line.text for line in karaoke.lines] == ["the moon", "rises", "today"]
    assert bar(window, "karaoke").notice_label.text() == ""
    clock = view.controller.clock
    view.controller.seek(5.8)
    assert clock.now() == pytest.approx(5.8, abs=0.05)
    fill = QColor(KaraokeStyle().fill_color)
    early = scene_image(karaoke)
    rows = fill_rows(early, fill)
    assert rows and abs((min(rows) + max(rows)) / 2 - karaoke.height() / 2) < 10
    view.controller.seek(6.2)
    later = scene_image(karaoke)
    assert fill_count(later, fill) > fill_count(early, fill)
    assert window.actions_by_id["toggle_karaoke"].isChecked()


def set_spin(spin: QSpinBox, value: int) -> None:
    """Types the value in the field like a person: selects it entirely, types and confirms."""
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


def test_the_karaoke_settings_are_saved_in_the_app_and_reset_returns_to_factory(qtbot, tmp_path, monkeypatch):
    root = make_song_work(tmp_path / "band")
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
    choose_viewer(qtbot, reopened, "piano", "karaoke")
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


def test_the_alto_sax_reads_at_written_or_concert_pitch(qtbot, window, tmp_path):
    root = make_song_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    choose_viewer(qtbot, window, "piano", "staff")
    choose_part(qtbot, window, "staff", "other")
    # The work's `other` holds no named instrument: it is one track with that name.
    assert bar(window, "staff").part_button.text() == "Unidentified instruments"
    options = stage.staff_pitch_options
    qtbot.waitUntil(lambda: options.pitch_control.button("written").isEnabled(), timeout=15000)
    assert options.pitch_control.current() == "written"
    assert stage.score_view.notes_view._transpose == 9
    reveal(options.pitch_control.button("concert"))
    click(options.pitch_control.button("concert"))
    assert stage.score_view.notes_view._transpose == 0
    assert read_view_file(root / "Transcription" / VIEW_FILE_NAME).viewer_options["staff"] == {"pitch": "concert"}
    choose_part(qtbot, window, "staff", "piano")
    assert not options.pitch_control.button("written").isEnabled()
    assert stage.score_view.notes_view._transpose == 0
    QApplication.processEvents()
    assert theme.ACCENT.isValid() and np.isfinite(view.controller.current_time())
