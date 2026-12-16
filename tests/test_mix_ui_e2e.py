"""Tracks panel, Play along and work chips with real clicks and keys on the whole window.

The mix player is a double (tests/mix_player_double.py) with the player API: no test opens a sound device, and mpv runs
with ao=null because of the offscreen platform.
"""
from __future__ import annotations

import functools
import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest
from mix_player_double import FakeMixPlayer
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionSlider, QWidget
from test_curation_palette_e2e import run_from_palette
from ui_clicks import right_click

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.mixer import mix_view
from zapada.app.mixer.notes_button import NotesStatus, TrackTranscription
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus, StepProgress, StepStatus
from zapada.app.work import work_view as work_view_module
from zapada.app.work.work_view import WorkView
from zapada.audio.mix_state import (
    MixPreset,
    MixState,
    PartMode,
    TrackSettings,
    YourPart,
    load_mix_state,
    save_mix_state,
)
from zapada.audio.track_tree import CatalogInstrument
from zapada.errors import ErrorInfo
from zapada.transcription.notes_io import write_notes_file
from zapada.transcription.track_notes import record_track, track_notes_file, write_track_notes
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

FIXTURES = Path(__file__).parent / "fixtures"
LEFT = Qt.MouseButton.LeftButton
NOTES = [{"pitch": 60, "start": 1.0, "end": 1.8, "velocity": 80, "hand": "R"}]
# Instrument catalog entries with their real ids and names.
CATALOG = (
    CatalogInstrument("piano", "Piano", "keyboard"),
    CatalogInstrument("guitar-12-string", "12-string guitar", "fretted"),
    CatalogInstrument("violin", "Violin", "bowed"),
    CatalogInstrument("alto-sax", "Alto saxophone", "woodwind"),
    CatalogInstrument("flute", "Flute", "woodwind"),
    CatalogInstrument("trumpet", "Trumpet", "brass"),
    CatalogInstrument("harmonica", "Harmonica", "harmonica"),
    CatalogInstrument("drum-kit", "Drum kit", "percussion"),
    CatalogInstrument("soprano", "Soprano", "voice"),
    CatalogInstrument("staff", "Staff", "generic"),
)


@pytest.fixture(autouse=True)
def catalog(monkeypatch):
    monkeypatch.setattr(mix_view, "load_catalog", lambda: CATALOG)
    monkeypatch.setattr(work_view_module, "find_unreliable_reason", lambda kind, original_midi: None)


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "WorkView",
                        functools.partial(WorkView, mix_player_factory=lambda parent: FakeMixPlayer(parent)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    yield window
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


def make_band_work(root: Path, has_score: bool = True, mix: MixState | None = None) -> Path:
    """Copy of the band test work without the flac files: work.json, stems.json, notes of the separated piano and score.
    """
    transcription = root / "Transcription"
    (transcription / "midi").mkdir(parents=True)
    (transcription / "stems").mkdir()
    (transcription / "work.json").write_text(json.dumps({"title": "Test band", "duration": 10.0}),
                                             encoding="utf-8")
    shutil.copy(FIXTURES / "band-stems.json", transcription / "stems" / "stems.json")
    write_notes_file(transcription / "midi" / "piano-stem.notes.json", "piano-stem", NOTES, [])
    if has_score:
        (transcription / "score").mkdir()
        shutil.copy(FIXTURES / "two-hands.musicxml", transcription / "score" / "piano-stem.musicxml")
    if mix is not None:
        save_mix_state(WorkPaths(root), mix)
    return root


def make_piano_solo_work(root: Path) -> Path:
    transcription = root / "Transcription"
    (transcription / "midi").mkdir(parents=True)
    (transcription / "work.json").write_text(json.dumps({"title": "Piano solo", "duration": 10.0}), encoding="utf-8")
    write_notes_file(transcription / "midi" / "piano-stem.notes.json", "piano-stem", NOTES, [])
    return root


def open_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)


def click(widget: QWidget, position: QPoint | None = None) -> None:
    """Real click. The options just built show on the next turn of the event loop (as in the app)."""
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, position or widget.rect().center())


def drag_slider(slider, value: int) -> None:
    """Drags the slider handle to `value` with the mouse, like a person."""
    option = QStyleOptionSlider()
    slider.initStyleOption(option)
    style = slider.style()
    handle = style.subControlRect(QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, slider)
    groove = style.subControlRect(QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderGroove, slider)
    span = groove.width() - handle.width()
    fraction = (value - slider.minimum()) / (slider.maximum() - slider.minimum())
    target = QPoint(int(groove.x() + handle.width() / 2 + span * fraction), handle.center().y())
    QTest.mousePress(slider, LEFT, Qt.KeyboardModifier.NoModifier, handle.center())
    QTest.mouseMove(slider, target)
    QTest.mouseRelease(slider, LEFT, Qt.KeyboardModifier.NoModifier, target)


