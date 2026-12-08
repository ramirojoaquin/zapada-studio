"""Letra de la obra abierta (COMP-16 y COMP-17): elegir su fuente (LRCLIB, texto pegado, archivo `.lrc` o volver a
Whisper), corregirla en el editor y no pisar lo corregido sin preguntar. Lo que corre en el motor se encola con los
argumentos `--provided` y `--realign-verse` de la etapa `lyrics` (docs/formats.md, "Letra")."""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from zapada.app.dialogs.command_palette import PaletteCommand
from zapada.app.dialogs.lyrics_source_dialogs import LrclibSearchDialog, PasteLyricsDialog
from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.jobs import JobStatus
from zapada.app.ui.live_text import translate
from zapada.app.viewers.voice.lyrics_editor import LyricsEditorDialog
from zapada.app.work.lyrics_language import language_name, ordered_languages
from zapada.errors import CodedError
from zapada.lyrics.document import is_lyrics_edited, read_fixed_language, read_lyrics_language, read_lyrics_source
from zapada.lyrics.sources import (
    SOURCE_LRCLIB,
    SOURCE_PASTED,
    ProvidedLyrics,
    provided_from_text,
    read_lrc_file,
    write_provided,
)
from zapada.works import pipeline

logger = logging.getLogger(__name__)

PROVIDED_FILE_NAME = "provided.json"
LYRICS_STAGE = "lyrics"


class LyricsSourceMixin:
    """Las acciones de la letra de WorkView; se apoyan en `paths`, `runner`, `queue` y `task_requested` de la vista."""

    lyrics_editor: LyricsEditorDialog | None = None

    # Estado que muestra el panel Obra.
    def refresh_lyrics_source(self) -> None:
        """La fuente de la letra que hay y si se corrigió, en el panel Obra; el editor abierto se cierra si la letra se
        fue (otra obra)."""
        section = self.actions_panel.lyrics_source
        has_lyrics = self.paths is not None and self.paths.lyrics_file.is_file()
        source = read_lyrics_source(self.paths.lyrics_file) if has_lyrics else None
        section.show_source(source, has_lyrics and is_lyrics_edited(self.paths.lyrics_file), has_lyrics)
        if not has_lyrics and self.lyrics_editor is not None:
            self.lyrics_editor.close()

    # Confirmación antes de pisar lo corregido.
    def ask_confirmation(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text) == QMessageBox.StandardButton.Yes

    def confirm_lyrics_replacement(self, steps: Iterable[str]) -> bool:
        """Si rehacer `steps` va a pisar la letra y esta se corrigió a mano, pregunta; sin correcciones o sin la letra
        entre los pasos, sigue sin preguntar."""
        if self.paths is None or LYRICS_STAGE not in steps or not is_lyrics_edited(self.paths.lyrics_file):
            return True
        return self.ask_confirmation(
            translate("WorkView", "Replace the corrected lyrics?"),
            translate("WorkView", "You corrected these lyrics by hand. Doing the lyrics again replaces them and "
                                  "the corrections are lost (a copy stays in the backups folder of the work). "
                                  "Continue?"))

    # Elegir la fuente.
    def search_lyrics_online(self) -> None:
        if self.paths is None:
            return
        dialog = LrclibSearchDialog(self.work_title(), str(self.work_document.get("uploader") or ""),
                                    float(self.work_document.get("duration") or 0.0) or None, parent=self)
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
        chosen, _filter = QFileDialog.getOpenFileName(
            self, translate("WorkView", "Open lyrics file"), "",
            translate("WorkView", "Lyrics (*.lrc *.txt);;All files (*)"))
        if not chosen:
            return
        try:
            provided = read_lrc_file(Path(chosen))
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
        """Deja la letra elegida para el motor y encola su alineación con la voz. Sin idioma conocido, lo pregunta: el
        modelo de alineación es el del idioma."""
        if self.paths is None or not self.confirm_lyrics_replacement((LYRICS_STAGE,)):
            return
        language = self._known_lyrics_language() or self._ask_lyrics_language()
        if not language:
            return
        try:
            if language != self._known_lyrics_language():
                pipeline.record_lyrics_language(self.paths, language)
            write_provided(self.paths.lyrics_file.parent / PROVIDED_FILE_NAME, provided)
        except (CodedError, OSError) as error:
            self._report_lyrics_error(error)
            return
        self._enqueue_lyrics(("--provided",))

    def back_to_whisper(self) -> None:
        """Vuelve a la letra que transcribe Whisper de la voz."""
        if self.paths is None or not self.confirm_lyrics_replacement((LYRICS_STAGE,)):
            return
        self._enqueue_lyrics(())

    def _known_lyrics_language(self) -> str | None:
        try:
            fixed = read_fixed_language(pipeline.read_work_document(self.paths))
        except CodedError:
            fixed = None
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
        logger.error("Letra de la obra %s: %s", self.paths.root if self.paths else "", error)
        self.message_posted.emit(translate("WorkView", "Lyrics: {error}").format(error=exception_text(error)))

    # Editor.
    def edit_lyrics(self) -> None:
        """Abre el editor de la letra (sin bloquear la ventana: alinear un verso corre en la cola)."""
        if self.paths is None or not self.paths.lyrics_file.is_file():
            return
        if self.lyrics_editor is not None:
            self.lyrics_editor.raise_()
            self.lyrics_editor.activateWindow()
            return
        try:
            editor = LyricsEditorDialog(self.paths.lyrics_file, self)
        except CodedError as error:
            self._report_lyrics_error(error)
            return
        editor.changed.connect(self._on_lyrics_edited)
        editor.realign_requested.connect(self._realign_verse)
        editor.finished.connect(self._on_editor_closed)
        self.lyrics_editor = editor
        editor.show()

    def _on_editor_closed(self) -> None:
        editor, self.lyrics_editor = self.lyrics_editor, None
        if editor is not None:
            editor.deleteLater()

    def _on_lyrics_edited(self) -> None:
        """El editor guardó una corrección: el panel y los visores de letra la releen."""
        self.refresh_lyrics_source()
        self._apply_layers()

    def _realign_verse(self, index: int) -> None:
        if self.paths is not None:
            self._enqueue_lyrics(("--realign-verse", str(index)))

    def reload_lyrics_after_job(self, job) -> None:
        """Terminó un trabajo de letra: el panel, los visores y el editor abierto toman lo que dejó el motor."""
        if job.stage != LYRICS_STAGE or job.status != JobStatus.DONE:
            return
        self.refresh_lyrics_source()
        if self.lyrics_editor is not None and "--realign-verse" in job.arguments:
            self.lyrics_editor.reload_from_disk()

    # Paleta de comandos.
    def lyrics_palette_commands(self) -> list[PaletteCommand]:
        """Las acciones de la letra para la paleta (Ctrl+K), las que se pueden usar con esta obra abierta."""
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
