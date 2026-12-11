"""Whether a work has a score with reliable timing (bars, meter and key) or only loose notes.

- A score work (MusicXML, MuseScore or optical reading) brings its notation: reliable.
- A MIDI is reliable only if its original file is quantized (exported from a notation program). The working copy
  `midi/midi.mid` is rewritten at 120 BPM and loses the grid, so the original is judged.
- An audio or video work comes from the audio transcription, which gives no bars, meter or key: not reliable."""
from __future__ import annotations

import logging
from pathlib import Path

from zapada.transcription.midi_quantization import is_quantized
from zapada.works.media import MediaKind

logger = logging.getLogger(__name__)

# Reasons why the timed score is not reliable (None means it is).
REASON_TRANSCRIBED_AUDIO = "transcribed-audio"
REASON_LIVE_MIDI = "live-midi"

# Result of is_quantized per file (path, modification date, size): it is read once per open work.
_quantization_cache: dict[tuple[str, int, int], bool] = {}


def is_original_midi_quantized(path: Path) -> bool:
    """is_quantized with a cache; an unreadable MIDI is not reliable and is logged with its path."""
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        if key not in _quantization_cache:
            _quantization_cache[key] = is_quantized(path)
        return _quantization_cache[key]
    except (OSError, EOFError, ValueError, KeyError, IndexError) as error:
        logger.error("No se pudo leer el MIDI original %s para juzgar su cuantización: %s", path, error)
        return False


def find_unreliable_reason(kind: MediaKind, original_midi: Path | None) -> str | None:
    """None if the work has a score with reliable timing; otherwise, the reason."""
    if kind == MediaKind.SCORE:
        return None
    if kind == MediaKind.MIDI:
        if original_midi is not None and original_midi.is_file() and is_original_midi_quantized(original_midi):
            return None
        return REASON_LIVE_MIDI
    return REASON_TRANSCRIBED_AUDIO
