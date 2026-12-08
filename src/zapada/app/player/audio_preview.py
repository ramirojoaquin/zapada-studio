"""Escucha corta de la grabación de una obra ("Escuchar 10 s" cuando la detección de modo duda) con un mpv propio,
sin video, que no toca al reproductor de la obra.

Salida: la del sistema en uso normal; ninguna (`ao=null`) con la plataforma offscreen o con ZAPADA_AUDIO_DEVICE=null,
así las pruebas nunca suenan en la placa.
"""
from __future__ import annotations

import locale
import logging
import os
from pathlib import Path

import mpv
from PySide6.QtCore import QObject, QTimer, Signal

from zapada.app.player.mix_output import AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE
from zapada.app.player.mpv_video import install_cycle_free_mpv_errors, is_headless, log_mpv_message

logger = logging.getLogger(__name__)

PREVIEW_SECONDS = 10.0


def centered_start(duration: float, length: float = PREVIEW_SECONDS) -> float:
    """Dónde empieza la escucha: el tramo de `length` segundos del centro de la pieza (desde el principio si la pieza
    es más corta o no se sabe cuánto dura)."""
    return max(0.0, (duration - length) / 2)


def is_null_output() -> bool:
    return is_headless() or os.environ.get(AUDIO_DEVICE_ENV, "") == NULL_AUDIO_DEVICE


class AudioPreview(QObject):
    """`playing_changed` avisa cuando empieza y cuando termina (sola a los PREVIEW_SECONDS o con `stop`); `failed`
    trae el detalle si mpv no pudo arrancar."""

    playing_changed = Signal(bool)
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.player: mpv.MPV | None = None
        self._end_timer = QTimer(self)
        self._end_timer.setSingleShot(True)
        self._end_timer.setInterval(round(PREVIEW_SECONDS * 1000))
        self._end_timer.timeout.connect(self.stop)

    @property
    def is_playing(self) -> bool:
        return self.player is not None

    def play(self, audio_file: Path, duration: float) -> None:
        """Reproduce PREVIEW_SECONDS del centro de `audio_file`; si ya sonaba, vuelve a empezar."""
        self.stop()
        options = {"config": False, "video": False, "idle": True, "start": f"{centered_start(duration):.3f}",
                   "length": f"{PREVIEW_SECONDS:.3f}", "log_handler": log_mpv_message, "loglevel": "warn"}
        if is_null_output():
            options["ao"] = "null"
        # libmpv exige el locale numérico C o termina el proceso.
        locale.setlocale(locale.LC_NUMERIC, "C")
        install_cycle_free_mpv_errors()
        try:
            player = mpv.MPV(**options)
            player.play(str(audio_file))
        except (OSError, SystemError, mpv.ShutdownError) as error:
            logger.error("No se pudo reproducir la escucha de %s: %s", audio_file, error)
            self.failed.emit(str(error))
            return
        self.player = player
        self._end_timer.start()
        self.playing_changed.emit(True)

    def stop(self) -> None:
        self._end_timer.stop()
        if self.player is None:
            return
        player, self.player = self.player, None
        player.terminate()
        self.playing_changed.emit(False)