def mix(window):
    return window.work_view.mix


def player(window) -> FakeMixPlayer:
    return window.work_view.mix.player


def panel(window):
    return window.work_view.mix.panel


def open_tracks_panel(window) -> None:
    rail_button = window.work_view.sidebar._buttons["tracks"]
    if window.work_view.sidebar.current_page() != "tracks" or window.work_view.sidebar.is_collapsed():
        click(rail_button)
    assert window.work_view.sidebar.current_page() == "tracks" and not window.work_view.sidebar.is_collapsed()


def mixer_controls(window, track: str):
    """M, S and volume of a track: in its multitrack lane if it is a single track with one, otherwise in its row of
    the Tracks panel."""
    if panel(window).is_mixed_in_lane(track):
        return window.work_view.multitrack.view.headers[track]
    return panel(window).rows[track]


def expand_all(window) -> None:
    for parent in ("drums", "vocals"):
        button = panel(window).rows[parent].expand_button
        if not button.isChecked():
            click(button)


def saved_mix(root: Path) -> MixState:
    return load_mix_state(WorkPaths(root))


def press_key(widget: QWidget, key: Qt.Key) -> None:
    QTest.keyClick(widget, key)


# Header chips and Piano solo work


def test_band_work_shows_its_chips_rail_section_and_play_along(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    chips = mix(window).chips
    assert chips.tracks_chip.isVisible() and chips.tracks_chip.text() == "7 tracks"
    assert "Lead vocals" in chips.tracks_chip.toolTip() and "Drums" in chips.tracks_chip.toolTip()
    assert chips.notes_chip.isVisible() and chips.notes_chip.text() == "Notes: Piano"
    assert chips.score_chip.isVisible() and chips.score_chip.text() == "Score"
    assert window.work_view.sidebar._buttons["tracks"].isVisible()
    control = mix(window).control
    assert control.isVisible() and not control.switch.isChecked()
    assert control.part_button.text() == "Choose my part"
    # just opened everything sounds, with Play along off.
    assert player(window).state.is_your_part_enabled is False
    assert player(window).calls == [("open_mix", "band")]


def test_the_notes_chip_names_vocals_when_the_lead_vocals_have_notes(qtbot, window, tmp_path):
    """The vocals are transcribed in the lead vocals (lead_vocals): the chip names Vocals, as it does with the piano."""
    root = make_band_work(tmp_path / "band")
    paths = WorkPaths(root)
    write_track_notes(track_notes_file(paths, "lead_vocals"), "track-lead_vocals", NOTES, None)
    record_track(paths, "lead_vocals", {"instrument": "tenor", "notes": len(NOTES)})
    open_work(qtbot, window, root)
    assert mix(window).chips.notes_chip.text() == "Notes: Vocals, Piano"


def test_chips_open_the_tracks_panel_the_roll_and_the_score(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    view = window.work_view
    view.sidebar.show_page("markers")
    click(mix(window).chips.tracks_chip)
    assert view.sidebar.current_page() == "tracks" and not view.sidebar.is_collapsed()
    view.toggle_part("roll")
    assert not view.stage.visible_parts["roll"]
    click(mix(window).chips.notes_chip)
    assert view.stage.visible_parts["roll"]
    assert "staff" not in view.stage.shown_viewers()
    click(mix(window).chips.score_chip)
    assert "staff" in view.stage.shown_viewers()


def test_piano_solo_work_has_no_mixer_and_no_play_along(qtbot, window, tmp_path):
    open_work(qtbot, window, make_piano_solo_work(tmp_path / "solo"))
    view = window.work_view
    chips = mix(window).chips
    assert chips.tracks_chip.text() == "1 track" and "Separate instruments" in chips.tracks_chip.toolTip()
    assert chips.notes_chip.text() == "Notes: Piano" and not chips.score_chip.isVisible()
    assert not mix(window).control.isVisible()
    assert not view.sidebar._buttons["tracks"].isVisible()
    assert view.sidebar.current_page() != "tracks"
    view.sidebar.show_page("tracks")
    assert view.sidebar.current_page() != "tracks"
    calls_before = list(player(window).calls)
    for action_id in ("show_tracks", "toggle_play_along", "show_play_along", "mix_without_my_part", "optimize_mix"):
        with qtbot.waitSignal(view.message_posted) as message:
            window.actions_by_id[action_id].trigger()
        assert "single track" in message.args[0]
    assert player(window).calls == calls_before
    assert not mix(window).popover.isVisible()
    click(chips.tracks_chip)
    assert view.sidebar.current_page() == "work"


def test_a_band_work_after_a_piano_solo_brings_the_mixer_back(qtbot, window, tmp_path):
    open_work(qtbot, window, make_piano_solo_work(tmp_path / "solo"))
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    assert mix(window).control.isVisible() and window.work_view.sidebar._buttons["tracks"].isVisible()
    open_tracks_panel(window)
    assert len(panel(window).rows) == 14


# Tracks panel: rows, children, shortcuts and optimize


def test_t_opens_and_closes_the_tracks_panel(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    sidebar = window.work_view.sidebar
    sidebar.show_page("markers")
    window.activateWindow()
    press_key(window.work_view, Qt.Key.Key_T)
    assert sidebar.current_page() == "tracks" and not sidebar.is_collapsed()
    press_key(window.work_view, Qt.Key.Key_T)
    assert sidebar.is_collapsed()
    press_key(window.work_view, Qt.Key.Key_T)
    assert not sidebar.is_collapsed()
    assert list(sidebar.pages()) == ["tracks", "loops", "markers", "annotations", "practice", "audio", "work", "export"]


def test_every_row_mutes_solos_and_sets_its_volume_with_real_clicks(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band")
    open_work(qtbot, window, root)
    open_tracks_panel(window)
    expand_all(window)
    rows = panel(window).rows
    assert tuple(rows) == ("vocals", "lead_vocals", "backing_vocals", "drums", "kick", "snare", "toms", "hi_hat",
                           "ride", "crash", "bass", "guitar", "piano", "other")
    # The tracks with a lane are mixed from their header in the multitrack; the others, from their row.
    lane_tracks = set(panel(window).lane_tracks)
    assert lane_tracks == {"lead_vocals", "backing_vocals", "drums", "bass", "guitar", "piano", "other"}
    for track, row in rows.items():
        panel(window).scroll.ensureWidgetVisible(row)
        controls = mixer_controls(window, track)
        row_controls = (row.mute_button, row.solo_button, row.volume)
        # A group keeps them in its row too (its children fold there), even with a lane of its own: the drums.
        if track in lane_tracks and track != "drums":
            assert all(control.isHidden() for control in row_controls)
            row_controls = ()
        else:
            assert not any(control.isHidden() for control in row_controls)
        # All the row controls fit in the sidebar width (nothing is clipped).
        for control in (*row_controls, row.notes_button):
            assert not control.visibleRegion().isEmpty() and control.visibleRegion().boundingRect() == control.rect()
        click(controls.mute_button)
        assert player(window).state.settings(track).is_muted and controls.mute_button.isChecked()
        click(controls.mute_button)
        assert not player(window).state.settings(track).is_muted and not controls.mute_button.isChecked()
        click(controls.solo_button)
        assert player(window).state.settings(track).is_soloed and controls.solo_button.isChecked()
        assert panel(window).presets.current() == ""
        right_click(controls.solo_button)
        assert not player(window).state.settings(track).is_soloed
        drag_slider(controls.volume.slider, 40)
        assert abs(player(window).state.settings(track).volume_percent - 40) <= 2
        assert ("set_track_volume_percent", track, controls.volume.slider.value()) in player(window).calls
        right_click(controls.volume.slider)
        assert player(window).state.settings(track).volume_percent == 100 and controls.volume.slider.value() == 100
        click(controls.mute_button)
        right_click(controls.mute_button)
        assert not player(window).state.settings(track).is_muted
    qtbot.waitUntil(lambda: saved_mix(root).expanded == ["vocals", "drums"], timeout=3000)


def test_level_meters_follow_the_player(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    open_tracks_panel(window)
    player(window).track_levels_changed.emit({"kick": 0.8, "snare": 0.3, "bass": 0.5})
    rows = panel(window).rows
    assert rows["kick"].volume.meter.level == pytest.approx(0.8)
    assert rows["drums"].volume.meter.level == pytest.approx(0.8)
    assert rows["bass"].volume.meter.level == pytest.approx(0.5)
    assert rows["piano"].volume.meter.level == 0.0


def test_drums_and_vocals_expand_and_muting_the_parent_mutes_the_children(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    open_tracks_panel(window)
    rows = panel(window).rows
    assert rows["drums"].detail_label.text() == "6 pieces" and rows["vocals"].detail_label.text() == "Lead and backing"
    assert not rows["kick"].isVisible() and not rows["lead_vocals"].isVisible()
    assert rows["bass"].expand_button is None
    click(rows["drums"].expand_button)
    assert all(rows[piece].isVisible() for piece in ("kick", "snare", "toms", "hi_hat", "ride", "crash"))
    click(rows["vocals"].expand_button)
    assert rows["lead_vocals"].isVisible() and rows["backing_vocals"].isVisible()
    drums = mixer_controls(window, "drums")
    click(drums.mute_button)
    for piece in ("kick", "snare", "toms", "hi_hat", "ride", "crash"):
        assert rows[piece].mute_button.isChecked() and not rows[piece].mute_button.isEnabled()
        assert rows[piece].mute_button.property("inherited")
        assert not player(window).state.tracks.get(piece, TrackSettings()).is_muted
    click(drums.mute_button)
    click(rows["kick"].mute_button)
    assert rows["kick"].mute_button.isChecked() and not rows["snare"].mute_button.isChecked()
    assert not drums.mute_button.isChecked()
    click(rows["drums"].expand_button)
    assert not rows["kick"].isVisible()


def test_notes_button_shows_the_roll_and_offers_to_transcribe_a_track_without_notes(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band")
    open_work(qtbot, window, root)
    open_tracks_panel(window)
    view = window.work_view
    rows = panel(window).rows
    assert rows["piano"].notes_button.isEnabled() and rows["piano"].detail_label.text() == "Notes ready"
    assert rows["piano"].notes_button.state.status == NotesStatus.HAS_NOTES
    for track in ("lead_vocals", "drums", "bass", "guitar", "other"):
        assert rows[track].notes_button.isEnabled()
        assert rows[track].notes_button.state.status == NotesStatus.CAN_TRANSCRIBE
        assert rows[track].notes_button.toolTip().startswith("Transcribe this track")
    # Vocals are transcribed as lead and backing, and the drums whole: their pieces are not parts.
    for track in ("vocals", "kick"):
        assert not rows[track].notes_button.isEnabled() and "No notes yet" in rows[track].notes_button.toolTip()
    view.toggle_part("roll")
    with qtbot.waitSignal(view.message_posted):
        click(rows["piano"].notes_button)
    assert view.stage.visible_parts["roll"]

    # Transcribing the bass from its row: the job enters the queue and the button shows its progress and its end. The
    # queue does not start processes: the test makes the job say what the CLI would say.
    window.queue._schedule = lambda: None
    try:
        transcribe_bass_from_its_row(qtbot, window, root)
    finally:
        for job in window.queue.jobs:
            job.status = JobStatus.CANCELLED if job.is_active else job.status


def transcribe_bass_from_its_row(qtbot, window, root: Path) -> None:
    view = window.work_view
    rows = panel(window).rows
    with qtbot.waitSignal(view.message_posted) as message:
        click(rows["bass"].notes_button)
    assert message.args[0] == "Transcribing Bass: follow it in the Jobs panel"
    job = window.queue.active_track_job(root, "bass")
    assert job is not None and job.arguments[-4:] == ["--instrument", "bass-4-string", "--instrument-choice",
                                                      "suggested"]
    button = rows["bass"].notes_button
    assert button.state == TrackTranscription(NotesStatus.TRANSCRIBING)
    assert button.toolTip() == "Transcribing: waiting for its turn in the Jobs panel"
    job.status = JobStatus.RUNNING
    job.steps = [StepProgress("check-track", weight=1.0, status=StepStatus.DONE),
                 StepProgress("transcribe", weight=1.0, status=StepStatus.RUNNING)]
    window.queue.job_changed.emit(job)
    assert button.state.fraction == pytest.approx(0.5) and button.toolTip() == "Transcribing: 50%"
    install_language("es")
    assert button.toolTip() == "Transcribiendo: 50%"
    install_language("en")
    job.status, job.error = JobStatus.FAILED, ErrorInfo("track-silent", {"track": "bass"})
    job.finished_wall = datetime.now()
    window.queue.job_finished.emit(job)
    assert button.state.status == NotesStatus.FAILED and button.isEnabled()
    tooltip = button.toolTip()
    assert tooltip.startswith("The transcription failed: ") and tooltip.endswith("Click to try again.")
    click(button)
    retry = window.queue.active_track_job(root, "bass")
    assert retry is not None and retry is not job and button.state.status == NotesStatus.TRANSCRIBING
    paths = WorkPaths(root)
    write_track_notes(track_notes_file(paths, "bass"), "track-bass", NOTES, None)
    retry.status, retry.finished_wall = JobStatus.DONE, datetime.now()
    window.queue.job_finished.emit(retry)
    assert rows_now(window)["bass"].notes_button.state.status == NotesStatus.HAS_NOTES
    with qtbot.waitSignal(view.message_posted) as message:
        click(rows_now(window)["bass"].notes_button)
    assert message.args[0] == "Notes of Bass on the stage"


def rows_now(window):
    """The current rows: when a job ends the panel is rebuilt with the new notes."""
    return panel(window).rows


def test_presets_without_a_part_open_play_along_and_then_set_the_mix(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band")
    open_work(qtbot, window, root)
    open_tracks_panel(window)
    presets = panel(window).presets
    assert presets.current() == MixPreset.ALL
    assert panel(window).source_label.text() == "Playing the original recording"
    with qtbot.waitSignal(window.work_view.message_posted) as message:
        click(presets.button(MixPreset.WITHOUT_MY_PART))
    assert message.args[0] == "Choose your part first."
    popover = mix(window).popover
    assert popover.isVisible() and presets.current() == MixPreset.ALL
    click(popover.option("track:bass"))
    popover.hide()
    click(presets.button(MixPreset.ONLY_MY_PART))
    assert player(window).state.tracks == {"bass": TrackSettings(is_soloed=True)}
    assert presets.current() == MixPreset.ONLY_MY_PART
    assert panel(window).source_label.text() == (
        "The mix of the tracks plays. M, S and volume of each track are in its lane.")
    click(presets.button(MixPreset.WITHOUT_MY_PART))
    assert player(window).state.is_your_part_enabled and presets.current() == MixPreset.WITHOUT_MY_PART
    assert mix(window).control.switch.isChecked()
    assert panel(window).rows["bass"].mine_badge.isVisible()
    assert panel(window).rows["bass"].detail_label.text() == "Muted: you play it"
    click(presets.button(MixPreset.ALL))
    assert not player(window).state.is_your_part_enabled and presets.current() == MixPreset.ALL
    click(presets.button(MixPreset.ONLY_MY_PART))
    right_click(presets)
    assert player(window).state.tracks == {} and presets.current() == MixPreset.ALL
    qtbot.waitUntil(lambda: saved_mix(root).your_part.track == "bass", timeout=3000)


def test_preset_actions_are_in_the_palette_and_marked(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    actions = window.actions_by_id
    for action_id in ("show_tracks", "toggle_play_along", "show_play_along", "mix_all", "mix_without_my_part",
                      "mix_only_my_part", "optimize_mix"):
        assert action_id in actions
    mix(window).choose_part(mix_view.PartChoice("guitar"))
    actions["mix_only_my_part"].trigger()
    assert player(window).state.tracks == {"guitar": TrackSettings(is_soloed=True)}
    assert actions["mix_only_my_part"].isChecked() and not actions["mix_all"].isChecked()
    actions["mix_without_my_part"].trigger()
    assert actions["toggle_play_along"].isChecked() and actions["mix_without_my_part"].isChecked()
    actions["mix_all"].trigger()
    assert actions["mix_all"].isChecked() and not actions["toggle_play_along"].isChecked()


def test_optimize_runs_and_says_when_the_file_no_longer_matches(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    open_tracks_panel(window)
    tracks_panel = panel(window)
    assert tracks_panel.optimize_button.text() == "Optimize"
    click(tracks_panel.optimize_button)
    assert player(window).optimize_count == 1
    assert tracks_panel.optimize_button.text() == "Optimizing..." and not tracks_panel.optimize_button.isEnabled()
    player(window).optimize_ready.emit()
    assert tracks_panel.optimize_button.text() == "Optimized" and tracks_panel.optimize_button.isEnabled()
    assert "rendered file" in tracks_panel.optimize_status.text()
    with qtbot.waitSignal(window.work_view.message_posted) as message:
        player(window).optimize_invalidated.emit()
    assert "no longer matches" in message.args[0]
    assert tracks_panel.optimize_notice.isVisible() and tracks_panel.optimize_button.text() == "Optimize again"
    window.actions_by_id["optimize_mix"].trigger()
    assert player(window).optimize_count == 2 and tracks_panel.optimize_button.text() == "Optimizing..."
    player(window).optimize_stopped.emit()
    assert tracks_panel.optimize_button.text() == "Optimize" and tracks_panel.optimize_button.isEnabled()


def test_optimize_with_nothing_to_render_says_why_and_stays_idle(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    open_tracks_panel(window)
    player(window).is_optimize_possible = False
    with qtbot.waitSignal(window.work_view.message_posted) as message:
        click(panel(window).optimize_button)
    assert "original recording is playing" in message.args[0]
    assert panel(window).optimize_button.text() == "Optimize" and panel(window).optimize_button.isEnabled()


# Play along: switch, panel, mode, guide and keys


def test_switch_without_a_part_opens_the_panel_and_turns_on_after_choosing(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band")
    open_work(qtbot, window, root)
    control = mix(window).control
    popover = mix(window).popover
    click(control.switch)
    assert popover.isVisible() and not control.switch.isChecked()
    assert player(window).state.is_your_part_enabled is False
    click(popover.option("track:piano"))
    assert player(window).state.your_part.track == "piano" and popover.option("track:piano").isChecked()
    assert control.part_button.text() == "Piano: muted"
    popover.hide()
    click(control.switch)
    assert control.switch.isChecked() and player(window).state.is_your_part_enabled
    right_click(control.switch)
    assert not control.switch.isChecked() and not player(window).state.is_your_part_enabled
    click(control.switch)
    click(control.part_button)
    assert popover.isVisible()
    click(popover.option("none"))
    assert player(window).state.your_part.track is None and not player(window).state.is_your_part_enabled
    assert control.part_button.text() == "Choose my part" and not control.switch.isChecked()
    qtbot.waitUntil(lambda: saved_mix(root).your_part.track is None, timeout=3000)


def test_mode_and_guide_level_with_real_clicks_and_right_click_defaults(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band")
    open_work(qtbot, window, root)
    control = mix(window).control
    popover = mix(window).popover
    click(control.part_button)
    click(popover.option("track:guitar"))
    assert popover.mode.current() == PartMode.MUTED
    click(popover.mode.button(PartMode.GUIDE))
    assert player(window).state.your_part.mode == PartMode.GUIDE
    assert popover.guide_option.text() == "Low guide 20 %" and control.part_button.text() == "Guitar: guide 20 %"
    drag_slider(popover.guide_slider, 35)
    percent = player(window).state.your_part.guide_percent
    assert abs(percent - 35) <= 2 and popover.guide_value.text() == f"{percent} %"
    drag_slider(popover.guide_slider, 0)
    assert player(window).state.your_part.guide_percent == 5
    drag_slider(popover.guide_slider, 80)
    assert player(window).state.your_part.guide_percent == 50
    right_click(popover.guide_slider)
    assert player(window).state.your_part.guide_percent == 20 and popover.guide_slider.value() == 20
    right_click(popover.mode)
    assert player(window).state.your_part.mode == PartMode.MUTED
    click(popover.mode.button(PartMode.GUIDE))
    qtbot.waitUntil(lambda: saved_mix(root).your_part.mode == PartMode.GUIDE, timeout=3000)
    popover.hide()
    click(control.switch)
    open_tracks_panel(window)
    assert panel(window).rows["guitar"].detail_label.text() == "Low guide, 20 %"


def test_keys_1_to_6_choose_a_track_and_y_toggles_inside_the_panel(qtbot, window, tmp_path):
    """The keys number the rows in sight: the families closed, then Vocals open with its 2 voices."""
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    popover = mix(window).popover
    click(mix(window).control.part_button)
    numbered = ("vocals", "drums", "bass", "guitar", "piano", "other")
    for number, track in enumerate(numbered, start=1):
        assert popover.option(f"track:{track}").text().endswith(str(number))
        press_key(popover, Qt.Key(Qt.Key.Key_0 + number))
        assert player(window).state.your_part.track == track
        assert popover.option(f"track:{track}").isChecked()
    press_key(popover, Qt.Key.Key_7)
    assert player(window).state.your_part.track == "other"
    click(popover.track_carets["vocals"])
    numbered = ("vocals", "lead_vocals", "backing_vocals", "drums", "bass", "guitar")
    for number, track in enumerate(numbered, start=1):
        assert popover.option(f"track:{track}").text().endswith(str(number))
    assert not popover.option("track:piano").text().endswith("7")
    press_key(popover, Qt.Key.Key_3)
    assert player(window).state.your_part.track == "backing_vocals"
    press_key(popover, Qt.Key.Key_4)
    press_key(popover, Qt.Key.Key_Y)
    assert player(window).state.is_your_part_enabled and mix(window).control.switch.isChecked()
    press_key(popover, Qt.Key.Key_Y)
    assert not player(window).state.is_your_part_enabled
    # With the search box focused, the keys are text.
    popover.search.setFocus()
    press_key(popover.search, Qt.Key.Key_2)
    assert popover.search.text() == "2" and player(window).state.your_part.track == "drums"


def test_play_along_lists_each_family_once_and_its_caret_opens_the_children(qtbot, window, tmp_path):
    """Vocals and Drums appear once, closed; the caret shows the drum pieces indented under Drums. Drums is the whole
    kit and Snare only the snare."""
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    popover = mix(window).popover
    click(mix(window).control.part_button)
    assert "track:snare" not in popover.options and "track:lead_vocals" not in popover.options
    click(popover.option("track:drums"))
    assert player(window).state.your_part.track == "drums"
    click(popover.track_carets["drums"])
    assert popover.track_carets["drums"].isChecked()
    snare = popover.option("track:snare")
    assert snare.text().startswith("Snare") and snare.parentWidget().layout().contentsMargins().left() > 0
    click(snare)
    assert player(window).state.your_part.track == "snare" and popover.option("track:snare").isChecked()
    assert not popover.option("track:drums").isChecked()
    texts = [button.text().split("    ")[0] for button in popover.options.values()]
    assert texts.count("Vocals") == 1 and texts.count("Drums") == 1
    click(popover.track_carets["drums"])
    assert "track:snare" not in popover.options
    assert player(window).state.your_part.track == "snare"


def test_y_toggles_play_along_from_the_window(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    window.activateWindow()
    press_key(window.work_view, Qt.Key.Key_Y)
    assert mix(window).popover.isVisible() and not player(window).state.is_your_part_enabled
    press_key(mix(window).popover, Qt.Key.Key_4)
    mix(window).popover.hide()
    window.activateWindow()
    press_key(window.work_view, Qt.Key.Key_Y)
    assert player(window).state.is_your_part_enabled and mix(window).control.switch.isChecked()
    assert window.actions_by_id["toggle_play_along"].isChecked()
    press_key(window.work_view, Qt.Key.Key_Y)
    assert not player(window).state.is_your_part_enabled


def test_families_search_and_an_instrument_inside_other(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band")
    open_work(qtbot, window, root)
    popover = mix(window).popover
    click(mix(window).control.part_button)
    families = [key for key in popover.options if key.startswith("family:")]
    assert len(families) == 9
    assert popover.option("family:woodwind").text().endswith("2")
    assert popover.option("family:bowed").text().endswith("1")
    assert popover.option("family:voice").text().endswith("1")
    assert "instrument:flute" not in popover.options
    click(popover.option("family:woodwind"))
    assert "instrument:flute" in popover.options and "instrument:alto-sax" in popover.options
    click(popover.option("family:woodwind"))
    assert "instrument:flute" not in popover.options
    popover.search.setFocus()
    QTest.keyClicks(popover.search, "VIOLIN")
    assert "instrument:violin" in popover.options and "instrument:flute" not in popover.options
    popover.search.clear()
    QTest.keyClicks(popover.search, "saxo")
    sax = popover.option("instrument:alto-sax")
    # This work's `other` holds no named instrument, so it is a track of its own and the sax sounds inside it.
    assert "Sounds inside Unidentified instruments" in sax.text()
    click(sax)
    assert player(window).state.your_part.track == "other"
    assert popover.notice.isVisible() and "it sounds inside Unidentified instruments" in popover.notice.text()
    assert mix(window).control.part_button.text() == "Alto saxophone: muted"
    popover.search.clear()
    qtbot.waitUntil(lambda: saved_mix(root).your_part.instrument == "alto-sax", timeout=3000)
    QTest.keyClicks(popover.search, "12-string")
    twelve = popover.option("instrument:guitar-12-string")
    assert "Its own track: Guitar" in twelve.text()
    click(twelve)
    assert player(window).state.your_part.track == "guitar" and not popover.notice.isVisible()
    popover.search.clear()
    QTest.keyClicks(popover.search, "bass")
    assert "track:bass" in popover.options


def test_saved_mix_is_restored_on_the_player_when_the_work_opens(qtbot, window, tmp_path):
    saved = MixState(tracks={"drums": TrackSettings(volume_percent=60, is_muted=True),
                             "kick": TrackSettings(is_soloed=True)},
                     expanded=["drums"], your_part=YourPart("other", PartMode.GUIDE, 30, "alto-sax"),
                     is_your_part_enabled=True)
    root = make_band_work(tmp_path / "band", mix=saved)
    open_work(qtbot, window, root)
    state = player(window).state
    assert state.tracks["drums"] == TrackSettings(60, True, False) and state.tracks["kick"].is_soloed
    assert state.your_part.track == "other" and state.your_part.mode == PartMode.GUIDE
    assert state.your_part.guide_percent == 30 and state.is_your_part_enabled
    open_tracks_panel(window)
    rows = panel(window).rows
    assert rows["drums"].is_expanded() and rows["kick"].isVisible()
    assert rows["drums"].volume.slider.value() == 60 and rows["drums"].mute_button.isChecked()
    assert mix(window).control.part_button.text() == "Alto saxophone: guide 30 %"
    click(mix(window).control.part_button)
    assert mix(window).popover.mode.current() == PartMode.GUIDE and mix(window).popover.guide_slider.value() == 30


def test_closing_the_work_saves_a_pending_change(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band")
    open_work(qtbot, window, root)
    open_tracks_panel(window)
    click(mixer_controls(window, "bass").mute_button)
    window.show_library()
    assert saved_mix(root).tracks["bass"].is_muted


def test_spanish_texts(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    install_language("es")
    assert mix(window).chips.tracks_chip.text() == "7 pistas"
    assert mix(window).chips.notes_chip.text() == "Notas: Piano"
    assert mix(window).chips.score_chip.text() == "Partitura"
    assert mix(window).control.label.text() == "Yo toco"
    assert mix(window).control.part_button.text() == "Elegir mi parte"
    open_tracks_panel(window)
    assert panel(window).presets.button(MixPreset.WITHOUT_MY_PART).text() == "Sin mi parte"
    assert panel(window).rows["drums"].name_label.text() == "Batería"
    assert panel(window).rows["drums"].detail_label.text() == "6 piezas"


def test_the_play_along_button_names_the_part_in_the_current_language(qtbot, window, tmp_path):
    """The Play along button names the part in the current language, also if the language changes with the work open:
    the track name and the chosen instrument name are rebuilt like the rest of the text."""
    saved = MixState(your_part=YourPart("lead_vocals", PartMode.MUTED, 20, None), is_your_part_enabled=True)
    open_work(qtbot, window, make_band_work(tmp_path / "band", mix=saved))
    control = mix(window).control
    assert control.part_button.text() == "Lead vocals: muted"
    install_language("es")
    assert control.part_button.text() == "Voz principal: silenciada"
    click(control.part_button)
    popover = mix(window).popover
    QTest.keyClicks(popover.search, "saxo")
    click(popover.option("instrument:alto-sax"))
    popover.hide()
    assert control.part_button.text() == "Saxo alto: silenciada"
    install_language("en")
    assert control.part_button.text() == "Alto saxophone: muted"


# Mixer undo and redo


def press_shortcut(window, key: Qt.Key, modifiers: Qt.KeyboardModifier) -> str | None:
    """A real shortcut on the window; returns what the status bar reported, if anything."""
    messages: list[str] = []
    window.work_view.message_posted.connect(messages.append)
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    QTest.keyClick(window.work_view, key, modifiers)
    window.work_view.message_posted.disconnect(messages.append)
    return messages[-1] if messages else None


CONTROL = Qt.KeyboardModifier.ControlModifier
CONTROL_SHIFT = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier


def test_ctrl_z_undoes_presets_and_mixer_changes_and_ctrl_shift_z_redoes_them(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band", mix=MixState(your_part=YourPart("bass")))
    open_work(qtbot, window, root)
    open_tracks_panel(window)
    presets = panel(window).presets
    guitar, piano_controls, bass = (mixer_controls(window, track) for track in ("guitar", "piano", "bass"))
    click(guitar.mute_button)
    drag_slider(piano_controls.volume.slider, 40)
    piano = player(window).state.tracks["piano"]
    assert abs(piano.volume_percent - 40) <= 2
    edited = {"guitar": TrackSettings(is_muted=True), "piano": piano}
    assert player(window).state.tracks == edited
    click(presets.button(MixPreset.ONLY_MY_PART))
    assert player(window).state.tracks == {"bass": TrackSettings(is_soloed=True)}

    assert press_shortcut(window, Qt.Key.Key_Z, CONTROL) == "Mixer change undone"
    assert player(window).state.tracks == edited and presets.current() == ""
    assert guitar.mute_button.isChecked() and not bass.solo_button.isChecked()
    assert piano_controls.volume.slider.value() == piano.volume_percent
    # The whole volume drag is a single step.
    assert press_shortcut(window, Qt.Key.Key_Z, CONTROL) == "Mixer change undone"
    assert player(window).state.tracks == {"guitar": TrackSettings(is_muted=True)}
    assert piano_controls.volume.slider.value() == 100
    assert press_shortcut(window, Qt.Key.Key_Z, CONTROL) == "Mixer change undone"
    assert player(window).state.tracks == {} and not guitar.mute_button.isChecked()
    assert presets.current() == MixPreset.ALL
    assert press_shortcut(window, Qt.Key.Key_Z, CONTROL) == "Nothing to undo"

    assert press_shortcut(window, Qt.Key.Key_Z, CONTROL_SHIFT) == "Mixer change redone"
    assert player(window).state.tracks == {"guitar": TrackSettings(is_muted=True)}
    assert press_shortcut(window, Qt.Key.Key_Y, CONTROL) == "Mixer change redone"
    assert player(window).state.tracks == edited
    assert press_shortcut(window, Qt.Key.Key_Z, CONTROL_SHIFT) == "Mixer change redone"
    assert presets.current() == MixPreset.ONLY_MY_PART
    assert press_shortcut(window, Qt.Key.Key_Z, CONTROL_SHIFT) == "Nothing to redo"
    qtbot.waitUntil(lambda: saved_mix(root).tracks == {"bass": TrackSettings(is_soloed=True)}, timeout=3000)


def test_mixer_undo_is_in_the_palette_and_a_new_work_starts_without_history(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band")
    open_work(qtbot, window, root)
    open_tracks_panel(window)
    click(mixer_controls(window, "drums").mute_button)
    click(mixer_controls(window, "bass").solo_button)
    shown = run_from_palette(window, "undo", "Undo the last mixer change")
    assert {"Undo", "Undo the last mixer change", "Undo the last hand change"} <= set(shown)
    assert player(window).state.tracks == {"drums": TrackSettings(is_muted=True)}
    run_from_palette(window, "undo", "Undo")
    assert player(window).state.tracks == {}
    run_from_palette(window, "redo", "Redo the mixer change")
    assert player(window).state.tracks == {"drums": TrackSettings(is_muted=True)}

    open_work(qtbot, window, make_band_work(tmp_path / "other"))
    assert not mix(window).can_undo() and not mix(window).can_redo()
    assert press_shortcut(window, Qt.Key.Key_Z, CONTROL) == "Nothing to undo"
    install_language("es")
    assert press_shortcut(window, Qt.Key.Key_Z, CONTROL) == "No hay nada para deshacer"
    open_tracks_panel(window)
    click(mixer_controls(window, "drums").mute_button)
    assert press_shortcut(window, Qt.Key.Key_Z, CONTROL) == "Se deshizo el cambio del mezclador"
