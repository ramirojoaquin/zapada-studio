"""Dialogs of the works: create a new one (URL or local file), edit its name, confirm its deletion and its
recreation."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.library.import_search import ImportSearchPanel, looks_like_url
from zapada.app.tasks.import_session import NewWorkRequest
from zapada.app.tasks.mode_decision_dialog import mode_name
from zapada.app.ui import theme
from zapada.app.ui.reset_default import enable_reset_on_right_click, reset_hint
from zapada.runtime import locations
from zapada.works.media import MediaKind, guess_media_kind
from zapada.works.media_listing import ListedEntry
from zapada.works.modes import MODE_BAND, MODE_DETECT, MODE_ORCHESTRA, MODE_PIANO_SOLO


def confirm_work_deletion(title: str, parent: QWidget | None = None) -> bool:
    """Asks for confirmation to send the work to the system trash; returns True if approved."""
    box = QMessageBox(QMessageBox.Icon.Warning, QCoreApplication.translate("LibraryView", "Delete work"),
                      QCoreApplication.translate("LibraryView", "Move \"{title}\" to the trash?").format(title=title),
                      QMessageBox.StandardButton.NoButton, parent)
    box.setInformativeText(QCoreApplication.translate(
        "LibraryView", "Its media, notes, markers and analysis go to the system trash, so you can recover them "
                       "from there."))
    delete_button = box.addButton(QCoreApplication.translate("LibraryView", "Move to trash"),
                                  QMessageBox.ButtonRole.DestructiveRole)
    delete_button.setProperty("variant", "danger-solid")
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel_button)
    box.setEscapeButton(cancel_button)
    box.exec()
    return box.clickedButton() is delete_button


class NewWorkDialog(QDialog):
    """Asks for the source (URL or file), an optional name, where to save the work (quick or project), what to process
    (with or without video, with or without the lyrics) and what is in the recording."""

    def __init__(self, source: str = "", is_url: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.is_url = is_url
        self.setWindowTitle(self.tr("New work") if is_url else self.tr("Open local file"))
        self.source_edit = QLineEdit(source)
        if not is_url:
            self.source_edit.setPlaceholderText("/path/to/file.mp4")
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(self.tr("Empty: the title of the source is used"))
        self.quick_radio = QRadioButton(
            self.tr("Quick, without a project ({folder})").format(folder=locations.quick_dir()))
        self.project_radio = QRadioButton(
            self.tr("Create a project in {folder}").format(folder=locations.projects_dir()))
        self.quick_radio.setChecked(True)
        for radio in (self.quick_radio, self.project_radio):
            enable_reset_on_right_click(radio, lambda: self.quick_radio.setChecked(True),
                                        lambda: self.quick_radio.text())
        self.video_radio = QRadioButton(self.tr("Video and audio"))
        self.audio_only_radio = QRadioButton(self.tr("Audio only"))
        self.audio_only_hint = self.tr(
            "The video is not downloaded and no preview of it is made: the work is audio only.")
        self.video_radio.setChecked(True)
        for radio in (self.video_radio, self.audio_only_radio):
            enable_reset_on_right_click(radio, lambda: self.video_radio.setChecked(True),
                                        lambda: self.video_radio.text())
        self.lyrics_check = QCheckBox(self.tr("Transcribe the lyrics"))
        self.lyrics_check.setChecked(True)
        enable_reset_on_right_click(self.lyrics_check, lambda: self.lyrics_check.setChecked(True),
                                    lambda: self.tr("checked"))
        self.mode_radios = {
            MODE_DETECT: QRadioButton(self.tr("Detect it for me")),
            **{mode: QRadioButton(mode_name(mode)) for mode in (MODE_PIANO_SOLO, MODE_BAND, MODE_ORCHESTRA)},
        }
        self.mode_radios[MODE_DETECT].setChecked(True)
        self.mode_radios[MODE_BAND].setToolTip(self.tr(
            "The instruments are separated first and only the piano is transcribed"))
        self.mode_radios[MODE_ORCHESTRA].setToolTip(self.tr(
            "Experimental: the whole audio is transcribed as it is, with no separation"))
        self.mode_hint = QLabel(self.tr(
            "You can change the mode later with \"Change the mode...\" in the Work panel, without separating the "
            "instruments again."))
        self.mode_hint.setWordWrap(True)
        self.mode_hint.setObjectName("Caption")
        form = QFormLayout()
        form.setSpacing(theme.SPACE_3)
        if not is_url:
            form.addRow(self.tr("File"), self.source_edit)
        form.addRow(self.tr("Name"), self.name_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setProperty("variant", "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        self.search_panel: ImportSearchPanel | None = None
        if is_url:
            self.search_panel = ImportSearchPanel(lambda: self.source_edit.text(), self.source_edit)
            self.search_panel.selection_changed.connect(self._update_options)
            layout.addWidget(self.search_panel)
        layout.addLayout(form)
        if not is_url:
            hint = QLabel(self.tr("MusicXML and MuseScore files are exact; PDFs and images are read optically and "
                                  "may have mistakes."))
            hint.setWordWrap(True)
            hint.setObjectName("Caption")
            layout.addWidget(hint)
        layout.addWidget(self._group(self.tr("Where to save it"), self.quick_radio, self.project_radio))
        layout.addWidget(self._group(self.tr("What to process"), self.video_radio, self.audio_only_radio,
                                     self.lyrics_check))
        layout.addWidget(self._group(self.tr("What is in the recording"), *self.mode_radios.values()))
        layout.addWidget(self.mode_hint)
        layout.addWidget(buttons)
        self.setMinimumWidth(640)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.source_edit.setFocus()
        self.source_edit.textChanged.connect(self._update_options)
        for radio in self.mode_radios.values():
            radio.toggled.connect(self._update_options)
        self._update_options()

    @staticmethod
    def _group(title: str, *widgets: QWidget) -> QGroupBox:
        box = QGroupBox(title)
        box_layout = QVBoxLayout(box)
        for widget in widgets:
            box_layout.addWidget(widget)
        return box

    def _update_options(self) -> None:
        """What does not apply to the source or the mode stays disabled, with a tooltip that says why."""
        self._update_ok_button()
        has_video = self.source_kind() == MediaKind.VIDEO or bool(self.checked_entries())
        no_video_reason = "" if has_video else self.tr("This source has no video, so there is nothing to choose.")
        for radio, explanation in ((self.video_radio, ""), (self.audio_only_radio, self.audio_only_hint)):
            radio.setEnabled(has_video)
            radio.setToolTip(self._with_reset_hint(no_video_reason or explanation, self.video_radio.text()))
        has_voice = self.source_kind() not in (MediaKind.MIDI, MediaKind.SCORE) and self.mode() not in (
            MODE_PIANO_SOLO, MODE_ORCHESTRA)
        self.lyrics_check.setEnabled(has_voice)
        if has_voice:
            lyrics_reason = ""
        elif self.source_kind() in (MediaKind.MIDI, MediaKind.SCORE):
            lyrics_reason = self.tr("A MIDI file or a score has no recording to take the lyrics from.")
        else:
            lyrics_reason = self.tr("This mode does not separate the voice, so there are no lyrics to transcribe. "
                                    "Choose \"Band\" or \"Detect it for me\" to have them.")
        self.lyrics_check.setToolTip(self._with_reset_hint(lyrics_reason, self.tr("checked")))

    def _update_ok_button(self) -> None:
        """In the URL dialog, Accept needs an address or checked results: a plain text is only searched."""
        if not self.is_url:
            return
        is_ready = looks_like_url(self.source_edit.text()) or bool(self.checked_entries())
        self.ok_button.setEnabled(is_ready)
        self.ok_button.setToolTip("" if is_ready else self.tr(
            "Paste a URL, or search and tick the results you want."))

    @staticmethod
    def _with_reset_hint(reason: str, default_text: str) -> str:
        hint = reset_hint(default_text)
        return f"{reason}\n{hint}" if reason else hint

    def source_kind(self) -> MediaKind:
        return guess_media_kind(self.source_edit.text(), self.is_url)

    def mode(self) -> str:
        return next(mode for mode, radio in self.mode_radios.items() if radio.isChecked())

    def checked_entries(self) -> list[ListedEntry]:
        return self.search_panel.checked_entries() if self.search_panel is not None else []

    def requests(self) -> list[NewWorkRequest]:
        """One work per checked result or song; without checks, the one of the typed URL or file. With only one checked,
        the typed name applies to it."""
        entries = self.checked_entries()
        if not entries:
            return [self.request()]
        is_video_wanted = not self.audio_only_radio.isChecked()
        name = self.name_edit.text().strip() if len(entries) == 1 else ""
        return [NewWorkRequest(entry.url, name or entry.title, self.quick_radio.isChecked(),
                               kind=MediaKind.VIDEO if is_video_wanted else MediaKind.AUDIO, mode=self.mode(),
                               is_video_wanted=is_video_wanted, is_lyrics_wanted=self.lyrics_check.isChecked())
                for entry in entries]

    def request(self) -> NewWorkRequest:
        """A source with video imported as audio only becomes of audio kind; the video choice only counts if the source
        has it."""
        kind = self.source_kind()
        is_video_wanted = not (kind == MediaKind.VIDEO and self.audio_only_radio.isChecked())
        return NewWorkRequest(self.source_edit.text().strip(), self.name_edit.text().strip(),
                              self.quick_radio.isChecked(), kind=kind if is_video_wanted else MediaKind.AUDIO,
                              mode=self.mode(), is_video_wanted=is_video_wanted,
                              is_lyrics_wanted=self.lyrics_check.isChecked())


class EditWorkDialog(QDialog):
    """Changes the title of a work."""

    def __init__(self, title: str, artist: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Edit work"))
        self.title_edit = QLineEdit(title)
        self.artist_edit = QLineEdit(artist)
        self.artist_edit.setPlaceholderText(self.tr("Unknown"))
        form = QFormLayout()
        form.setSpacing(theme.SPACE_3)
        form.addRow(self.tr("Title"), self.title_edit)
        form.addRow(self.tr("Artist"), self.artist_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setProperty("variant", "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.setMinimumWidth(480)
        self.title_edit.textChanged.connect(self._update_ok)
        self._update_ok()

    def _update_ok(self) -> None:
        self.ok_button.setEnabled(bool(self.title_edit.text().strip()))

    def title(self) -> str:
        return self.title_edit.text().strip()

    def artist(self) -> str:
        return self.artist_edit.text().strip()


def confirm_work_recreation(title: str, parent: QWidget | None = None) -> bool:
    """Asks for confirmation to import the work again from its source and run the whole pipeline."""
    box = QMessageBox(QMessageBox.Icon.Question, QCoreApplication.translate("LibraryView", "Recreate work"),
                      QCoreApplication.translate("LibraryView", "Recreate \"{title}\" from its source?").format(
                          title=title), QMessageBox.StandardButton.NoButton, parent)
    box.setInformativeText(QCoreApplication.translate(
        "LibraryView", "The source is imported again and every step runs again. A copy of the previous results "
                       "goes to Transcription/backups first."))
    recreate_button = box.addButton(QCoreApplication.translate("LibraryView", "Recreate"),
                                    QMessageBox.ButtonRole.AcceptRole)
    recreate_button.setProperty("variant", "primary")
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel_button)
    box.setEscapeButton(cancel_button)
    box.exec()
    return box.clickedButton() is recreate_button
