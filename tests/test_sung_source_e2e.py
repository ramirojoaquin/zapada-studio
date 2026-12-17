"""The lyrics sung by the synthetic voice as the third source of the lead vocals, with real clicks over the real app:
the source menu of the Tracks panel row and of the mixer strip, "Make it" with the voice's terms (accepted or declined)
and the jobs it queues, the reason it cannot be made yet, and playing the sung track once it exists."""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import numpy
import pytest
import soundfile
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
from test_import_dialog_options_e2e import right_click
from test_mix_ui_e2e import click
from test_mixer_e2e import open_mixer, strip
from test_multitrack_e2e import band_work, english, open_band_work, window  # noqa: F401
from test_track_source_e2e import no_midi_render, open_panel  # noqa: F401

from zapada import formats
from zapada.app.mixer.source_chooser import SourceChooser
from zapada.app.tasks import jobs as jobs_module
from zapada.audio.mix_state import TrackSource
from zapada.runtime import addons
from zapada.singing.availability import CREDIT, NOTES_SOURCE, SUNG_TRACK
from zapada.transcription.notes_io import write_notes_file
from zapada.works.stages import SING_LYRICS_STAGE
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

LEFT = Qt.MouseButton.LeftButton
SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
TRACK_RATE = 44100
# Every queued step waits for `release`: the test looks at the queue, not at what the steps do.
WAITING_STEP = '''#!{python}
import sys
import time
from pathlib import Path

sys.path.insert(0, {source!r})
from zapada.runtime.processes import exit_with_parent

exit_with_parent({parent})
release = Path({release!r})
while not release.exists():
    time.sleep(0.05)
'''


