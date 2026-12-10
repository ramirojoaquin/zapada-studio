"""Modo de práctica progresiva: sube la velocidad cada cierto número de repeticiones del loop."""
from __future__ import annotations

from dataclasses import dataclass

PRACTICE_TARGET_PERCENT = 100
DEFAULT_START_PERCENT = 50
DEFAULT_STEP_PERCENT = 10
DEFAULT_REPETITIONS = 3
WRAP_END_MARGIN_SECONDS = 0.6
WRAP_START_MARGIN_SECONDS = 0.6


class PracticeSession:
    """Secuencia de velocidades: inicio, inicio+paso, ... hasta 100 %, con N repeticiones en cada una."""

    def __init__(self, start_percent: int, step_percent: int, repetitions: int) -> None:
        if step_percent <= 0 or repetitions <= 0:
            raise ValueError("El paso y las repeticiones deben ser positivos")
        if not 0 < start_percent <= PRACTICE_TARGET_PERCENT:
            raise ValueError("La velocidad inicial debe estar entre 1 y 100")
        self.step_percent = step_percent
        self.repetitions = repetitions
        self.speed_percent = start_percent
        self.repetition = 0
        self.is_finished = False

    def complete_repetition(self) -> bool:
        """Cuenta una vuelta del loop; devuelve True si cambió la velocidad o terminó la sesión."""
        if self.is_finished:
            return False
        self.repetition += 1
        if self.repetition < self.repetitions:
            return False
        if self.speed_percent >= PRACTICE_TARGET_PERCENT:
            self.is_finished = True
            return True
        self.speed_percent = min(self.speed_percent + self.step_percent, PRACTICE_TARGET_PERCENT)
        self.repetition = 0
        return True


@dataclass(frozen=True)
class LoopBounds:
    start: float
    end: float


def has_loop_wrapped(previous_time: float, current_time: float, bounds: LoopBounds) -> bool:
    """True si entre dos lecturas de time-pos el loop A-B volvió de B a A."""
    return (
        previous_time >= bounds.end - WRAP_END_MARGIN_SECONDS
        and current_time < previous_time
        and current_time <= bounds.start + WRAP_START_MARGIN_SECONDS
    )
