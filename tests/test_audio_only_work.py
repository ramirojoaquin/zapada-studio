"""Works without video (audio and MIDI): the view of the work and the new work dialog."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from work_view_support import wait_for_notes

from zapada.app.library.work_dialogs import NewWorkDialog
from zapada.app.ui.toasts import Toast
from zapada.works import library
from zapada.works.media import MediaKind
from zapada.works.work import PIANO_STEM_SOURCE

pytestmark = pytest.mark.usefixtures("process_pool")

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def make_media_work(root: Path, kind: str, has_audio: bool = True) -> Path:
    transcription = root / "Transcription"
    (transcription / "midi").mkdir(parents=True)
    (root / "Video").mkdir()
    document = {"title": f"Work {kind}", "duration": 2.0, "kind": kind, "proxy": "",
                "original": f"Video/original.{kind}"}
    (transcription / "work.json").write_text(json.dumps(document), encoding="utf-8")
    notes = [{"start": index * 0.25, "end": index * 0.25 + 0.2, "pitch": 50 + index, "velocity": 64, "hand": None}
             for index in range(6)]
    # A recording takes its notes from its tracks; a solo piano keeps them in the piano-stem source.
    source = "midi" if kind == "midi" else PIANO_STEM_SOURCE
    (transcription / "midi" / f"{source}.notes.json").write_text(
        json.dumps({"version": 1, "notes": notes, "pedal": []}), encoding="utf-8")
    if has_audio:
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                        str(transcription / "audio.wav")], check=True)
    return root


@pytest.fixture
def view(work_view_factory):
    return work_view_factory(size=(1280, 800))


@needs_ffmpeg
def test_audio_work_opens_without_video(qtbot, view, tmp_path):
    work = make_media_work(tmp_path / "audio", "audio")
    view.open_work(work)
    wait_for_notes(qtbot, view)
    frame = view.stage.video_frame
    assert not frame.placeholder.isHidden()
    frame.set_fullscreen_state(True)
    frame.set_fullscreen_state(False)
    frame.close_requested.emit()


@needs_ffmpeg
def test_midi_work_without_rendered_audio_still_shows_its_notes_and_explains(qtbot, view, tmp_path):
    work = make_media_work(tmp_path / "midi", "midi", has_audio=False)
    messages: list[str] = []
    view.message_posted.connect(messages.append)
    view.open_work(work)
    wait_for_notes(qtbot, view)
    assert any("no rendered audio" in message for message in messages)
    assert "midi" in library.list_available_sources(view.paths)


def test_audio_work_without_its_audio_offers_to_redo_the_import(qtbot, view, tmp_path):
    work = make_media_work(tmp_path / "audio", "audio", has_audio=False)
    notices: list[tuple[str, str, list]] = []
    requests: list = []
    view.notice_posted.connect(lambda text, kind, actions: notices.append((text, kind, actions)))
    view.task_requested.connect(requests.append)
    view.open_work(work)
    wait_for_notes(qtbot, view)
    text, kind, actions = notices[0]
    assert text == "The audio of this work is missing. Redo the Import step to get it again."
    assert "zapada-studio" not in text
    toast = Toast(text, kind, view, actions=actions)
    qtbot.addWidget(toast)
    assert [button.text() for button in toast.action_buttons] == ["Redo Import"]
    qtbot.mouseClick(toast.action_buttons[0], Qt.MouseButton.LeftButton)
    assert len(requests) == 1
    assert requests[0].root == work


def test_library_entry_of_an_audio_work_has_no_video(tmp_path):
    work = make_media_work(tmp_path / "audio", "audio", has_audio=False)
    entry = library.read_work_entry(work, is_quick=True)
    assert entry.kind == MediaKind.AUDIO
    assert entry.video is None


def test_new_work_dialog_guesses_the_kind_of_the_source(qtbot):
    local = NewWorkDialog("/music/piece.mp4", is_url=False)
    qtbot.addWidget(local)
    assert local.request().kind == MediaKind.VIDEO
    local.source_edit.setText("/music/piece.mp3")
    assert local.request().kind == MediaKind.AUDIO
    local.source_edit.setText("/music/piece.mid")
    assert local.request().kind == MediaKind.MIDI

    web = NewWorkDialog("https://open.spotify.com/track/abc123XYZ0abc123XYZ0ab", is_url=True)
    qtbot.addWidget(web)
    assert web.request().kind == MediaKind.AUDIO
    web.source_edit.setText("https://vimeo.com/1")
    assert web.request().kind == MediaKind.VIDEO
    assert web.source_edit.placeholderText() == "Search YouTube or paste a URL"


def test_every_media_kind_has_a_valid_library_card_icon(qtbot):
    from zapada.app.library.library_view import KIND_ICONS
    from zapada.app.ui.icons import icon

    assert set(KIND_ICONS) == set(MediaKind)
    for name in KIND_ICONS.values():
        assert not icon(name).isNull(), name


def test_import_labels_do_not_assume_the_source_is_a_video(qtbot):
    from zapada.app.shortcuts import SHORTCUTS_BY_ID
    from zapada.app.tasks.step_labels import step_label

    assert "video" not in step_label("audio-wav").lower()
    assert "video" not in SHORTCUTS_BY_ID["open_local"].label.lower()