@pytest.fixture
def waiting_steps(tmp_path, monkeypatch) -> None:
    script = tmp_path / "waiting_step.py"
    script.write_text(WAITING_STEP.format(python=sys.executable, source=str(SOURCE_ROOT), parent=os.getpid(),
                                          release=str(tmp_path / "release")), encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(jobs_module, "RUN_COMMAND", [sys.executable, str(script)])
    monkeypatch.setattr(addons, "find_openutau", lambda environ=None: None)


def write_lyrics(root: Path, language: str = "es") -> None:
    paths = WorkPaths(root)
    paths.lyrics_file.parent.mkdir(parents=True, exist_ok=True)
    paths.lyrics_file.write_text(json.dumps({"version": formats.LYRICS_FORMAT_VERSION, "language": language, "verses": [
        {"start": 1.0, "end": 1.6, "words": [{"text": "Hola", "start": 1.0, "end": 1.6, "syllables": [
            {"text": "Ho", "start": 1.0, "end": 1.3}, {"text": "la", "start": 1.3, "end": 1.6}]}]}]}),
        encoding="utf-8")


def write_lead_notes(root: Path) -> None:
    notes_file = WorkPaths(root).notes_file(NOTES_SOURCE)
    notes_file.parent.mkdir(parents=True, exist_ok=True)
    write_notes_file(notes_file, NOTES_SOURCE, [{"pitch": 64, "start": 1.0, "end": 1.6, "velocity": 80}], [])


def write_sung_track(root: Path) -> None:
    paths = WorkPaths(root)
    paths.singing_dir.mkdir(parents=True, exist_ok=True)
    tone = (0.1 * numpy.sin(2 * numpy.pi * 330 * numpy.arange(TRACK_RATE * 20) / TRACK_RATE)).astype(numpy.float32)
    soundfile.write(paths.sung_track_file(SUNG_TRACK), numpy.stack([tone, tone], axis=1), TRACK_RATE,
                    subtype="PCM_16")


def row_button(window):
    """The source button of the lead vocals row, its family (Vocals) unfolded with a real click."""
    rows = window.work_view.mix.panel.rows
    family = rows["vocals"]
    if not family.is_expanded():
        click(family.expand_button)
    return rows[SUNG_TRACK].source_button


def source(window) -> TrackSource:
    return window.work_view.controller.mix_state().settings(SUNG_TRACK).source


def open_menu(qtbot, button):
    """A real click on the source button and the menu it opens."""
    click(button)
    chooser = button.findChild(SourceChooser)
    qtbot.waitUntil(lambda: chooser.menu is not None and chooser.menu.isVisible(), timeout=3000)
    return chooser.menu


def menu_action(menu, name: str):
    return next(action for action in menu.actions() if action.objectName() == name)


def click_action(menu, name: str) -> None:
    action = menu_action(menu, name)
    assert action.isEnabled(), name
    QTest.mouseClick(menu, LEFT, Qt.KeyboardModifier.NoModifier, menu.actionGeometry(action).center())
    QApplication.processEvents()


def answer_terms(qtbot, is_accepted: bool, seen: list[str]) -> None:
    """Answers the terms dialog when it opens (it is modal: the click that opens it waits for it)."""
    def answer() -> None:
        box = QApplication.activeModalWidget()
        if not isinstance(box, QMessageBox) or box.objectName() != "SingingTermsDialog":
            QTimer.singleShot(20, answer)
            return
        seen.append(box.informativeText())
        if is_accepted:
            QTest.mouseClick(box.findChild(QPushButton, "SingingTermsAccept"), LEFT)
        else:
            QTest.mouseClick(box.button(QMessageBox.StandardButton.Cancel), LEFT)
    QTimer.singleShot(20, answer)


def queued_stages(window) -> list[str]:
    return [job.stage for job in window.queue.jobs if job.is_active]


def test_without_lyrics_the_menu_says_why_it_cannot_sing_and_still_switches_to_midi(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_panel(window, "tracks")
    menu = open_menu(qtbot, row_button(window))
    make = menu_action(menu, "source-make-sung")
    assert not make.isEnabled() and make.toolTip() == "Transcribe the lyrics first"
    assert menu_action(menu, "source-credit").text() == CREDIT
    assert menu_action(menu, "source-original").isChecked()
    click_action(menu, "source-midi")
    assert source(window) == TrackSource.MIDI and row_button(window).isChecked()
    right_click(row_button(window))
    assert source(window) == TrackSource.ORIGINAL and not row_button(window).isChecked()


def test_make_it_asks_for_the_terms_and_queues_the_voice_and_the_step(qtbot, window, band_work, waiting_steps):
    write_lyrics(band_work)
    write_lead_notes(band_work)
    open_band_work(qtbot, window, band_work)
    open_panel(window, "tracks")
    seen: list[str] = []
    answer_terms(qtbot, False, seen)
    click_action(open_menu(qtbot, row_button(window)), "source-make-sung")
    qtbot.waitUntil(lambda: bool(seen), timeout=3000)
    assert "chiaki.ch" in seen[0]
    assert queued_stages(window) == [] and window.settings.accepted_singing_terms == ""
    answer_terms(qtbot, True, seen)
    click_action(open_menu(qtbot, row_button(window)), "source-make-sung")
    qtbot.waitUntil(lambda: SING_LYRICS_STAGE in queued_stages(window), timeout=3000)
    assert queued_stages(window) == ["install-addon", SING_LYRICS_STAGE]
    install = window.queue.jobs[0]
    assert install.work_root is None and install.arguments[1:] == [addons.OPENUTAU, addons.ACCEPT_TERMS_ARGUMENT]
    assert window.settings.accepted_singing_terms == addons.TERMS_DATES[addons.OPENUTAU]
    menu = open_menu(qtbot, row_button(window))
    assert not menu_action(menu, "source-make-sung").isEnabled()
    menu.close()


def test_the_mixer_strip_makes_it_too_without_asking_the_accepted_terms_again(qtbot, window, band_work,
                                                                              waiting_steps):
    write_lyrics(band_work)
    write_lead_notes(band_work)
    window.settings.accepted_singing_terms = addons.TERMS_DATES[addons.OPENUTAU]
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    click_action(open_menu(qtbot, strip(window, SUNG_TRACK).source_button), "source-make-sung")
    qtbot.waitUntil(lambda: SING_LYRICS_STAGE in queued_stages(window), timeout=3000)
    assert queued_stages(window) == ["install-addon", SING_LYRICS_STAGE]


def test_a_language_the_voice_does_not_sing_disables_make_it(qtbot, window, band_work):
    write_lyrics(band_work, language="pl")
    write_lead_notes(band_work)
    open_band_work(qtbot, window, band_work)
    open_panel(window, "tracks")
    menu = open_menu(qtbot, row_button(window))
    make = menu_action(menu, "source-make-sung")
    assert not make.isEnabled() and "language" in make.toolTip()
    menu.close()


def test_the_sung_track_plays_from_the_row_and_the_strip_follows(qtbot, window, band_work):
    write_sung_track(band_work)
    open_band_work(qtbot, window, band_work)
    open_panel(window, "tracks")
    menu = open_menu(qtbot, row_button(window))
    assert [action.objectName() for action in menu.actions() if action.isCheckable()] == [
        "source-original", "source-midi", "source-sung"]
    click_action(menu, "source-sung")
    assert source(window) == TrackSource.SUNG
    button = row_button(window)
    assert button.isChecked() and button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
    assert CREDIT in button.toolTip()
    assert window.work_view.transport.listening.current() == ""
    assert "synthetic voice" in window.work_view.audio_panel.summary_label.text()
    open_mixer(qtbot, window)
    strip_button = strip(window, SUNG_TRACK).source_button
    assert strip_button.isChecked() and strip_button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
    right_click(strip_button)
    assert source(window) == TrackSource.ORIGINAL


def test_the_other_tracks_keep_the_plain_midi_toggle(qtbot, window, band_work):
    write_sung_track(band_work)
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    bass = strip(window, "bass")
    assert not bass.source_chooser.is_active
    click(bass.source_button)
    assert window.work_view.controller.mix_state().settings("bass").source == TrackSource.MIDI
    assert bass.source_chooser.menu is None


def open_sound_menu(qtbot, window):
    """The lead vocals on MIDI (a real click in the source menu), then a real click on its Change sound button."""
    click_action(open_menu(qtbot, row_button(window)), "source-midi")
    row = window.work_view.mix.panel.rows[SUNG_TRACK]
    assert row.sound_button.isVisible()
    click(row.sound_button)
    panel = window.work_view.mix.panel
    qtbot.waitUntil(lambda: panel.sound_menu is not None and panel.sound_menu.isVisible(), timeout=3000)
    return panel.sound_menu


def test_the_sound_menu_selects_the_sung_voice_when_it_already_exists(qtbot, window, band_work):
    write_sung_track(band_work)
    open_band_work(qtbot, window, band_work)
    open_panel(window, "tracks")
    menu = open_sound_menu(qtbot, window)
    assert menu.actions()[0].objectName() == "sound-voice"
    assert menu.actions()[0].text() == "Synthetic voice (sings the lyrics)"
    assert menu_action(menu, "sound-voice").isEnabled() and not menu_action(menu, "sound-voice").isChecked()
    click_action(menu, "sound-voice")
    assert source(window) == TrackSource.SUNG
    reopened = open_menu(qtbot, row_button(window))
    assert menu_action(reopened, "source-sung").isChecked() and not menu_action(reopened, "source-midi").isChecked()
    reopened.close()
    click(window.work_view.mix.panel.rows[SUNG_TRACK].sound_button)
    qtbot.waitUntil(lambda: window.work_view.mix.panel.sound_menu.isVisible(), timeout=3000)
    sung_menu = window.work_view.mix.panel.sound_menu
    assert menu_action(sung_menu, "sound-voice").isChecked()
    assert not any(action.isChecked() for action in sung_menu.actions() if action.objectName() != "sound-voice")
    sung_menu.close()


def test_the_sound_menu_makes_the_voice_and_switches_to_it_when_the_step_ends(qtbot, window, band_work,
                                                                             waiting_steps):
    write_lyrics(band_work)
    write_lead_notes(band_work)
    window.settings.accepted_singing_terms = addons.TERMS_DATES[addons.OPENUTAU]
    open_band_work(qtbot, window, band_work)
    open_panel(window, "tracks")
    click_action(open_sound_menu(qtbot, window), "sound-voice")
    qtbot.waitUntil(lambda: SING_LYRICS_STAGE in queued_stages(window), timeout=3000)
    assert queued_stages(window) == ["install-addon", SING_LYRICS_STAGE]
    assert source(window) == TrackSource.MIDI
    panel = window.work_view.mix.panel
    click(panel.rows[SUNG_TRACK].sound_button)
    qtbot.waitUntil(lambda: panel.sound_menu.isVisible(), timeout=3000)
    making = menu_action(panel.sound_menu, "sound-voice")
    assert not making.isEnabled() and "singing the lyrics" in making.toolTip()
    panel.sound_menu.close()
    write_sung_track(band_work)
    job = next(job for job in window.queue.jobs if job.stage == SING_LYRICS_STAGE)
    job.status = jobs_module.JobStatus.DONE
    window.queue.job_finished.emit(job)
    assert source(window) == TrackSource.SUNG


def test_the_sound_menu_disables_the_voice_without_lyrics(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_panel(window, "tracks")
    menu = open_sound_menu(qtbot, window)
    voice = menu_action(menu, "sound-voice")
    assert not voice.isEnabled() and voice.toolTip() == "Transcribe the lyrics first"
    menu.close()
    assert queued_stages(window) == []
