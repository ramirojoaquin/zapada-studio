"""Statistics bar of the notes panel: counts, split by hand, range, duration, states, saving its visibility and the
style sheets of the spin boxes."""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtGui import QColor
from work_view_support import wait_for_notes

from zapada.app.i18n import install_language
from zapada.app.ui import style_sheet
from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT, HAND_UNKNOWN
from zapada.app.work import work_loader
from zapada.app.work.notes_statistics import NotesStatisticsBar, compute_statistics, format_duration, pitch_name
from zapada.app.work.stage_bars import RollToolbar
from zapada.works.view_state import DEFAULT_STATISTICS_VISIBLE, ViewSettings, read_view_file, write_view_file

AUDIO_NOTES = [
    {"pitch": 33, "start": 1.0, "end": 2.0, "velocity": 80, "hand": "L"},
    {"pitch": 45, "start": 2.0, "end": 3.0, "velocity": 80, "hand": "L"},
    {"pitch": 72, "start": 2.5, "end": 4.0, "velocity": 80, "hand": "R"},
    {"pitch": 84, "start": 5.0, "end": 66.0, "velocity": 80, "hand": "R"},
    {"pitch": 96, "start": 6.0, "end": 7.0, "velocity": 80, "hand": "R"},
    {"pitch": 60, "start": 8.0, "end": 9.0, "velocity": 80, "hand": "R"},
]
OMR_NOTES = AUDIO_NOTES[:2]


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


def make_work(root: Path) -> Path:
    transcription = root / "Transcripcion"
    (transcription / "midi").mkdir(parents=True)
    (transcription / "obra.json").write_text(json.dumps({"title": root.name, "duration": 70.0}), encoding="utf-8")
    for name, notes in (("audio", AUDIO_NOTES), ("omr", OMR_NOTES)):
        (transcription / "midi" / f"{name}.notes.json").write_text(
            json.dumps({"version": 1, "notes": notes, "pedal": []}), encoding="utf-8")
    return root


@pytest.fixture
def view(work_view_factory):
    return work_view_factory(size=(1400, 800))


def choose(combo, name: str) -> None:
    """Chooses a source as the user does (the activated signal)."""
    combo.setCurrentIndex(combo.findData(name))
    combo.activated.emit(combo.currentIndex())


def open_audio(qtbot, view, tmp_path) -> Path:
    root = make_work(tmp_path / "obra")
    view.open_work(root)
    wait_for_notes(qtbot, view)
    choose(view.source_combo, "audio")
    qtbot.waitUntil(lambda: texts(view.statistics_bar)["source"] == "Audio" and not view.statistics_bar.shows_message(),
                    timeout=15000)
    return root


def texts(bar: NotesStatisticsBar) -> dict[str, str]:
    return {"source": bar.primary.source.label.text(), "total": bar.primary.total.label.text(),
            "left": bar.primary.left.label.text(), "right": bar.primary.right.label.text(),
            "range": bar.primary.range.label.text(), "duration": bar.primary.duration.label.text()}


def test_note_names_and_duration():
    assert pitch_name(21) == "A0" and pitch_name(60) == "C4" and pitch_name(108) == "C8" and pitch_name(70) == "A#4"
    assert format_duration(192.4) == "3:12" and format_duration(5) == "0:05"


def test_compute_statistics_counts_by_hand_range_and_duration():
    arrays = (np.array([1.0, 2.0, 3.0]), np.array([2.0, 5.0, 4.0]), np.array([40, 90, 60]),
              np.array([HAND_LEFT, HAND_RIGHT, HAND_UNKNOWN]))
    statistics = compute_statistics("audio", QColor("red"), *arrays)
    assert (statistics.total, statistics.left, statistics.right, statistics.unassigned) == (3, 1, 1, 1)
    assert (statistics.lowest_pitch, statistics.highest_pitch, statistics.duration) == (40, 90, 4.0)
    empty = compute_statistics("x", QColor("red"), *(np.array([]),) * 4)
    assert empty.total == 0 and empty.lowest_pitch is None and empty.duration == 0.0


def test_the_bar_shows_counts_hands_range_and_duration(qtbot, view, tmp_path):
    open_audio(qtbot, view, tmp_path)
    bar = view.statistics_bar
    assert not bar.shows_message()
    assert texts(bar) == {"source": "Audio", "total": "6 notes", "left": "Left 2", "right": "Right 4",
                          "range": "A1 to C7", "duration": "1:05"}
    assert not bar.primary.unassigned.isVisibleTo(bar)


def test_a_single_note_uses_the_singular(qtbot):
    bar = NotesStatisticsBar()
    qtbot.addWidget(bar)
    bar.set_statistics([compute_statistics("audio", QColor("red"), np.array([0.0]), np.array([1.0]),
                                           np.array([60]), np.array([HAND_RIGHT]))])
    assert bar.primary.total.label.text() == "1 note"


def test_the_bar_updates_when_the_source_changes_and_when_comparing(qtbot, view, tmp_path):
    open_audio(qtbot, view, tmp_path)
    choose(view.source_combo, "omr")
    qtbot.waitUntil(lambda: texts(view.statistics_bar)["source"] == "Score (OMR)", timeout=15000)
    assert texts(view.statistics_bar)["total"] == "2 notes"
    assert texts(view.statistics_bar)["range"] == "A1 to A2"
    view.compare_check.setChecked(True)
    choose(view.compare_combo, "audio")
    bar = view.statistics_bar
    qtbot.waitUntil(lambda: bar.secondary.isVisibleTo(bar) and bar.secondary.total.label.text() == "6 notes",
                    timeout=15000)
    assert bar.secondary.source.label.text() == "Audio"
    view.compare_check.setChecked(False)
    qtbot.waitUntil(lambda: not bar.secondary.isVisibleTo(bar), timeout=15000)


