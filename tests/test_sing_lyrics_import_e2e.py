"""The import dialog has no option to sing the lyrics with the synthetic voice (it is chosen afterwards, in the Change
sound menu of the voice track) and an import never queues the voice's install or the sing step. The queue does not
start processes."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QCheckBox
from test_import_dialog_options_e2e import finish_fetch, finish_separation, import_with, window  # noqa: F401

from zapada.app.library.work_dialogs import NewWorkDialog
from zapada.runtime import addons
from zapada.works.stages import SING_LYRICS_STAGE

pytestmark = pytest.mark.usefixtures("process_pool", "english")


@pytest.fixture(autouse=True)
def no_voice(monkeypatch):
    monkeypatch.setattr(addons, "find_openutau", lambda environ=None: None)


def test_the_import_dialog_offers_no_singing(qtbot):
    for source, is_url in (("https://example.com/video", True), ("/music/song.flac", False)):
        dialog = NewWorkDialog(source, is_url)
        qtbot.addWidget(dialog)
        dialog.show()
        texts = [box.text().lower() for box in dialog.findChildren(QCheckBox)]
        assert texts and not any("sing" in text or "voice" in text for text in texts)
        assert not hasattr(dialog, "singing_check")
        assert not hasattr(dialog.request(), "is_singing_wanted")


def test_an_import_queues_neither_the_voice_nor_the_sung_lyrics(qtbot, window, monkeypatch):
    session = import_with(window, monkeypatch, "https://example.com/video", lambda dialog: None)
    assert "--sing-lyrics" not in session.fetch_job.arguments
    finish_fetch(window, session, {"is_lyrics_wanted": True})
    finish_separation(window, session)
    assert not any(job.stage == SING_LYRICS_STAGE for job in session.jobs)
    assert not any(job.stage == "install-addon" for job in window.queue.jobs)
