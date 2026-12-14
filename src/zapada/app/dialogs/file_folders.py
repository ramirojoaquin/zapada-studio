"""Where every file dialog of the app starts: the last folder used for that kind of file, else the operating
system's standard folder for it. One mapping (`FileKind`), one place that reads and writes the memory."""
from __future__ import annotations

from enum import Enum
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QWidget

from zapada.app.dialogs.export_common import documents_folder, music_folder, suggested_file, videos_folder
from zapada.app.settings import AppSettings


class FileKind(Enum):
    """The kinds of file the dialogs open or save. The value is the settings key; the second item of each member
    is the system folder it falls back to."""

    MEDIA = ("media", videos_folder)  # video and audio files opened as a new work
    VIDEO_EXPORT = ("video-export", videos_folder)
    AUDIO_EXPORT = ("audio-export", music_folder)
    MIDI = ("midi", music_folder)  # opened or exported
    SCORE = ("score", documents_folder)  # PDF, images and digital notation, opened or exported
    DOCUMENT = ("document", documents_folder)  # packages, lyrics files, chord sheets

    def __init__(self, key: str, system_folder) -> None:
        self.key = key
        self.system_folder = system_folder


def start_folder(settings: AppSettings, kind: FileKind) -> Path:
    """The last folder used for the kind if it still exists, else the system folder of the kind."""
    remembered = settings.last_folder(kind.key)
    if remembered and Path(remembered).is_dir():
        return Path(remembered)
    return kind.system_folder()


def remember_folder(settings: AppSettings, kind: FileKind, folder: Path) -> None:
    settings.set_last_folder(kind.key, str(folder))


def ask_open_file(parent: QWidget, settings: AppSettings, kind: FileKind, caption: str,
                  name_filter: str) -> Path | None:
    """The open dialog of a kind, starting at its folder; None if cancelled."""
    chosen, _filter = QFileDialog.getOpenFileName(parent, caption, str(start_folder(settings, kind)), name_filter)
    if not chosen:
        return None
    remember_folder(settings, kind, Path(chosen).parent)
    return Path(chosen)


def ask_save_file(parent: QWidget, settings: AppSettings, kind: FileKind, caption: str, file_name: str,
                  name_filter: str) -> Path | None:
    """The save dialog of a kind, suggesting the file name inside its folder; None if cancelled."""
    suggested = suggested_file(start_folder(settings, kind), file_name)
    chosen, _filter = QFileDialog.getSaveFileName(parent, caption, suggested, name_filter)
    if not chosen:
        return None
    remember_folder(settings, kind, Path(chosen).parent)
    return Path(chosen)
