"""Split and Join of a family from the header of its multitrack lane, with the same commands and wording as the Tracks
panel row, end to end with real clicks on the main window: split, join and split again from the lane, from the panel
and crossing both, over a family the user joined, one the rule splits by itself and one the user split. Each step
checks the tree (rows), the lanes and the gains, and what is saved as the person's decision."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from curated_work import read_decisions, write_curation
from mix_work import make_mix_work
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from test_curated_tracks_e2e import choose_menu_action, controller, panel, rows
from test_family_split_e2e import MEMBERS, headers, queued, window  # noqa: F401
from test_mix_integration_e2e import TONES, open_band_work, open_tracks_panel
from test_mix_ui_e2e import click

pytestmark = pytest.mark.usefixtures("process_pool", "english")

FAMILY = "other/woodwind"
SECONDS = 20.0
SPLIT, JOIN = "Split into instruments", "Join its instruments into one track"


def make_work(tmp_path: Path, monkeypatch, *, is_winds_split: bool | None, explained: float) -> Path:
    """`is_winds_split` None leaves the family to the rule: no decision of the person."""
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id="band-lane-split")
    write_curation(paths, SECONDS, explained=explained, is_winds_split=bool(is_winds_split))
    if is_winds_split is None:
        payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
        payload["user_decisions"] = []
        paths.curation_file.write_text(json.dumps(payload), encoding="utf-8")
    return paths.root


def choose_lane_action(qtbot, window, track: str, text: str) -> None:
    """Opens the menu of a lane header with one click and chooses the action with another, like a person."""
    header = window.work_view.multitrack.view.headers[track]
    click(header.options_button)
    menu = header.options_menu
    qtbot.waitUntil(menu.isVisible, timeout=2000)
    action = next(action for action in menu.actions() if action.text() == text)
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     menu.actionGeometry(action).center())


def assert_is_joined(qtbot, window) -> None:
    """One track: the panel row, the lane and the player's tracks of the family, none of its instruments."""
    assert FAMILY in rows(window) and not any(track in rows(window) for track in MEMBERS)
    qtbot.waitUntil(lambda: FAMILY in headers(window) and not headers(window) & set(MEMBERS), timeout=15000)
    assert not any(track in controller(window).mix_track_ids() for track in MEMBERS)
    assert not controller(window).curated_tracks().unit(FAMILY).is_split
    header = window.work_view.multitrack.view.headers[FAMILY]
    assert [command.menu_text for command in header.lane.curation_commands()] == [SPLIT]
    assert [command.menu_text for command in panel(window).row_commands(FAMILY)][:1] == [SPLIT]


def assert_is_split(qtbot, window) -> None:
    assert all(rows(window)[track].isVisible() for track in MEMBERS)
    qtbot.waitUntil(lambda: set(MEMBERS) <= headers(window), timeout=15000)
    assert all(track in controller(window).mix_track_ids() for track in MEMBERS)
    assert controller(window).curated_tracks().unit(FAMILY).is_split
    header = window.work_view.multitrack.view.headers[FAMILY]
    assert [command.menu_text for command in header.lane.curation_commands()] == [JOIN]
    assert [command.menu_text for command in panel(window).row_commands(FAMILY)][:1] == [JOIN]
    assert header.options_button.isVisible()


def assert_children_play_alone(window) -> None:
    """The solo of a lane of each instrument leaves only it sounding, with the mix gains."""
    for track in MEMBERS:
        lane = window.work_view.multitrack.view.headers[track]
        click(lane.solo_button)
        result = controller(window)._source_gains()
        assert result[track] == 1.0, result
        assert all(value == 0.0 for name, value in result.items() if name != track), result
        click(lane.solo_button)
    assert controller(window)._source_gains()["other"] == 1.0


def decisions(root: Path) -> list[tuple[str, str]]:
    return [(item["key"], item["action"]) for item in read_decisions(root)]


@pytest.fixture
def joined_work(tmp_path, monkeypatch) -> Path:
    return make_work(tmp_path, monkeypatch, is_winds_split=False, explained=0.74)


@pytest.fixture
def rule_split_work(tmp_path, monkeypatch) -> Path:
    return make_work(tmp_path, monkeypatch, is_winds_split=None, explained=0.95)


def test_split_join_and_split_again_from_the_lane_header(qtbot, window, joined_work, queued):
    open_band_work(qtbot, window, joined_work)
    open_tracks_panel(window)
    assert_is_joined(qtbot, window)
    choose_lane_action(qtbot, window, FAMILY, SPLIT)
    assert_is_split(qtbot, window)
    assert queued == list(MEMBERS)
    assert decisions(joined_work) == [(FAMILY, "split")]
    assert_children_play_alone(window)
    choose_lane_action(qtbot, window, FAMILY, JOIN)
    assert_is_joined(qtbot, window)
    assert decisions(joined_work) == [(FAMILY, "join")]
    choose_lane_action(qtbot, window, FAMILY, SPLIT)
    assert_is_split(qtbot, window)
    assert decisions(joined_work) == [(FAMILY, "split")]
    assert_children_play_alone(window)


def test_a_family_the_rule_splits_by_itself_is_joined_by_a_decision_that_wins_and_split_again(
        qtbot, window, rule_split_work, queued):
    open_band_work(qtbot, window, rule_split_work)
    open_tracks_panel(window)
    assert_is_split(qtbot, window)
    assert decisions(rule_split_work) == []
    choose_lane_action(qtbot, window, FAMILY, JOIN)
    assert_is_joined(qtbot, window)
    assert decisions(rule_split_work) == [(FAMILY, "join")]
    unit = controller(window).curated_tracks().unit(FAMILY)
    assert unit.is_split_by_rule and unit.split_decision == "join"
    choose_lane_action(qtbot, window, FAMILY, SPLIT)
    assert_is_split(qtbot, window)
    assert_children_play_alone(window)


def test_the_round_trip_crosses_the_panel_row_and_the_lane_header(qtbot, window, rule_split_work, queued):
    open_band_work(qtbot, window, rule_split_work)
    open_tracks_panel(window)
    assert_is_split(qtbot, window)
    choose_menu_action(qtbot, window, FAMILY, JOIN)
    assert_is_joined(qtbot, window)
    choose_lane_action(qtbot, window, FAMILY, SPLIT)
    assert_is_split(qtbot, window)
    choose_lane_action(qtbot, window, FAMILY, JOIN)
    assert_is_joined(qtbot, window)
    choose_menu_action(qtbot, window, FAMILY, SPLIT)
    assert_is_split(qtbot, window)
    assert_children_play_alone(window)
