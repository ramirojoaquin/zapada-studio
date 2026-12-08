"""Altura y tempo: el modo independiente (cada uno por su lado) y el acoplado (como un plato giradiscos).

Aquí vive solo la lógica de los modos y qué se le pide al motor de audio; el motor (hoy mpv con Rubber Band R3 para
el estiramiento independiente y el remuestreo de soxr para el acoplado) se aplica en `apply_audio_settings`, el único
lugar que habría que cambiar si el estiramiento pasa a otro motor.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

# Remuestreo de alta calidad para el modo acoplado: soxr con la precisión máxima (33 bits), sin estirar el sonido.
HIGH_QUALITY_RESAMPLER = "resampler=soxr,precision=33"
SEMITONES_PER_OCTAVE = 12.0
CENTS_PER_SEMITONE = 100.0
# Afinación fina (COMP-03): hasta medio semitono hacia cada lado y el La de referencia entre 415 Hz (barroco) y 466 Hz.
# Las obras se asumen grabadas con La = 440 Hz: elegir otro La las lleva a esa afinación.
MIN_FINE_CENTS = -50
MAX_FINE_CENTS = 50
DEFAULT_FINE_CENTS = 0
STANDARD_REFERENCE_HZ = 440
MIN_REFERENCE_HZ = 415
MAX_REFERENCE_HZ = 466
DEFAULT_REFERENCE_HZ = STANDARD_REFERENCE_HZ
# Estiramiento del modo independiente: Rubber Band R3 ("finer"), el motor que ganó la prueba a ciegas del autor frente
# a scaletempo2. Con `audio-pitch-correction=yes` mpv le pasa a este filtro la velocidad y la altura; mpv no inserta
# scaletempo2 mientras el filtro esté en la cadena.
STRETCH_FILTER = ("rubberband=engine=finer:pitch=quality:formant=shifted:transients=mixed:detector=compound"
                  ":phase=laminar:window=standard")
STRETCH_FILTER_NAME = "rubberband"


@dataclass(frozen=True, slots=True)
class AudioSettings:
    """Lo que se le pide al motor: velocidad de reproducción, razón de altura y si se corrige la altura al
    cambiar la velocidad (estiramiento) o se deja que la velocidad arrastre la altura (remuestreo)."""

    speed: float
    pitch_ratio: float
    is_pitch_corrected: bool


def transpose_to_pitch_ratio(semitones: float) -> float:
    return 2.0 ** (semitones / SEMITONES_PER_OCTAVE)


def reference_to_cents(reference_hz: float) -> float:
    """Cents que separan el La de referencia del La = 440 Hz de las obras (432 Hz son unos -31,8 cents)."""
    return CENTS_PER_SEMITONE * SEMITONES_PER_OCTAVE * math.log2(reference_hz / STANDARD_REFERENCE_HZ)


def fine_tuning_semitones(fine_cents: float, reference_hz: float = DEFAULT_REFERENCE_HZ) -> float:
    """Lo que la afinación fina suma a la transposición, en semitonos fraccionarios: los cents más los del La."""
    return (fine_cents + reference_to_cents(reference_hz)) / CENTS_PER_SEMITONE


def clamp_fine_cents(cents: float) -> int:
    return round(max(MIN_FINE_CENTS, min(MAX_FINE_CENTS, cents)))


def clamp_reference_hz(reference_hz: float) -> int:
    return round(max(MIN_REFERENCE_HZ, min(MAX_REFERENCE_HZ, reference_hz)))


def coupled_rate(semitones: float) -> float:
    """Velocidad del modo acoplado: subir un semitono acelera lo mismo que sube la altura."""
    return transpose_to_pitch_ratio(semitones)


def coupled_speed_percent(semitones: float) -> int:
    """Velocidad que muestra la interfaz en el modo acoplado (redondeada; el motor usa la razón exacta)."""
    return round(coupled_rate(semitones) * 100)


def plan_audio(is_coupled: bool, speed_percent: int, semitones: float) -> AudioSettings:
    """Acoplado: la velocidad sale de la transposición, la altura del motor queda en 1 y no se corrige.
    Independiente: la velocidad es la del usuario y la transposición se aplica como altura, con corrección.
    `semitones` ya trae la afinación fina (`fine_tuning_semitones`) sumada a los semitonos enteros."""
    if is_coupled:
        return AudioSettings(speed=coupled_rate(semitones), pitch_ratio=1.0, is_pitch_corrected=False)
    return AudioSettings(speed=speed_percent / 100, pitch_ratio=transpose_to_pitch_ratio(semitones),
                         is_pitch_corrected=True)


def apply_audio_settings(player, settings: AudioSettings) -> None:
    """Pasa los ajustes a mpv: la cadena de filtros (con el estiramiento solo si se corrige la altura; el acoplado es
    remuestreo puro), luego la corrección, la altura y la velocidad. La cadena solo se toca al cambiar de modo: hacerlo
    con un filtro de estiramiento que arranca o se corta a media señal da un chasquido (medido), mientras que
    cambiar velocidad o altura con el filtro puesto no suena a nada."""
    is_filter_active = any(entry.get("name") == STRETCH_FILTER_NAME for entry in player.af)
    if settings.is_pitch_corrected and not is_filter_active:
        player.command("af", "set", STRETCH_FILTER)
    elif not settings.is_pitch_corrected and is_filter_active:
        player.command("af", "set", "")
    player.audio_pitch_correction = settings.is_pitch_corrected
    player.pitch = settings.pitch_ratio
    player.speed = settings.speed
