"""Teclas iluminadas (COMP-09) sin Qt: qué teclas de un teclado con luces guía hay que prender en cada instante.

Las notas de la parte que se practica se mandan como notas MIDI por el canal de guía del teclado y se apagan cuando
terminan. A diferencia del acompañamiento (`wait_mode.AccompanimentScheduler`), que calla al pausar, las luces siguen el
instante del reloj: si el modo espera detiene la reproducción en un acorde, ese acorde queda iluminado hasta tocarlo."""
from __future__ import annotations

import numpy as np

from zapada.app.work.wait_mode import DEFAULT_VELOCITY, MIDI_HIGHEST, HandChoice, practiced_mask
from zapada.audio.midi_io import NoteEvent

DEFAULT_GUIDE_CHANNEL = 1  # canal 1 a 16 como lo muestran los teclados; en el cable es el 0
FIRST_GUIDE_CHANNEL = 1
LAST_GUIDE_CHANNEL = 16
LIGHT_LEAD_SECONDS = 0.02  # una nota que está por empezar ya se ve prendida: el reloj llega con un poco de atraso


def guide_wire_channel(channel: int) -> int:
    """El canal 1 a 16 de la interfaz como número de canal del mensaje MIDI (0 a 15)."""
    return min(max(channel, FIRST_GUIDE_CHANNEL), LAST_GUIDE_CHANNEL) - 1


class KeyLightScheduler:
    """Las notas prendidas ahora y los mensajes para pasar de lo prendido a lo que toca prender."""

    def __init__(self, starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, velocities: np.ndarray,
                 hands: np.ndarray, choice: HandChoice) -> None:
        mask = practiced_mask(hands, choice)
        self._starts = starts[mask]
        self._ends = ends[mask]
        self._pitches = pitches[mask]
        self._velocities = velocities[mask]
        self._longest = float((self._ends - self._starts).max()) if len(self._starts) else 0.0
        self._lit: dict[int, int] = {}

    def has_notes(self) -> bool:
        return len(self._starts) > 0

    def lit_pitches(self) -> set[int]:
        return set(self._lit)

    def update(self, now: float, transpose: int) -> list[NoteEvent]:
        """Apaga lo que ya no corresponde y prende lo que empezó; no repite lo que ya está como debe."""
        wanted = self._wanted(now, transpose)
        events = [NoteEvent(False, pitch, 0) for pitch in sorted(self._lit) if pitch not in wanted]
        events += [NoteEvent(True, pitch, velocity) for pitch, velocity in sorted(wanted.items())
                   if pitch not in self._lit]
        self._lit = wanted
        return events

    def silence(self) -> list[NoteEvent]:
        """Apaga todo lo prendido (al apagar la opción, cambiar de obra o cerrar)."""
        events = [NoteEvent(False, pitch, 0) for pitch in sorted(self._lit)]
        self._lit = {}
        return events

    def _wanted(self, now: float, transpose: int) -> dict[int, int]:
        horizon = now + LIGHT_LEAD_SECONDS
        first = int(np.searchsorted(self._starts, now - self._longest, side="left"))
        last = int(np.searchsorted(self._starts, horizon, side="right"))
        wanted: dict[int, int] = {}
        for position in (np.flatnonzero(self._ends[first:last] > now) + first).tolist():
            sent = int(self._pitches[position]) + transpose
            if 0 <= sent <= MIDI_HIGHEST:
                wanted[sent] = int(self._velocities[position]) or DEFAULT_VELOCITY
        return wanted
