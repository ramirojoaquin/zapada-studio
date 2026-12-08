"""Pruebas de la confiabilidad de la partitura con tiempo según el origen de la obra."""
import logging
import random

from zapada.works.media import MediaKind
from zapada.score.score_reliability import (
    REASON_LIVE_MIDI, REASON_TRANSCRIBED_AUDIO, find_unreliable_reason,
)
from test_midi_quantization import grid_onsets, write_midi


def test_score_work_is_reliable():
    assert find_unreliable_reason(MediaKind.SCORE, None) is None


def test_quantized_midi_is_reliable(tmp_path):
    original = write_midi(tmp_path / "original.mid", grid_onsets())
    assert find_unreliable_reason(MediaKind.MIDI, original) is None


def test_live_midi_is_not_reliable(tmp_path):
    generator = random.Random(3)
    onsets = sorted(generator.randrange(0, 40000) for _ in range(60))
    original = write_midi(tmp_path / "original.mid", onsets)
    assert find_unreliable_reason(MediaKind.MIDI, original) == REASON_LIVE_MIDI


def test_midi_without_original_is_not_reliable(tmp_path):
    assert find_unreliable_reason(MediaKind.MIDI, None) == REASON_LIVE_MIDI
    assert find_unreliable_reason(MediaKind.MIDI, tmp_path / "missing.mid") == REASON_LIVE_MIDI


def test_unreadable_midi_is_not_reliable_and_is_logged(tmp_path, caplog):
    broken = tmp_path / "original.mid"
    broken.write_bytes(b"not a midi file")
    with caplog.at_level(logging.ERROR):
        assert find_unreliable_reason(MediaKind.MIDI, broken) == REASON_LIVE_MIDI
    assert str(broken) in caplog.text


def test_audio_and_video_are_never_reliable():
    assert find_unreliable_reason(MediaKind.AUDIO, None) == REASON_TRANSCRIBED_AUDIO
    assert find_unreliable_reason(MediaKind.VIDEO, None) == REASON_TRANSCRIBED_AUDIO
