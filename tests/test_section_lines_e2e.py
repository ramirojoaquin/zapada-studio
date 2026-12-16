"""The lines of a section with real clicks on the whole window: Valves stacks one row per line with the
section and reads only 1 when the line is chosen in the Part menu, the voice viewer paints each line with its tone, and
in the
Tracks panel each line has M, S and volume under its section and can be chosen in Play along.

It uses the window and the clicks of test_stage_e2e and test_mix_ui_e2e (double player, no audio or models)."""
from __future__ import annotations

import functools
from pathlib import Path

import numpy as np
import pytest
import soundfile
import test_stage_e2e
from curated_work import write_stem_curation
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
from zapada.app.work.work_view import WorkView
from zapada.separation.curated_tracks import record_curation_decision
from zapada.separation.stems import read_manifest
from zapada.transcription.section_split import split_section
from zapada.transcription.track_notes import record_track, track_notes_file, write_track_notes
from zapada.works.view_state import StageSlot
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

# The fixtures of test_stage_e2e (the window and the automatic English), which pytest finds by name in the module.
english = test_stage_e2e.english
window = test_stage_e2e.window

SECTION = "other"
LINES = {"other~1": SECTION, "other~2": SECTION}


def make_trumpets_work(root: Path) -> Path:
    """The synthetic band work with `other` transcribed as a 2-voice trumpet and already split by the user into its 2
    lines."""
    make_band_work(root)
    paths = WorkPaths(root)
    write_stem_curation(paths, {stem.name: -6.0 for stem in read_manifest(paths.stems_manifest_file).stems})
    record_curation_decision(paths.curation_file, SECTION, "split")
    audio = tone(72, 4.0) + tone(64, 4.0)
    soundfile.write(paths.stems_dir / "trumpets.flac", np.stack([audio, audio], axis=1), SAMPLE_RATE)
    write_track_notes(track_notes_file(paths, SECTION), "track-other", two_voices(), None)
    record_track(paths, SECTION, {"source": "track-other", "instrument": "trumpet-bb", "engine": "basic-pitch",
                                  "origin": {"kind": "stem", "files": ["Transcription/stems/trumpets.flac"]}})
    assert split_section(paths, SECTION) == 2
    return root


def choose_viewer(qtbot, window, current: str, viewer: str) -> None:
    click(bar(window, current).viewer_button)
    menu = window.work_view.stage_slots.viewer_menu
    click_menu_action(qtbot, menu, menu.action_for(viewer))


def test_valves_stacks_the_section_lines_and_reads_a_single_one_from_the_part_menu(qtbot, window, tmp_path):
    root = make_trumpets_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    menu = open_part_menu(qtbot, window, "piano")
    assert {"other~1", "other~2"} <= set(menu.rows)
    # A split section is a group of the tree: it opens in the viewer of its instrument by itself.
    click_in_popup(menu.rows[SECTION])
    assert stage.slots == (StageSlot("valves", SECTION),)
    canvas = view.fingering.canvases["valves"]
    # The rows appear before their fingering lines (those are computed separately): both things are awaited.
    qtbot.waitUntil(lambda: len(canvas.rows) == 2 and all(len(row.line) == 8 for row in canvas.rows), timeout=15000)
    first, second = canvas.rows
    assert first.name.endswith(" 1") and second.name.endswith(" 2")
    assert first.line.steps[0].shown > second.line.steps[0].shown
    lane = canvas.row_rects()[1][1]
    with qtbot.waitSignal(canvas.seek_requested, timeout=2000):
        click(canvas, lane.center().toPoint())

    menu = open_part_menu(qtbot, window, "valves")
    click_in_popup(menu.rows["other~2"])
    assert stage.slots == (StageSlot("valves", "other~2"),)
    qtbot.waitUntil(lambda: not canvas.rows and len(view.fingering.line("valves")) == 8, timeout=15000)
    assert view.fingering.context("valves").instrument.id == "trumpet-bb"
    assert canvas.panel_state(0.2)[0] is not None


def test_the_voice_viewer_paints_each_line_of_the_section(qtbot, window, tmp_path):
    root = make_trumpets_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    menu = open_part_menu(qtbot, window, "piano")
    click_in_popup(menu.rows[SECTION])
    choose_viewer(qtbot, window, "valves", "voice")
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


def test_each_line_has_its_row_in_tracks_and_is_chosen_in_i_play(qtbot, mix_window, tmp_path):
    root = make_trumpets_work(tmp_path / "band")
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
        assert player.state.settings(track).is_muted and row.mute_button.isChecked()
        click(row.mute_button)
        click(row.solo_button)
        assert player.state.settings(track).is_soloed
        click(row.solo_button)
        assert not player.state.settings(track).is_soloed

    control, popover = view.mix.control, view.mix.popover
    click(control.switch)
    assert popover.isVisible()
    click(popover.track_carets["other"])
    click(popover.option("track:other~2"))
    assert player.state.your_part.track == "other~2" and popover.option("track:other~2").isChecked()
    popover.hide()
    click(control.switch)
    assert control.switch.isChecked() and player.state.is_your_part_enabled
