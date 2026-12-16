"""The import option "Also sing the lyrics with the synthetic voice" with real clicks: off by default, only with the
lyrics, the voice's terms asked when the import starts, the fetch argument and the voice's install it queues, and the
step that follows the separation. The queue does not start processes."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
from test_import_dialog_options_e2e import (  # noqa: F401
    LEFT,
    click_radio,
    finish_fetch,
    finish_separation,
    import_with,
    right_click,
    window,
)

from zapada.app.library.work_dialogs import NewWorkDialog
from zapada.runtime import addons
from zapada.works.stages import SING_LYRICS_STAGE

pytestmark = pytest.mark.usefixtures("process_pool", "english")


@pytest.fixture(autouse=True)
def no_voice(monkeypatch):
    monkeypatch.setattr(addons, "find_openutau", lambda environ=None: None)


def answer_terms(is_accepted: bool) -> None:
    """Answers the terms dialog when it opens after the import dialog closes."""
    def answer() -> None:
        box = QApplication.activeModalWidget()
        if not isinstance(box, QMessageBox) or box.objectName() != "SingingTermsDialog":
            QTimer.singleShot(20, answer)
            return
        if is_accepted:
            QTest.mouseClick(box.findChild(QPushButton, "SingingTermsAccept"), LEFT)
        else:
            QTest.mouseClick(box.button(QMessageBox.StandardButton.Cancel), LEFT)
    QTimer.singleShot(20, answer)


def test_the_singing_box_starts_off_needs_the_lyrics_and_right_click_unchecks_it(qtbot):
    dialog = NewWorkDialog("https://example.com/video", True)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.singing_check.isEnabled() and not dialog.singing_check.isChecked()
    assert not dialog.request().is_singing_wanted
    click_radio(dialog.singing_check)
    assert dialog.request().is_singing_wanted
    click_radio(dialog.lyrics_check)
    assert not dialog.singing_check.isEnabled() and not dialog.request().is_singing_wanted
    assert "transcribe them" in dialog.singing_check.toolTip()
    click_radio(dialog.lyrics_check)
    assert dialog.request().is_singing_wanted
    right_click(dialog.singing_check)
    assert not dialog.singing_check.isChecked()


def test_a_midi_file_cannot_be_sung(qtbot):
    dialog = NewWorkDialog("/music/song.mid", False)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.singing_check.isEnabled() and "no recording" in dialog.singing_check.toolTip()
    dialog.source_edit.setText("/music/song.flac")
    assert dialog.singing_check.isEnabled()


def test_an_import_that_sings_asks_the_terms_and_queues_the_voice_and_the_step(qtbot, window, monkeypatch):
    answer_terms(True)
    session = import_with(window, monkeypatch, "https://example.com/video",
                          lambda dialog: click_radio(dialog.singing_check))
    assert session.request.is_singing_wanted and "--sing-lyrics" in session.fetch_job.arguments
    install = next(job for job in window.queue.jobs if job.stage == "install-addon")
    assert install.work_root is None and addons.ACCEPT_TERMS_ARGUMENT in install.arguments
    assert window.settings.accepted_singing_terms == addons.TERMS_DATES[addons.OPENUTAU]
    finish_fetch(window, session, {"is_lyrics_wanted": True, "is_singing_wanted": True})
    finish_separation(window, session)
    assert any(job.stage == SING_LYRICS_STAGE for job in session.jobs)


def test_declining_the_terms_imports_without_singing(qtbot, window, monkeypatch):
    answer_terms(False)
    session = import_with(window, monkeypatch, "https://example.com/video",
                          lambda dialog: click_radio(dialog.singing_check))
    assert not session.request.is_singing_wanted and "--sing-lyrics" not in session.fetch_job.arguments
    assert not any(job.stage == "install-addon" for job in window.queue.jobs)
    assert window.settings.accepted_singing_terms == ""
