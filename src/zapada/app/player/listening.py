"""What is heard and at what gain: the recording or the transcription, with mpv's cubic volume curve for the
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

DEFAULT_LISTENING_MODE = ListeningMode.ORIGINAL
LISTENING_LABELS = {
    ListeningMode.ORIGINAL: QT_TRANSLATE_NOOP("Listening", "Original"),
    ListeningMode.TRANSCRIPTION: QT_TRANSLATE_NOOP("Listening", "MIDI"),
}


def listening_label(mode: ListeningMode) -> str:
    return QCoreApplication.translate("Listening", LISTENING_LABELS[mode])


def describe_sources(midi_count: int, track_count: int, sung_count: int = 0, is_mixed: bool = False) -> str:
    """What the tracks play, in the words of the viewer header (their recording or MIDI): said the same in the Audio
    panel and the Tracks panel. `is_mixed`: the mix of the tracks is not the recording as it is (M, S, volume)."""
    if track_count == 0:
        return ""
    if midi_count == 0:
        text = (QCoreApplication.translate("Listening", "Every track plays its recording, with your mix.") if is_mixed
                else QCoreApplication.translate("Listening", "Every track plays its recording."))
    elif midi_count == track_count:
        text = QCoreApplication.translate("Listening", "Every track plays as MIDI.")
    else:
        text = QCoreApplication.translate("Listening", "%n track(s) play as MIDI; the rest play their recording.",
                                          None, midi_count)
    if sung_count:
        sung = QCoreApplication.translate("Listening", "The lead vocals sing their lyrics with the synthetic voice.")
        text = f"{sung} {text}" if midi_count else sung
    return text


def listening_gains(mode: ListeningMode, has_recording: bool) -> tuple[float, float]:
    """Gain of the mpv audio and of the live piano according to what is heard. A work without a recording (score or
    MIDI) has no other sound than its notes: with the live piano only the piano sounds, in any mode."""
    if not has_recording or mode == ListeningMode.TRANSCRIPTION:
        return 0.0, 1.0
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
