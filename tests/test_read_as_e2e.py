"""The "View as" picker with real clicks on the whole window: a track opened in its viewer is read as a flute from the
bar, as a violin, and the choice is saved per track in view.json and comes back when the work opens again.

It uses the window and the synthetic band work with its sax track (test_fingering_viewers_e2e); no audio or models."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QPushButton
from test_fingering_viewers_e2e import SAX_NOTES, make_sax_work
from test_stage_e2e import (  # noqa: F401
    bar,
    click,
    click_in_popup,
    click_menu_action,
    open_part_menu,
    open_work,
    open_work_in_part,
    window,
)

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.tasks.sound_packs import format_size
from zapada.app.ui.icons import icon as themed_icon
from zapada.app.viewers.winds.fingering_lines import OPTION_INSTRUMENT
from zapada.app.work.stage_bars import ViewerBar
from zapada.works.view_state import VIEW_FILE_NAME, StageSlot, read_view_file

pytestmark = pytest.mark.usefixtures("process_pool")


def choose_read_as(qtbot, window, viewer: str, group: str, instrument_id: str) -> None:
    """Opens "View as" of the bar of `viewer` and clicks the group and then the instrument."""
    click(bar(window, viewer).read_as_button)
    menu = window.work_view.stage_slots.read_as_menu
    qtbot.waitUntil(menu.isVisible)
    submenu = menu.group_menu(group)
    group_action = next(action for action in menu.actions() if action.data() == group)
    click_menu_action(qtbot, menu, group_action)
    qtbot.waitUntil(submenu.isVisible)
    entry = next(action for action in submenu.actions() if action.data() == instrument_id)
    click_menu_action(qtbot, submenu, entry)
    QTimer.singleShot(0, menu.close)


def test_the_view_as_picker_reads_a_track_as_a_flute_and_remembers_it(qtbot, window, tmp_path):
    root = make_sax_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["other"])
    assert stage.slots == (StageSlot("piano", "other"),)
    button = bar(window, "piano").read_as_button
    assert button.isVisible() and button.text() == "Alto saxophone"

    choose_read_as(qtbot, window, "piano", "winds", "flute")
    assert stage.slots == (StageSlot("woodwind", "other"),)
    assert bar(window, "woodwind").read_as_button.text() == "Flute"
    qtbot.waitUntil(lambda: len(view.fingering.line("woodwind")) == len(SAX_NOTES), timeout=15000)
    assert view.fingering.context("woodwind").instrument.id == "flute"
    assert view.fingering.option_widgets["woodwind"].instrument_combo.currentData() == "flute"
    saved = read_view_file(root / "Transcription" / VIEW_FILE_NAME)
    assert saved.read_as == {"other": "flute"}
    assert saved.viewer_options["woodwind"][OPTION_INSTRUMENT] == "flute"

    choose_read_as(qtbot, window, "woodwind", "strings", "violin")
    assert stage.slots == (StageSlot("violin", "other"),)
    assert bar(window, "violin").read_as_button.text() == "Violin"
    assert read_view_file(root / "Transcription" / VIEW_FILE_NAME).read_as == {"other": "violin"}

    choose_read_as(qtbot, window, "violin", "winds", "flute")
    view.close_work()
    open_work_in_part(qtbot, window, root, "other")
    assert stage.slots == (StageSlot("woodwind", "other"),)
    assert view.stage_slots.read_as == {"other": "flute"}
    assert bar(window, "woodwind").read_as_button.text() == "Flute"


def test_the_lane_view_as_button_opens_the_track_in_a_flute_viewer(qtbot, window, tmp_path):
    root = make_sax_work(tmp_path / "band")
    open_work(qtbot, window, root)
    view, stage_slots = window.work_view, window.work_view.stage_slots
    qtbot.waitUntil(lambda: "other" in view.multitrack.view.headers, timeout=15000)
    header = view.multitrack.view.headers["other"]
    assert header.read_as_button.isVisible()

    click(header.read_as_button)
    menu = stage_slots.read_as_menu
    qtbot.waitUntil(menu.isVisible)
    submenu = menu.group_menu("winds")
    click_menu_action(qtbot, menu, next(action for action in menu.actions() if action.data() == "winds"))
    qtbot.waitUntil(submenu.isVisible)
    click_menu_action(qtbot, submenu, next(action for action in submenu.actions() if action.data() == "flute"))
    QTimer.singleShot(0, menu.close)

    assert view.stage.isVisible() and view.requested_part_track == "other"
    assert stage_slots.slots == (StageSlot("woodwind", "other"),)
    assert bar(window, "woodwind").read_as_button.text() == "Flute"
    assert read_view_file(root / "Transcription" / VIEW_FILE_NAME).read_as == {"other": "flute"}


def download_button(window) -> QPushButton | None:
    buttons = [button for toast in window.toasts.toasts() for button in toast.findChildren(QPushButton)
               if button.text() == "Download"]
    return buttons[0] if buttons else None


def test_reading_a_track_as_an_instrument_without_its_pack_offers_the_download(qtbot, window, tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_SOUNDS_DIR", str(tmp_path / "sounds"))
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    renders_started = []
    monkeypatch.setattr(window.work_view, "_start_part_render", lambda: renders_started.append(True))
    root = make_sax_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["other"])
    monkeypatch.setattr(window.work_view, "_pending_mode", object())  # MIDI is about to sound
    renders_started.clear()

    choose_read_as(qtbot, window, "piano", "winds", "flute")
    qtbot.waitUntil(lambda: download_button(window) is not None)
    assert renders_started, "the parts are rendered again with the sound of the flute"
    assert [job for job in window.queue.jobs if job.stage == "install-sounds"] == []
    click(download_button(window))
    jobs = [job for job in window.queue.jobs if job.stage == "install-sounds"]
    assert [job.arguments for job in jobs] == [["install-sounds", "woodwinds"]]

    choose_read_as(qtbot, window, "woodwind", "winds", "oboe")
    assert download_button(window) is None, "the pack is offered once, and it is already coming down"
    for job in jobs:
        window.queue.cancel(job)


def test_settings_lists_the_packs_with_their_size_and_a_download_button(qtbot, window, tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_SOUNDS_DIR", str(tmp_path / "sounds"))
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    dialog = SettingsDialog(window.settings, window, sound_packs=window.sound_packs)
    qtbot.addWidget(dialog)
    dialog.show()
    rows = {row.pack.id: row for row in dialog.sound_packs_section.rows}
    assert set(rows) == {"woodwinds", "brass", "strings", "keys-and-mallets", "drums", "guitar", "bass", "double-bass",
                         "synth"}
    assert format_size(rows["woodwinds"].pack.size) in rows["woodwinds"].name_label.text()
    assert rows["woodwinds"].button.text() == "Download" and rows["woodwinds"].status_label.text() == "Not downloaded"
    click(rows["woodwinds"].button)
    jobs = [job for job in window.queue.jobs if job.stage == "install-sounds"]
    assert [job.arguments for job in jobs] == [["install-sounds", "woodwinds"]]
    assert rows["woodwinds"].status_label.text() == "Downloading..." and not rows["woodwinds"].button.isEnabled()
    window.queue.cancel(jobs[0])


def test_the_view_as_chip_keeps_only_its_icon_when_it_repeats_the_part_or_the_viewer(qtbot):
    viewer_bar = ViewerBar()
    qtbot.addWidget(viewer_bar)
    viewer_bar.resize(900, 40)
    viewer_bar.show()
    icon = themed_icon("ph.music-notes")
    viewer_bar.set_part("Piano", icon)
    viewer_bar.set_viewer("Piano", icon)
    viewer_bar.set_read_as("Piano", icon)
    assert viewer_bar.read_as_button.is_icon_only()
    assert viewer_bar.read_as_button.shown_tooltip().startswith("Piano")
    with qtbot.waitSignal(viewer_bar.read_as_requested):
        click(viewer_bar.read_as_button)

    viewer_bar.set_read_as("Flute", icon)
    assert not viewer_bar.read_as_button.is_icon_only()
    assert viewer_bar.read_as_button.text() == "Flute"
