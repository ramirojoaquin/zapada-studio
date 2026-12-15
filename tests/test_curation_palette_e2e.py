"""The Others curation decisions also from the command palette, with real keys and clicks:
Ctrl+K opens the palette, text is typed and the row is chosen with the mouse. Over a band work with a
curation.json like the one of a band work: confirm the Organ, remove it, recover the discarded viola, answer the
accordion question and return to Others the folded guitar; each one is saved in curation.json and the Tracks panel is
rebuilt.

The mix player is a double (tests/mix_player_double.py): nothing opens a sound device."""
from __future__ import annotations

import functools
from pathlib import Path

import pytest
from curated_work import read_decisions, write_curation
from mix_player_double import FakeMixPlayer
from mix_work import make_mix_work
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from zapada.app import main_window
from zapada.app.dialogs.command_palette import CommandPalette
from zapada.app.settings import AppSettings
from zapada.app.work.work_view import WorkView

pytestmark = pytest.mark.usefixtures("process_pool", "english")

SECONDS = 4.0
TONES = {"vocals": 220.0, "bass": 110.0, "guitar": 330.0, "other": 440.0}


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "WorkView",
                        functools.partial(WorkView, mix_player_factory=lambda parent: FakeMixPlayer(parent)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


@pytest.fixture
def curated_root(tmp_path) -> Path:
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id="band-curated")
    write_curation(paths, SECONDS)
    return paths.root


def open_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(window.work_view.mix.is_available, timeout=5000)


def rows(window):
    return window.work_view.mix.panel.rows


def with_open_palette(window, act) -> None:
    """Ctrl+K and, once the palette is open (exec runs its own event loop), `act(palette)`. If `act` fails the palette
    closes anyway, so that the test does not stay waiting, and the error is raised again."""
    errors: list[BaseException] = []
    opened: list[bool] = []

    def run_when_open() -> None:
        palette = next((widget for widget in window.findChildren(CommandPalette) if widget.isVisible()), None)
        if palette is None:
            if not opened:
                QTimer.singleShot(10, run_when_open)
            return
        opened.append(True)
        try:
            act(palette)
        except BaseException as error:
            errors.append(error)
        if palette.isVisible():
            palette.reject()

    # When the previous palette closes the window is active again, as the window manager leaves it.
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    QTimer.singleShot(0, run_when_open)
    QTest.keyClick(window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    assert opened, "Ctrl+K did not open the palette"
    if errors:
        raise errors[0]


def run_from_palette(window, query: str, label: str) -> list[str]:
    """Ctrl+K, types `query` and chooses the `label` row with a click. Returns the texts the palette showed."""
    shown: list[str] = []
    # A click inside the double-click interval of the previous one (in the earlier palette) is taken by Qt as a double
    # click.
    QTest.qWait(QApplication.doubleClickInterval() + 50)

    def choose(palette) -> None:
        QTest.keyClicks(palette.input, query)
        shown.extend(entry.label for entry in palette.model.entries)
        labels = [entry.label for entry in palette.model.entries]
        assert label in labels, (query, labels)
        row = labels.index(label)
        rect = palette.list_view.visualRect(palette.model.index(row))
        QTest.mouseClick(palette.list_view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         rect.center())

    with_open_palette(window, choose)
    return shown


def last_decision(root: Path) -> tuple:
    decision = read_decisions(root)[-1]
    return decision["key"], decision["action"], decision.get("choice")


def test_curation_decisions_from_the_palette(qtbot, window, curated_root):
    open_work(qtbot, window, curated_root)
    assert rows(window)["other/organ"].detail_label.text() == "Not confirmed"

    shown = run_from_palette(window, "organ", "Confirm: it is Organ")
    assert "Remove Organ: leave it in the background mix" in shown
    assert last_decision(curated_root) == ("other/organ", "confirm", None)
    assert rows(window)["other/organ"].detail_label.text() == ""

    run_from_palette(window, "viola", "Recover Viola")
    assert last_decision(curated_root) == ("other/viola", "recover", None)
    qtbot.waitUntil(lambda: "other/viola" in rows(window))

    run_from_palette(window, "bandon", "Accordion or bandoneon (doubtful): it is Bandoneon")
    assert last_decision(curated_root) == ("other/accordion", "answer", "Bandoneon")
    assert rows(window)["other/accordion"].name_label.text() == "Bandoneon"

    run_from_palette(window, "return", "Return Electric guitar to the background mix")
    assert last_decision(curated_root) == ("other/electric-guitar", "unfold", None)

    run_from_palette(window, "remove", "Remove Organ: leave it in the background mix")
    assert last_decision(curated_root) == ("other/organ", "remove", None)
    assert "other/organ" not in rows(window)


def test_the_palette_does_not_offer_curation_in_the_library(qtbot, window, curated_root):
    open_work(qtbot, window, curated_root)
    assert window.work_view.mix.palette_commands()
    window.show_library()
    labels: list[str] = []
    with_open_palette(window, lambda palette: labels.extend(entry.label for entry in palette.model.all_entries))
    assert labels and not any(label.startswith("Confirm: it is") for label in labels)