def test_refresh_statistics_recomputes_with_the_current_hands(qtbot, view, tmp_path):
    open_audio(qtbot, view, tmp_path)
    view._note_cache["audio"].index.hands[:] = HAND_RIGHT
    view.refresh_statistics()
    assert texts(view.statistics_bar)["left"] == "Left 0"
    assert texts(view.statistics_bar)["right"] == "Right 6"


def test_errors_and_states_show_in_the_bar(qtbot, view, tmp_path):
    open_audio(qtbot, view, tmp_path)
    view._on_sources_failed("boom")
    bar = view.statistics_bar
    assert bar.shows_message() and bar.message_label.text() == "Could not load the notes."
    assert bar.message_label.property("tone") == "danger"
    assert not bar.statistics_area.isVisibleTo(bar)
    install_language("es")
    assert bar.message_label.text() == "No se pudieron cargar las notas."
    view.refresh_statistics()
    assert not bar.shows_message()


def test_the_loading_state_goes_in_the_bar(qtbot, view, tmp_path):
    view.open_work(make_work(tmp_path / "obra"))
    assert view.statistics_bar.shows_message()
    assert view.statistics_bar.message_label.text() == "Loading notes..."


def test_the_visibility_of_the_bar_is_saved_per_work(qtbot, view, tmp_path):
    root = open_audio(qtbot, view, tmp_path)
    toolbar = view.stage.roll_toolbar
    assert view.statistics_bar.isVisibleTo(view.stage.roll_part)
    toolbar.statistics_action.setChecked(False)
    assert not view.statistics_bar.isVisibleTo(view.stage.roll_part)
    assert read_view_file(root / "Transcripcion" / "view.json").is_statistics_visible is False
    view.close_work()
    view.open_work(root)
    wait_for_notes(qtbot, view)
    assert toolbar.statistics_action.isChecked() is False
    assert not view.statistics_bar.isVisibleTo(view.stage.roll_part)


def test_view_json_reads_and_saves_the_bar_and_its_default(tmp_path):
    path = tmp_path / "view.json"
    assert DEFAULT_STATISTICS_VISIBLE is True and read_view_file(path).is_statistics_visible is True
    write_view_file(path, ViewSettings(is_statistics_visible=False))
    assert json.loads(path.read_text())["roll"]["statistics_visible"] is False


def test_the_state_of_the_notes_is_not_in_the_toolbar(qtbot):
    toolbar = RollToolbar()
    qtbot.addWidget(toolbar)
    assert not hasattr(toolbar, "status_label")
    assert toolbar.statistics_action.isChecked() is DEFAULT_STATISTICS_VISIBLE


def rule_properties(sheet: str, widget: str, pseudo: str = "") -> set[str]:
    """Properties some rule of the sheet gives to `widget` in that pseudo-state."""
    properties: set[str] = set()
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", sheet):
        if any(selector.strip() == f"{widget}{pseudo}" for selector in selectors.split(",")):
            properties |= {name.strip() for name in re.findall(r"([\w-]+)\s*:", body)}
    return properties


def test_the_spin_boxes_share_the_same_rules(qtbot):
    sheet = style_sheet.build_style_sheet()
    for pseudo in ("", ":hover", ":focus", "::up-button", "::down-button", "::up-arrow", "::down-arrow",
                   "::up-button:hover", "::down-button:hover"):
        assert rule_properties(sheet, "QSpinBox", pseudo), pseudo
        assert rule_properties(sheet, "QSpinBox", pseudo) == rule_properties(sheet, "QDoubleSpinBox", pseudo), pseudo
    assert {"padding", "border", "border-radius"} <= rule_properties(sheet, "QDoubleSpinBox")
    assert "border-color" in rule_properties(sheet, "QDoubleSpinBox", ":hover")
    assert "border" in rule_properties(sheet, "QDoubleSpinBox", ":focus")


def test_the_arrows_of_the_spin_boxes_exist_on_disk(qtbot):
    paths = [path for path in re.findall(r"url\(([^)]+)\)", style_sheet.build_style_sheet()) if "/spin-arrows/" in path]
    assert len(paths) == 2 and all(Path(path).is_file() for path in paths)


def test_note_source_name_never_shows_the_raw_identifier():
    from zapada.app.ui.data_names import note_source_name

    install_language("es")
    try:
        assert note_source_name("piano-stem") != "piano-stem"
        assert note_source_name("audio") != "audio"
        assert note_source_name("omr") != "omr"
    finally:
        install_language("en")
    assert note_source_name("piano-stem") == "Separated piano"


def test_the_source_combos_show_names_and_keep_the_identifier(qtbot, view, tmp_path):
    open_audio(qtbot, view, tmp_path)
    names = [view.source_combo.itemText(index) for index in range(view.source_combo.count())]
    ids = [view.source_combo.itemData(index) for index in range(view.source_combo.count())]
    assert ids == ["audio", "omr"]
    assert names == ["Audio", "Score (OMR)"]
    assert all(source not in names for source in ids if source != "audio")
