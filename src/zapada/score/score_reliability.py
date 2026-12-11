"""Si una obra tiene una partitura con tiempo confiable (compases, métrica y tonalidad) o solo notas sueltas.

- Una obra de partitura (MusicXML, MuseScore o lectura óptica) trae su notación: confiable.
- Un MIDI es confiable solo si su archivo original está cuantizado (exportado de un programa de notación). La copia de
  trabajo `midi/midi.mid` se reescribe a 120 BPM y pierde la grilla, así que se juzga el original.
- Una obra de audio o video sale de la transcripción del audio, que no da compases, métrica ni tonalidad: no
confiable."""
from __future__ import annotations

import logging
from pathlib import Path

from zapada.transcription.midi_quantization import is_quantized
from zapada.works.media import MediaKind

logger = logging.getLogger(__name__)

# Motivos por los que la partitura con tiempo no es confiable (None es que sí lo es).
REASON_TRANSCRIBED_AUDIO = "transcribed-audio"
REASON_LIVE_MIDI = "live-midi"

# Resultado de is_quantized por archivo (ruta, fecha de modificación, tamaño): se lee una vez por obra abierta.
_quantization_cache: dict[tuple[str, int, int], bool] = {}


def is_original_midi_quantized(path: Path) -> bool:
    """is_quantized con caché; un MIDI ilegible no es confiable y se registra con su ruta."""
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
    """None si la obra tiene una partitura con tiempo confiable; si no, el motivo."""
    if kind == MediaKind.SCORE:
        return None
    if kind == MediaKind.MIDI:
        if original_midi is not None and original_midi.is_file() and is_original_midi_quantized(original_midi):
            return None
        return REASON_LIVE_MIDI
    return REASON_TRANSCRIBED_AUDIO
