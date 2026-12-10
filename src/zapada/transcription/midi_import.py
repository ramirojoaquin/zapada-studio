"""Importa un .mid cualquiera como fuente de notas de una obra: lo lee con su mapa de tempos real y lo guarda en el
formato del contrato (docs/formats.md): `midi/midi.notes.json` y `midi/midi.mid` (PPQ 480, 120 BPM)."""
from __future__ import annotations

from pathlib import Path

import mido

from zapada.errors import CodedError
from zapada.transcription.notes_io import (
    MAX_PITCH,
    MIN_PITCH,
    SUSTAIN_CONTROLLER,
    apply_saved_hands,
    sort_notes,
    write_midi_file,
    write_notes_file,
)

MIDI_SOURCE = "midi"
DRUM_CHANNEL = 9


class MidiImportError(CodedError):
    """El .mid no se pudo leer o no tiene notas de piano (la app arma el mensaje desde el código)."""


def read_general_midi(path: Path) -> tuple[list[dict], list[dict], float]:
    """(notas, pedal, duración en segundos) de un .mid de cualquier tipo, tempo variable incluido.

    Se descartan la percusión (canal 10) y las notas fuera del rango del piano (21 a 108). Las notas que nunca
    se sueltan terminan al final del archivo."""
    try:
        midi = mido.MidiFile(str(path))
        messages = list(midi)
    except (OSError, EOFError, ValueError, KeyError, IndexError) as error:
        raise MidiImportError("midi-invalid", str(error), name=path.name) from error
    notes: list[dict] = []
    pedal: list[dict] = []
    open_notes: dict[tuple[int, int], tuple[float, int]] = {}
    pedal_start: float | None = None
    now = 0.0
    for message in messages:
        now += message.time
        if message.type in ("note_on", "note_off"):
            if message.channel == DRUM_CHANNEL:
                continue
            key = (message.channel, message.note)
            if message.type == "note_on" and message.velocity > 0:
                open_notes.setdefault(key, (now, message.velocity))
            elif key in open_notes:
                start, velocity = open_notes.pop(key)
                notes.append({"pitch": message.note, "start": start, "end": now, "velocity": velocity, "hand": None})
        elif message.type == "control_change" and message.control == SUSTAIN_CONTROLLER:
            if message.value >= 64 and pedal_start is None:
                pedal_start = now
            elif message.value < 64 and pedal_start is not None:
                pedal.append({"start": pedal_start, "end": now})
                pedal_start = None
    for (_, pitch), (start, velocity) in open_notes.items():
        notes.append({"pitch": pitch, "start": start, "end": now, "velocity": velocity, "hand": None})
    if pedal_start is not None:
        pedal.append({"start": pedal_start, "end": now})
    piano_notes = [note for note in notes if MIN_PITCH <= note["pitch"] <= MAX_PITCH and note["end"] > note["start"]]
    if not piano_notes:
        raise MidiImportError("midi-no-piano-notes", name=path.name)
    return sort_notes(piano_notes), pedal, now


def import_midi_notes(source: Path, midi_dir: Path) -> float:
    """Escribe midi.notes.json y midi.mid en `midi_dir`; devuelve la duración del archivo en segundos."""
    notes, pedal, duration = read_general_midi(source)
    write_notes_file(midi_dir / f"{MIDI_SOURCE}.notes.json", MIDI_SOURCE, notes, pedal)
    write_midi_file(midi_dir / f"{MIDI_SOURCE}.mid", apply_saved_hands(midi_dir / f"{MIDI_SOURCE}.notes.json", notes),
                    pedal)
    return duration
