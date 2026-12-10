"""What is heard and at what gain: the recording, the transcription or both, with mpv's cubic volume curve for the
recording, the live piano and the track mix."""
from __future__ import annotations

from enum import Enum

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from zapada.audio.live_piano import LIVE_OUTPUT_GAIN

# mpv's volume is cubic: the amplitude is (volume / 100) ** 3. The live piano, the track mix and the master fader
# follow the same curve so one volume control moves them all alike.
VOLUME_CURVE_EXPONENT = 3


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
    """Gains of the original and of the transcription in "Both": balance goes from 0 (original only) to 1 (transcription
    only); the center leaves both at full volume."""
    original_gain = 1.0 if balance <= 0.5 else 2.0 * (1.0 - balance)
    transcription_gain = 1.0 if balance >= 0.5 else 2.0 * balance
    return original_gain, transcription_gain


def listening_gains(mode: ListeningMode, balance: float, has_recording: bool) -> tuple[float, float]:
    """Gain of the mpv audio and of the live piano according to what is heard. A work without a recording (score or
    MIDI) has no other sound than its notes: with the live piano only the piano sounds, in any mode."""
    if not has_recording or mode == ListeningMode.TRANSCRIPTION:
        return 0.0, 1.0
    if mode == ListeningMode.BOTH:
        return mix_gains(balance)
    return 1.0, 0.0


def mpv_volume(volume_percent: int, gain: float) -> float:
    """mpv's volume is cubic, so the gain is applied through its cube root."""
    return volume_percent * gain ** (1.0 / VOLUME_CURVE_EXPONENT)


def live_piano_amplitude(volume_percent: int, gain: float) -> float:
    """The same cubic curve as mpv, so the volume control moves both alike."""
    return (volume_percent / 100.0) ** VOLUME_CURVE_EXPONENT * gain * LIVE_OUTPUT_GAIN


def mix_amplitude(volume_percent: int, gain: float) -> float:
    """Volume of the track mix with mpv's cubic curve: it sounds as loud as the original."""
    return (volume_percent / 100.0) ** VOLUME_CURVE_EXPONENT * gain


def build_mix_filter(original_id: int, transcription_id: int, balance: float) -> str:
    """lavfi-complex filter that mixes the original audio and the transcription (the rendered WAV, when the live piano
    is not available)."""
    original_gain, transcription_gain = mix_gains(balance)
    return (
        f"[aid{original_id}]volume={original_gain:.3f}[original];"
        f"[aid{transcription_id}]volume={transcription_gain:.3f}[transcription];"
        "[original][transcription]amix=inputs=2:duration=longest:normalize=0[ao]"
    )
