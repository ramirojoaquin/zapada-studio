"""Interface coherence: shortcuts and palette with matching names, chips that explain why they are
locked (Fingers, My voice). Real clicks on the work view."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS, SHORTCUTS_BY_ID
from zapada.app.tasks.jobs import JobQueue
from zapada.app.viewers.song_viewer_options import COLLAPSES_LAST_PROPERTY
from zapada.app.viewers.viewer_catalog import VOICE_VIEWER
from zapada.app.work.work_view import WorkView
from zapada.works.view_state import NOTES_MODES, NOTES_OWN

pytestmark = pytest.mark.usefixtures("english")


@pytest.fixture
def view(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    work_view = WorkView(JobQueue(), settings)
    qtbot.addWidget(work_view)
    work_view.resize(1500, 900)
    work_view.show()
    return work_view


def test_practice_shortcuts_have_consistent_names():
    expected = {
        "toggle_click": ("Metronome: on or off", "Shift+K"),
        "cycle_count_in": ("Count-in: none, 1 or 2 bars", "Ctrl+Shift+K"),
        "add_annotation": ("Add an annotation here", "Ctrl+Shift+M"),
        "toggle_fingering": ("Fingers on the piano: on or off", None),
    }
    for action_id, (label, key) in expected.items():
        spec = SHORTCUTS_BY_ID[action_id]
        assert spec.label == label
        if key:
            assert key in spec.keys[0]
    seen: list[str] = []
    for spec in SHORTCUTS:
        if not seen or seen[-1] != spec.menu:
            assert spec.menu not in seen, f"The group {spec.menu} shows up split"
            seen.append(spec.menu)
    assert "Practice" in seen


def test_fingers_blocked_without_hands_explains_why(view):
    toolbar = view.stage.roll_toolbar
    toolbar.set_has_hands(False)
    chip = toolbar.fingering_check
    assert not chip.isEnabled() and toolbar.is_fingering_blocked
    assert "no hand" in chip.toolTip()
    toolbar.set_has_hands(True)
    assert chip.isEnabled() and "no hand" not in chip.toolTip()


def test_my_voice_in_scroll_explains_and_with_one_click_goes_back_to_bars(view):
    options = view.stage.voice_options
    button = options.my_voice_button
    view.stage.notes_modes.choose(VOICE_VIEWER, NOTES_MODES[0])
    assert options.is_my_voice_blocked and not button.isChecked()
    assert "over the bars" in button.toolTip()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert view.stage.notes_modes.mode(VOICE_VIEWER) == NOTES_OWN
    assert not options.is_my_voice_blocked and button.isChecked()


def test_my_voice_is_the_last_chip_to_turn_icon_only(view):
    assert view.stage.voice_options.my_voice_button.property(COLLAPSES_LAST_PROPERTY) is True
