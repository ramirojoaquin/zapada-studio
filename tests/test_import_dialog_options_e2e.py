"""New work dialog with real clicks: "Quick, without a project" first and chosen, "Audio only" without video or proxy
and the optional lyrics. The pipeline is simulated (the queue does not start processes) except the audio only fetch,
which really runs on a video generated with ffmpeg: no network."""
from __future__ import annotations

import functools
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from curated_work import write_stem_curation
from mix_player_double import FakeMixPlayer
from mix_work import make_mix_work, write_tone
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog, QMessageBox

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.library.work_dialogs import NewWorkDialog
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.work import work_loader
from zapada.app.work.work_view import WorkView
from zapada.separation.stems import STEMS_FROM_MIX, StemEntry, StemsManifest, write_manifest
from zapada.works import fetch, library, pipeline
from zapada.works.media import MediaKind
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, MODE_DETECT, MODE_ORCHESTRA, MODE_PIANO_SOLO, ModeChoice
from zapada.works.work import WorkPaths

LEFT = Qt.MouseButton.LeftButton
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="hace falta ffmpeg")


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "WorkView",
                        functools.partial(WorkView, mix_player_factory=lambda parent: FakeMixPlayer(parent)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(library, "find_works", lambda: library.find_works_in(tmp_path / "quick", is_quick=True))
    monkeypatch.setattr(library, "quick_dir_for", lambda: tmp_path / "quick" / "new-work")
    main = main_window.MainWindow(settings)
    qtbot.addWidget(main)
    main.resize(1600, 1000)
    monkeypatch.setattr(main.queue, "_schedule", lambda: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    yield main
    main.work_view.shutdown()


def click(widget) -> None:
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, widget.rect().center())


def click_radio(radio) -> None:
    """Click on the button indicator: the center of a wide button falls outside its active area."""
    assert radio.isEnabled(), radio.text()
    QTest.mouseClick(radio, LEFT, Qt.KeyboardModifier.NoModifier, QPoint(10, radio.height() // 2))


def right_click(widget) -> None:
    center = widget.rect().center()
    QApplication.sendEvent(widget,
                           QContextMenuEvent(QContextMenuEvent.Reason.Mouse, center, widget.mapToGlobal(center)))


def accept(dialog: NewWorkDialog) -> None:
    QTest.mouseClick(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok), LEFT)


def import_with(window, monkeypatch, source: Path | str, steps) -> object:
    """Opens the dialog (from a URL or a local file), runs `steps(dialog)` with real clicks and accepts."""
    def drive() -> None:
        dialog = QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, NewWorkDialog)
            steps(dialog)
            accept(dialog)
        except BaseException:
            dialog.reject()
            raise

    QTimer.singleShot(50, drive)
    if isinstance(source, Path):
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(source), ""))
        window.start_open_local()
    else:
        original = NewWorkDialog.__init__
        monkeypatch.setattr(NewWorkDialog, "__init__", lambda self, _source, is_url, parent=None: original(
            self, source, is_url, parent))
        window.start_new_from_url()
    return window.tasks.sessions[-1]


def finish_fetch(window, session, document: dict | None = None) -> None:
    paths = WorkPaths(session.root)
    paths.transcription_dir.mkdir(parents=True, exist_ok=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": "Obra", "kind": "audio", **(document or {})}),
                               encoding="utf-8")
    session.fetch_job.status = JobStatus.DONE
    window._on_job_finished(session.fetch_job)


def finish_separation(window, session) -> None:
    """separate-stems and curate-stems end with the 6 tracks kept: what follows is queued."""
    paths = WorkPaths(session.root)
    paths.stems_dir.mkdir(parents=True)
    write_manifest(paths.stems_manifest_file, StemsManifest(44100, [StemEntry(name, f"{name}.flac", "prueba", -20.0)
                                                                     for name in STEMS_FROM_MIX]))
    write_stem_curation(paths, {name: -6.0 for name in STEMS_FROM_MIX}, drums_kind="drum-kit")
    for stage in ("separate-stems", "curate-stems"):
        job = next(job for job in session.jobs if job.stage == stage)
        job.status = JobStatus.DONE
        window._on_job_finished(job)


