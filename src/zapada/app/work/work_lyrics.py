"""Lyrics of the open work: their language, choosing their source (LRCLIB, pasted text, a
`.lrc` file or back to Whisper) and correcting them in the editor. What runs in the engine is queued with the
`--provided` and `--realign-verse` arguments of the `lyrics` stage (docs/formats.md, "Lyrics")."""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QInputDialog

from zapada.app.dialogs.command_palette import PaletteCommand
from zapada.app.dialogs.file_folders import FileKind, ask_open_file
from zapada.app.dialogs.lyrics_source_dialogs import LrclibSearchDialog, PasteLyricsDialog
from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.jobs import Job, JobStatus
from zapada.app.ui.live_text import translate
from zapada.app.viewers.voice.lyrics_editor import LyricsEditorDialog
from zapada.app.work.lyrics_language import language_name, ordered_languages
from zapada.app.work.lyrics_realign import LyricsRealignScheduler
from zapada.errors import CodedError
from zapada.lyrics.document import (
    is_lyrics_edited,
    read_fixed_language,
    read_lyrics_document,
    read_lyrics_language,
    read_lyrics_source,
)
from zapada.lyrics.sources import (
    SOURCE_LRCLIB,
    SOURCE_PASTED,
    ProvidedLyrics,
    provided_from_text,
    read_lrc_file,
    write_provided,
)
from zapada.works import pipeline
from zapada.works.stages import LYRICS_STAGE

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

logger = logging.getLogger(__name__)

