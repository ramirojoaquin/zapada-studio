"""Qué se escucha y con qué ganancia: la grabación, la transcripción o ambas, con la curva cúbica del volumen de mpv
para la grabación, el piano en vivo y la mezcla de pistas."""
from __future__ import annotations

import logging
from enum import Enum

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from zapada.audio.live_piano import LIVE_OUTPUT_GAIN

logger = logging.getLogger(__name__)


class ListeningMode(Enum):
    ORIGINAL = "original"
    TRANSCRIPTION = "midi"
    BOTH = "both"

DEFAULT_LISTENING_MODE = ListeningMode.ORIGINAL
LISTENING_LABELS = {
    ListeningMode.ORIGINAL: QT_TRANSLATE_NOOP("Listening", "Original"),
    ListeningMode.TRANSCRIPTION: QT_TRANSLATE_NOOP("Listening", "MIDI"),
    ListeningMode.BOTH: QT_TRANSLATE_NOOP("Listening", "Both"),
}


def listening_label(mode: ListeningMode) -> str:
    return QCoreApplication.translate("Listening", LISTENING_LABELS[mode])


def mix_gains(balance: float) -> tuple[float, float]:
    """Ganancias del original y de la transcripción en "Both": balance va de 0 (solo original) a 1 (solo
    transcripción); el centro deja ambos a volumen pleno."""
    original_gain = 1.0 if balance <= 0.5 else 2.0 * (1.0 - balance)
    transcription_gain = 1.0 if balance >= 0.5 else 2.0 * balance
    return original_gain, transcription_gain


def listening_gains(mode: ListeningMode, balance: float, has_recording: bool) -> tuple[float, float]:
    """Ganancia del audio de mpv y del piano en vivo según qué se escucha. Una obra sin grabación (partitura o
    MIDI) no tiene otro sonido que sus notas: con el piano en vivo suena solo él, en cualquier modo."""
    if not has_recording or mode == ListeningMode.TRANSCRIPTION:
        return 0.0, 1.0
    if mode == ListeningMode.BOTH:
        return mix_gains(balance)
    return 1.0, 0.0


def mpv_volume(volume_percent: int, gain: float) -> float:
    """El volumen de mpv es cúbico (la amplitud es (volumen/100)^3): la ganancia se aplica con su raíz cúbica."""
    return volume_percent * gain ** (1.0 / 3.0)


def live_piano_amplitude(volume_percent: int, gain: float) -> float:
    """La misma curva cúbica que mpv, para que el control de volumen mueva igual a los dos."""
    return (volume_percent / 100.0) ** 3 * gain * LIVE_OUTPUT_GAIN


def mix_amplitude(volume_percent: int, gain: float) -> float:
    """Volumen de la mezcla de pistas con la curva cúbica de mpv: suena igual de fuerte que el original."""
    return (volume_percent / 100.0) ** 3 * gain


def build_mix_filter(original_id: int, transcription_id: int, balance: float) -> str:
    """Filtro lavfi-complex que mezcla el audio original y la transcripción (el WAV renderizado, cuando el piano en
    vivo no está disponible)."""
    original_gain, transcription_gain = mix_gains(balance)
    return (
        f"[aid{original_id}]volume={original_gain:.3f}[original];"
        f"[aid{transcription_id}]volume={transcription_gain:.3f}[transcription];"
        "[original][transcription]amix=inputs=2:duration=longest:normalize=0[ao]"
    )
