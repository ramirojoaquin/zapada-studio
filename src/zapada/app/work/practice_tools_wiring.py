"""Las herramientas de tocar del transporte (metrónomo, cuenta previa, grabar, afinador) conectadas al reproductor, a la
sesión de tomas y a la cola de trabajos. Es la parte de WorkView que las alimenta."""
from __future__ import annotations

from PySide6.QtWidgets import QMessageBox

from zapada.app.player.controller import DEFAULT_TRANSPOSE_SEMITONES
from zapada.app.player.pitch_speed import DEFAULT_FINE_CENTS, DEFAULT_REFERENCE_HZ
from zapada.app.player.practice_tools import click_block, click_block_text
from zapada.app.ui.live_text import translate
from zapada.app.ui.record_chip import record_block_text
from zapada.audio.playback_limits import DEFAULT_SPEED_PERCENT


class PracticeToolsMixin:
    """Se mezcla en WorkView: usa su `controller`, `transport`, `takes`, `mix` y `separate_instruments`."""

    def _connect_practice_tools(self) -> None:
        tools, controller = self.transport.practice_tools, self.controller
        tools.click_toggled.connect(controller.set_click_enabled)
        tools.count_in_requested.connect(controller.set_count_in_bars)
        tools.bpm_requested.connect(self._set_click_bpm)
        tools.click_volume_requested.connect(controller.set_click_volume)
        tools.record_requested.connect(self.request_take_recording)
        tools.separate_requested.connect(self.separate_instruments)
        self.transport.tuner_requested.connect(self.tuner_requested)
        tools.set_record_available(self.takes is not None)
        for signal in (controller.click_changed, controller.speed_changed, controller.transpose_changed,
                       controller.tuning_changed, controller.coupling_changed, self.mix.availability_changed):
            signal.connect(self.refresh_practice_tools)
        if self.takes is not None:
            self.takes.recording_changed.connect(self.refresh_practice_tools)
        self.refresh_practice_tools()

    def refresh_practice_tools(self, *_arguments) -> None:
        """Pone el metrónomo, la cuenta y grabar al día con el reproductor, las pistas y la sesión de tomas."""
        controller = self.controller
        block = click_block(controller.has_recording, controller.is_mix_loaded(), controller.has_click_grid())
        can_separate = controller.has_recording and not controller.is_mix_loaded()
        tools = self.transport.practice_tools
        tools.apply_click(controller.click_settings(), block, can_separate)
        has_mix, is_normal_speed = controller.is_mix_loaded(), self._is_normal_for_recording()
        tools.set_record_state(self.takes is not None and self.takes.is_recording(), has_mix, is_normal_speed)
        block = record_block_text(has_mix, is_normal_speed)
        for strip in self._takes_strips():
            strip.set_record_block(block)
        self.mix.click_strip.set_reason(click_block_text(block))

    def _is_normal_for_recording(self) -> bool:
        controller = self.controller
        return controller.speed_percent == DEFAULT_SPEED_PERCENT and controller.pitch_shift_semitones == 0

    def _set_click_bpm(self, bpm: float | None) -> None:
        self.controller.set_click_bpm(bpm)
        self._refresh_click_grid()

    def request_take_recording(self) -> None:
        """Grabar o parar. Grabar a otra velocidad o transpuesto no se puede (la toma quedaría desalineada): se ofrece
        volver a 100 % sin transponer y grabar."""
        if self.takes is None:
            return
        if (not self.takes.is_recording() and self.controller.is_mix_loaded() and not self._is_normal_for_recording()
                and not self._confirm_normal_speed_for_recording()):
            return
        self.takes.toggle_recording()

    def _confirm_normal_speed_for_recording(self) -> bool:
        """Pregunta y, si la respuesta es sí, devuelve la obra a 100 % sin transponer ni afinar."""
        box = QMessageBox(QMessageBox.Icon.Question, translate("PracticeTools", "Record a take"),
                          translate("PracticeTools", "A take is recorded with the work at 100 % and not transposed, "
                                                     "so it stays in time with it."), parent=self)
        box.setObjectName("RecordAtNormalSpeed")
        accept = box.addButton(translate("PracticeTools", "Back to 100 % without transposing, and record"),
                               QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is not accept:
            return False
        controller = self.controller
        controller.set_transpose(DEFAULT_TRANSPOSE_SEMITONES)
        controller.set_fine_tuning(DEFAULT_FINE_CENTS, DEFAULT_REFERENCE_HZ)
        controller.set_speed_percent(DEFAULT_SPEED_PERCENT)
        return True
