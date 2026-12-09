"""Qué se escucha en la vista de obra: la grabación, la transcripción renderizada, el piano en vivo y el audio MIDI de
cada parte."""
from __future__ import annotations

import logging
from pathlib import Path

from zapada.app.player.listening import ListeningMode, listening_label
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui.data_names import note_source_name
from zapada.app.ui.live_text import translate
from zapada.errors import ErrorInfo

logger = logging.getLogger(__name__)


class ListeningMixin:
    """El modo de escucha de WorkView y los renders de audio que necesita."""

    def request_listening_mode(self, mode: ListeningMode) -> None:
        self.transport.set_listening(mode)
        if mode == ListeningMode.ORIGINAL:
            self._pending_mode = None
            self.controller.set_listening_mode(mode)
            self.audio_panel.set_status(lambda: translate("WorkView", "Playing the original audio."))
            return
        self._pending_mode = mode
        self._start_render()
        self._start_part_render()

    def cycle_listening_mode(self) -> None:
        modes = list(ListeningMode)
        following = modes[(modes.index(self.controller.listening_mode) + 1) % len(modes)]
        self.request_listening_mode(following)
        self.message_posted.emit(translate("WorkView", "Listening: {mode}").format(mode=listening_label(following)))

    def _start_render(self) -> None:
        source = self.chosen_source()
        if self.paths is not None and not source and self.controller.track_names():
            return
        if self.paths is None or not source:
            self._explain_no_note_source()
            return
        if self.live_piano.is_ready():
            self.audio_panel.set_status(
                lambda: translate("WorkView", "Playing the notes of \"{source}\" with the live piano.").format(
                    source=note_source_name(source)))
            self._apply_pending_mode()
            return
        if self._rendered_source == source and self.controller.transcription_path is not None:
            self._apply_pending_mode()
            return
        if self.renderer.is_busy():
            return
        self.audio_panel.set_status(
            lambda: translate("WorkView", "Rendering the MIDI of \"{source}\" with FluidSynth...").format(
                source=note_source_name(source)))
        self.renderer.render(self.paths, source)

    def _on_rendered(self, source: str, wav: str) -> None:
        self.controller.attach_transcription(Path(wav))
        self._rendered_source = source
        self.audio_panel.set_status(
            lambda: translate("WorkView", "MIDI of \"{source}\" ready ({file}, in the work cache).").format(
                source=note_source_name(source), file=Path(wav).name))
        if self.source_combo.currentData() != source:
            self._start_render()
            return
        self._apply_pending_mode()

    def _start_part_render(self) -> None:
        """Con la obra separada, cada parte con notas suena en el mezclador con el sonido de su ficha: se renderizan
        las que no tienen su render al día (docs/app.md, "Sonido de cada instrumento")."""
        if self.paths is None or not self.controller.track_names():
            return
        if not self.part_renderer.is_busy():
            self.audio_panel.set_status(
                lambda: translate("WorkView", "Rendering the MIDI of each part with the sound of its instrument..."))
        self.part_renderer.render(self.paths.root)

    def _render_line_fallback(self) -> None:
        """Yo toco en una línea que no es limpia hace sonar sus hermanas en MIDI aunque se escuche el original: si
        falta su audio, se renderiza (docs/app.md, "Secciones: líneas")."""
        if self.controller.needs_line_fallback() and not self.part_renderer.is_busy():
            missing = set(self.controller.section_lines()) - set(self.controller.part_render_tracks())
            if missing:
                self._start_part_render()

    def _on_parts_render_progress(self, done: int, total: int) -> None:
        self.audio_panel.set_status(
            lambda: translate("WorkView", "Rendering the MIDI of each part: {done} of {total}...").format(
                done=done, total=total))

    def _on_parts_rendered(self, renders: dict) -> None:
        """Con el audio de las partes ya suena MIDI en el mezclador, aunque no haya una fuente de notas de piano."""
        if self.paths is None:
            return
        self.controller.attach_part_renders(renders)
        count = len(self.controller.part_render_tracks())
        if count:
            self.audio_panel.set_status(
                lambda: translate("WorkView", "Parts in MIDI: {count}. Each one plays in its mixer lane.").format(
                    count=count))
            self._apply_pending_mode()
        elif not self.chosen_source() and self._pending_mode is not None:
            self._explain_no_note_source()

    def _on_parts_render_failed(self, error: ErrorInfo) -> None:
        self.audio_panel.set_status(lambda: error_text(error))
        self.message_posted.emit(error_text(error))
        if not self.chosen_source() and not self.controller.part_render_tracks():
            self._pending_mode = None
            self.controller.set_listening_mode(ListeningMode.ORIGINAL)
            self.transport.set_listening(ListeningMode.ORIGINAL)

    def _explain_no_note_source(self) -> None:
        self.audio_panel.set_status(
            lambda: translate("WorkView", "There is no note source to listen to: run a transcription first."))
        self._pending_mode = None
        self.transport.set_listening(ListeningMode.ORIGINAL)

    def _apply_pending_mode(self) -> None:
        if self._pending_mode is not None:
            self.controller.set_listening_mode(self._pending_mode)
            self.transport.set_listening(self._pending_mode)
            self._pending_mode = None

    def _on_live_piano_ready(self) -> None:
        """Lo que esperaba un render (o lo que ya sonaba con el WAV) pasa al piano en vivo."""
        if self._pending_mode is not None:
            self._start_render()

    def _on_live_piano_failed(self, error: ErrorInfo) -> None:
        """Se avisa una vez y se sigue con el WAV; si la obra no tiene WAV, se explica como antes."""
        self.message_posted.emit(error_text(error))
        if self.controller.is_silent_source():
            self._explain_missing_audio()
        if self.controller.listening_mode != ListeningMode.ORIGINAL and self._pending_mode is None:
            self._pending_mode = self.controller.listening_mode
            self._start_render()

    def _on_render_failed(self, message: str) -> None:
        self._pending_mode = None
        self.controller.set_listening_mode(ListeningMode.ORIGINAL)
        self.transport.set_listening(ListeningMode.ORIGINAL)
        self.audio_panel.set_status(message)
        self.message_posted.emit(message)