def queued_stages(session) -> list[str]:
    return [job.stage for job in session.jobs if job.stage != "fetch"]


def make_video(path: Path) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=1",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-shortest", "-pix_fmt", "yuv420p",
                    str(path)], check=True)


@pytest.mark.parametrize("is_url", [True, False], ids=["url", "archivo-local"])
def test_quick_is_first_and_preselected_and_right_click_goes_back_to_it(qtbot, is_url):
    dialog = NewWorkDialog("", is_url)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.quick_radio.isChecked() and dialog.request().is_quick
    assert dialog.quick_radio.mapTo(dialog, QPoint(0, 0)).y() < dialog.project_radio.mapTo(dialog, QPoint(0, 0)).y()
    click_radio(dialog.project_radio)
    assert dialog.project_radio.isChecked() and not dialog.request().is_quick
    right_click(dialog.project_radio)
    assert dialog.quick_radio.isChecked()
    click_radio(dialog.project_radio)
    right_click(dialog.quick_radio)
    assert dialog.quick_radio.isChecked()


def test_video_and_audio_is_the_default_and_right_click_restores_it_and_the_lyrics(qtbot):
    dialog = NewWorkDialog("https://example.com/video", True)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.video_radio.isChecked() and dialog.lyrics_check.isChecked()
    request = dialog.request()
    assert request.is_video_wanted and request.is_lyrics_wanted and request.kind == MediaKind.VIDEO
    click_radio(dialog.audio_only_radio)
    click_radio(dialog.lyrics_check)
    request = dialog.request()
    assert not request.is_video_wanted and not request.is_lyrics_wanted and request.kind == MediaKind.AUDIO
    right_click(dialog.audio_only_radio)
    assert dialog.video_radio.isChecked()
    right_click(dialog.lyrics_check)
    assert dialog.lyrics_check.isChecked()


@pytest.mark.parametrize("source", ["/music/song.mp3", "/music/song.mid", "/music/score.musicxml"])
def test_a_source_without_video_disables_the_video_choice(qtbot, source):
    dialog = NewWorkDialog(source, False)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.video_radio.isEnabled() and not dialog.audio_only_radio.isEnabled()
    assert "no video" in dialog.audio_only_radio.toolTip()
    assert dialog.request().is_video_wanted


def test_a_video_source_enables_the_video_choice_and_typing_a_song_disables_it(qtbot):
    dialog = NewWorkDialog("", False)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.source_edit.setText("/music/clip.mp4")
    assert dialog.video_radio.isEnabled() and dialog.audio_only_radio.isEnabled()
    dialog.source_edit.setText("/music/song.flac")
    assert not dialog.audio_only_radio.isEnabled()


@pytest.mark.parametrize("mode", [MODE_PIANO_SOLO, MODE_ORCHESTRA])
def test_the_lyrics_box_is_disabled_for_piano_solo_and_orchestra_and_comes_back(qtbot, mode):
    dialog = NewWorkDialog("https://example.com/video", True)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.lyrics_check.isEnabled()
    click_radio(dialog.mode_radios[mode])
    assert not dialog.lyrics_check.isEnabled()
    assert "voice" in dialog.lyrics_check.toolTip()
    click_radio(dialog.mode_radios[MODE_BAND])
    assert dialog.lyrics_check.isEnabled()
    click_radio(dialog.mode_radios[MODE_DETECT])
    assert dialog.lyrics_check.isEnabled()