class WorkLyricsMixin(WorkViewHost):
    """The lyrics actions of WorkView."""

    def _init_lyrics_state(self) -> None:
        self.lyrics_editor: LyricsEditorDialog | None = None
        self.search_dialog: LrclibSearchDialog | None = None
        self.paste_dialog: PasteLyricsDialog | None = None
        self.lyrics_realign = LyricsRealignScheduler(self._verses_to_realign, self._realign_verses, parent=self)

    def _connect_lyrics_signals(self) -> None:
        self.actions_panel.lyrics_language.language_chosen.connect(self.set_lyrics_language)
        source_section = self.actions_panel.lyrics_source
        source_section.search_requested.connect(self.search_lyrics_online)
        source_section.paste_requested.connect(self.paste_lyrics)
        source_section.file_requested.connect(self.open_lyrics_file)
        source_section.whisper_requested.connect(self.back_to_whisper)
        source_section.edit_requested.connect(self.edit_lyrics)
        self.song_viewers.lyrics_line_edited.connect(self._on_viewer_line_edited)

    # What the Work panel shows.
    def _refresh_lyrics_language(self) -> None:
        """The lyrics language is offered where there can be lyrics: every work with a recording (a MIDI or a score
        has none). It shows the language fixed in work.json and the one the lyrics were made with."""
        section = self.actions_panel.lyrics_language
        state = pipeline.derive_stage_state(self.paths, LYRICS_STAGE, self.work_kind)
        is_possible = state.reason != pipeline.REASON_NOT_AUDIO
        section.setVisible(is_possible)
        self.actions_panel.lyrics_source.setVisible(is_possible)
        self.refresh_lyrics_source()
        section.show_language(self._fixed_lyrics_language(), read_lyrics_language(self.paths.lyrics_file),
                              state.outdated_reason == pipeline.OUTDATED_LYRICS_LANGUAGE)

    def set_lyrics_language(self, language: str) -> None:
        """Fixes the lyrics language in work.json ("" detects it again): the lyrics stage becomes outdated if its
        lyrics were made in another language, to redo them from the Jobs panel."""
        if self.paths is None:
            return
        try:
            pipeline.record_lyrics_language(self.paths, language or None)
        except (CodedError, OSError) as error:
            logger.error("Could not save the lyrics language of %s: %s", self.paths.root, error)
            self.message_posted.emit(translate("WorkView", "Could not save the lyrics language: {error}")
                                     .format(error=exception_text(error)))
        self._refresh_lyrics_language()
        self.stages_changed.emit()

    def refresh_lyrics_source(self) -> None:
        """The source of the lyrics and whether they were corrected, in the Work panel."""
        section = self.actions_panel.lyrics_source
        has_lyrics = self.paths is not None and self.paths.lyrics_file.is_file()
        source = read_lyrics_source(self.paths.lyrics_file) if has_lyrics else None
        section.show_source(source, has_lyrics and is_lyrics_edited(self.paths.lyrics_file), has_lyrics)
        if not has_lyrics:
            self.close_lyrics_editor()

    # Choosing the source.
    def search_lyrics_online(self) -> None:
        if self.paths is None:
            return
        document = self.work_document
        artist = str(document.get("artist") or document.get("uploader") or "")
        dialog = LrclibSearchDialog(self.work_title(), artist, float(document.get("duration") or 0.0) or None,
                                    parent=self)
        dialog.finished.connect(lambda code: self._on_search_finished(dialog, code))
        self.search_dialog = dialog
        dialog.open()

    def _on_search_finished(self, dialog: LrclibSearchDialog, code: int) -> None:
        result = dialog.chosen_result() if code == dialog.DialogCode.Accepted else None
        dialog.deleteLater()
        self.search_dialog = None
        if result is not None:
            self._use_text(result.lyrics_text, SOURCE_LRCLIB, result.lrclib_id)

    def paste_lyrics(self) -> None:
        if self.paths is None:
            return
        dialog = PasteLyricsDialog(self)
        dialog.finished.connect(lambda code: self._on_paste_finished(dialog, code))
        self.paste_dialog = dialog
        dialog.open()

    def _on_paste_finished(self, dialog: PasteLyricsDialog, code: int) -> None:
        text = dialog.text() if code == dialog.DialogCode.Accepted else ""
        dialog.deleteLater()
        self.paste_dialog = None
        if text.strip():
            self._use_text(text, SOURCE_PASTED, None)

    def open_lyrics_file(self) -> None:
        if self.paths is None:
            return
        chosen = ask_open_file(self, self.settings, FileKind.DOCUMENT, translate("WorkView", "Open lyrics file"),
                               translate("WorkView", "Lyrics (*.lrc *.txt);;All files (*)"))
        if chosen is None:
            return
        try:
            provided = read_lrc_file(chosen)
        except CodedError as error:
            self._report_lyrics_error(error)
            return
        self.use_provided_lyrics(provided)

    def _use_text(self, text: str, source: str, lrclib_id: int | None) -> None:
        try:
            provided = provided_from_text(text, source, lrclib_id)
        except CodedError as error:
            self._report_lyrics_error(error)
            return
        self.use_provided_lyrics(provided)

    def use_provided_lyrics(self, provided: ProvidedLyrics) -> None:
        """Leaves the chosen lyrics for the engine and queues their alignment with the voice. Without a known
        language it asks for it: the alignment model is the one of the language."""
        if self.paths is None:
            return
        known_language = self._known_lyrics_language()
        language = known_language or self._ask_lyrics_language()
        if not language:
            return
        try:
            if language != known_language:
                pipeline.record_lyrics_language(self.paths, language)
            write_provided(self.paths.provided_lyrics_file, provided)
        except (CodedError, OSError) as error:
            self._report_lyrics_error(error)
            return
        self._enqueue_lyrics(("--provided",))

    def back_to_whisper(self) -> None:
        """Back to the lyrics Whisper transcribes from the voice."""
        if self.paths is None:
            return
        self._enqueue_lyrics(())

    def _fixed_lyrics_language(self) -> str | None:
        """The lyrics language fixed in work.json; None if it is not fixed or the value is not valid (logged)."""
        try:
            return read_fixed_language(pipeline.read_work_document(self.paths))
        except CodedError as error:
            logger.warning("Invalid lyrics language in %s: %s", self.paths.work_file, error)
            return None

    def _known_lyrics_language(self) -> str | None:
        """The fixed language or, if there is none, the one the current lyrics were made with."""
        fixed = self._fixed_lyrics_language()
        if fixed:
            return fixed
        written = read_lyrics_language(self.paths.lyrics_file)
        return written.code if written is not None else None

    def _ask_lyrics_language(self) -> str | None:
        codes = ordered_languages()
        names = [language_name(code) for code in codes]
        name, accepted = QInputDialog.getItem(
            self, translate("WorkView", "Language of the lyrics"),
            translate("WorkView", "Pick the language of the lyrics: the words are timed with the model of that "
                                  "language."), names, 0, False)
        return codes[names.index(name)] if accepted and name in names else None

    def _enqueue_lyrics(self, extra_arguments: tuple[str, ...]) -> None:
        self.task_requested.emit(self.runner.stage_task(self.paths.root, LYRICS_STAGE, self.work_title(),
                                                        extra_arguments=extra_arguments))

    def _report_lyrics_error(self, error: BaseException) -> None:
        logger.error("Lyrics of the work %s: %s", self.paths.root if self.paths else "", error)
        self.message_posted.emit(translate("WorkView", "Lyrics: {error}").format(error=exception_text(error)))

    # Editor.
    def edit_lyrics(self) -> None:
        """Opens the lyrics editor (without blocking the window: aligning a verse runs in the queue)."""
        if self.paths is None or not self.paths.lyrics_file.is_file():
            return
        if self.lyrics_editor is not None:
            self.lyrics_editor.raise_()
            self.lyrics_editor.activateWindow()
            return
        try:
            editor = LyricsEditorDialog(self.paths.lyrics_file, self.work_title(), self)
        except CodedError as error:
            self._report_lyrics_error(error)
            return
        editor.changed.connect(self._on_lyrics_edited)
        editor.realign_requested.connect(self._realign_verse)
        editor.finished.connect(self._on_editor_closed)
        self.lyrics_editor = editor
        editor.show()

    def close_lyrics_editor(self) -> None:
        """The editor belongs to the open work: it closes with it, so it never edits or realigns another work."""
        self.lyrics_realign.cancel()
        editor, self.lyrics_editor = self.lyrics_editor, None
        if editor is not None:
            editor.close()
            editor.deleteLater()

    def _on_editor_closed(self) -> None:
        editor, self.lyrics_editor = self.lyrics_editor, None
        if editor is not None:
            editor.deleteLater()

    def _on_lyrics_edited(self) -> None:
        """The editor saved a correction: the panel and the lyrics viewers read it again."""
        self.refresh_lyrics_source()
        self._apply_layers()

    def _on_viewer_line_edited(self) -> None:
        """A line was corrected in place on a karaoke: the panel shows the source as corrected, an open editor takes
        the new file and the corrected verses are aligned with the voice in the background."""
        self.refresh_lyrics_source()
        self.lyrics_realign.request()
        if self.lyrics_editor is not None:
            self.lyrics_editor.reload_from_disk()

    def _realign_verse(self, index: int) -> None:
        if self.paths is not None:
            self._enqueue_lyrics(("--realign-verse", str(index)))

    def _verses_to_realign(self) -> list[int]:
        """The verses of lyrics.json that changed text and were not aligned with the voice yet."""
        if self.paths is None:
            return []
        document = read_lyrics_document(self.paths.lyrics_file)
        if document is None:
            return []
        return [index for index, verse in enumerate(document.get("verses", [])) if verse.get("needs_realign")]

    def _realign_verses(self, indexes: list[int]) -> None:
        if self.paths is not None:
            self._enqueue_lyrics(tuple(argument for index in indexes for argument in ("--realign-verse", str(index))))

    def note_lyrics_job_ended(self, job: Job) -> None:
        """A realign job ended, well or not: the corrections that waited for it go in the next one."""
        if job.stage == LYRICS_STAGE and "--realign-verse" in job.arguments:
            self.lyrics_realign.job_ended()

    def reload_lyrics_after_job(self, job: Job) -> None:
        """A lyrics job finished: the panel, the viewers and the open editor take what the engine left."""
        if job.stage != LYRICS_STAGE or job.status != JobStatus.DONE:
            return
        self.refresh_lyrics_source()
        if "--realign-verse" in job.arguments:
            self._apply_layers()
        if self.lyrics_editor is not None and "--realign-verse" in job.arguments:
            self.lyrics_editor.reload_from_disk()

    # Command palette.
    def lyrics_palette_commands(self) -> list[PaletteCommand]:
        """The lyrics actions for the palette (Ctrl+K) that can be used with this work open."""
        if self.paths is None or not self.actions_panel.lyrics_source.isVisibleTo(self.actions_panel):
            return []
        group = translate("LyricsSource", "Lyrics")
        entries: list[tuple[str, str, Callable[[], None]]] = [
            ("lyrics:search", translate("LyricsSource", "Search lyrics on LRCLIB..."), self.search_lyrics_online),
            ("lyrics:paste", translate("LyricsSource", "Paste lyrics..."), self.paste_lyrics),
            ("lyrics:file", translate("LyricsSource", "Open .lrc file..."), self.open_lyrics_file),
            ("lyrics:whisper", translate("LyricsSource", "Back to Whisper lyrics"), self.back_to_whisper),
        ]
        if self.paths.lyrics_file.is_file():
            entries.append(("lyrics:edit", translate("LyricsSource", "Edit lyrics..."), self.edit_lyrics))
        if self.lyrics_editor is not None:
            entries.append(("lyrics:undo", translate("LyricsSource", "Undo lyrics correction"),
                            self.lyrics_editor.undo))
            entries.append(("lyrics:realign", translate("LyricsSource", "Realign the selected verse"),
                            self.lyrics_editor.realign_button.click))
        return [PaletteCommand(command_id, label, group, run) for command_id, label, run in entries]