@needs_ffmpeg
def test_audio_only_import_of_a_local_video_has_no_video_no_proxy_and_a_disabled_video_view(
        qtbot, window, monkeypatch, tmp_path):
    source = tmp_path / "clip.mp4"
    make_video(source)

    def choose(dialog: NewWorkDialog) -> None:
        click_radio(dialog.audio_only_radio)
        assert dialog.audio_only_radio.isChecked()

    session = import_with(window, monkeypatch, source, choose)
    assert session.request.kind == MediaKind.AUDIO and not session.request.is_video_wanted
    arguments = session.fetch_job.arguments
    assert "--audio-only" in arguments and "--no-lyrics" not in arguments
    assert fetch.main(arguments[arguments.index("fetch") + 1:] if "fetch" in arguments else arguments) == 0
    paths = WorkPaths(session.root)
    document = pipeline.read_work_document(paths)
    assert document["kind"] == "audio" and document["proxy"] == "" and document["is_video_wanted"] is False
    assert not list(paths.root.rglob("*.mp4")) and not list(paths.root.rglob("*proxy*"))
    assert not list(paths.root.rglob("*.jpg")) and not list(paths.root.rglob("*.png"))
    window.open_work(paths.root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    assert not window.work_view.stage.video_frame.placeholder.isHidden()


def test_unchecked_lyrics_is_not_queued_after_the_separation_and_is_requestable_from_the_panel(
        qtbot, window, monkeypatch):
    def choose(dialog: NewWorkDialog) -> None:
        click_radio(dialog.mode_radios[MODE_BAND])
        click_radio(dialog.lyrics_check)
        assert not dialog.lyrics_check.isChecked()

    session = import_with(window, monkeypatch, "https://example.com/video", choose)
    assert not session.request.is_lyrics_wanted
    assert "lyrics" not in session.pending_stages
    assert "--no-lyrics" in session.fetch_job.arguments
    finish_fetch(window, session, {"is_lyrics_wanted": False})
    assert queued_stages(session) == ["separate-stems", "curate-stems", "analyze"]
    finish_separation(window, session)
    stages = queued_stages(session)
    assert "lyrics" not in stages and "separate-vocals" in stages
    assert "lyrics" not in pipeline.announced_steps(MODE_BAND, wants_lyrics=False)


def test_checked_lyrics_is_still_queued_after_the_separation(qtbot, window, monkeypatch):
    session = import_with(window, monkeypatch, "https://example.com/video",
                          lambda dialog: click_radio(dialog.mode_radios[MODE_BAND]))
    assert session.request.is_lyrics_wanted and "--no-lyrics" not in session.fetch_job.arguments
    finish_fetch(window, session)
    finish_separation(window, session)
    assert "lyrics" in queued_stages(session)


def test_declined_lyrics_can_be_requested_later_from_the_jobs_panel(qtbot, window, tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=4.0, tones={"lead_vocals": 220.0, "bass": 110.0})
    write_tone(paths.audio_file, 220.0, 4.0)
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    document["mode"] = ModeChoice(MODE_BAND, CHOSEN_BY_USER).to_payload()
    document["is_lyrics_wanted"] = False
    paths.work_file.write_text(json.dumps(document), encoding="utf-8")
    window.show()
    assert QTest.qWaitForWindowActive(window)
    window.open_work(paths.root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    window.jobs_dock.show()
    row = window.jobs_panel.pipeline_view.rows["lyrics"]
    assert not any(job.stage == "lyrics" for job in window.queue.jobs)
    click(row.action)
    assert any(job.stage == "lyrics" and job.work_root == paths.root for job in window.queue.jobs)


def test_the_new_texts_are_translated_to_spanish(qtbot):
    install_language("es")
    dialog = NewWorkDialog("/music/clip.mp4", False)
    qtbot.addWidget(dialog)
    assert dialog.audio_only_radio.text() == "Solo audio"
    assert dialog.video_radio.text() == "Video y audio"
    assert dialog.lyrics_check.text() == "Transcribir la letra"
    click_radio(dialog.mode_radios[MODE_PIANO_SOLO])
    assert dialog.lyrics_check.toolTip().startswith("Este modo no separa la voz")
