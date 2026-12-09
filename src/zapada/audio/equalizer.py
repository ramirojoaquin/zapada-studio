"""Ecualizador de una pista del mezclador (COMP-18): pasa altos, graves y agudos de estante y una banda de medios con
frecuencia, todos filtros IIR de 2º orden (biquads de las fórmulas de Robert Bristow-Johnson) sin retardo. Sin Qt.

Lo usan los 3 caminos de render de la mezcla con el mismo código (`track_mix.render_block`): la mezcla en vivo, el
proxy de Optimizar y la exportación de video y de audio, así el ecualizador suena igual en los tres. Cada pista lleva
su propio estado de filtro y una cadena de ajustes (`EqChain`): una hija o una unidad curada ecualiza con los de su
madre y después con los suyos. Un cambio de ajustes se rampa con un cruce corto entre el filtro viejo y el nuevo, como
la ganancia y el panorama, para que girar una perilla no haga clic."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass

import numpy as np
from scipy.signal import sosfilt

from zapada.errors import CodedError

# Rango de las perillas: las bandas suben o bajan hasta 12 dB; los medios se mueven entre estas frecuencias.
MAX_BAND_DB = 12.0
MIN_MID_HZ = 200.0
MAX_MID_HZ = 5000.0
DEFAULT_MID_HZ = 1000.0
# El pasa altos corta entre estas frecuencias; 0 lo apaga.
MIN_HIGH_PASS_HZ = 20.0
MAX_HIGH_PASS_HZ = 500.0
# Frecuencias de cambio de los estantes y ancho de los medios.
LOW_SHELF_HZ = 150.0
HIGH_SHELF_HZ = 5000.0
MID_QUALITY = 0.9
BUTTERWORTH_QUALITY = 1.0 / math.sqrt(2.0)
# Cuánto cambia un ajuste por debajo del cual no se rehace el filtro (ruido del deslizador).
GAIN_EPSILON_DB = 1e-6
BAND_KINDS = ("high_pass", "low", "mid", "high")


@dataclass(frozen=True)
class EqSettings:
    """Los 5 ajustes de una pista: graves, medios y agudos en dB (0 es plano), frecuencia de los medios y corte del
    pasa altos (0 lo apaga). El valor por omisión deja el sonido tal cual."""

    low_db: float = 0.0
    mid_db: float = 0.0
    mid_hz: float = DEFAULT_MID_HZ
    high_db: float = 0.0
    high_pass_hz: float = 0.0

    def is_flat(self) -> bool:
        """No cambia el sonido: sin ganancia en ninguna banda y sin pasa altos (la frecuencia de los medios no cuenta)."""
        return (abs(self.low_db) < GAIN_EPSILON_DB and abs(self.mid_db) < GAIN_EPSILON_DB
                and abs(self.high_db) < GAIN_EPSILON_DB and self.high_pass_hz <= 0.0)

    def validated(self, field_name: str = "eq") -> EqSettings:
        """Los mismos ajustes si están en rango; fuera de rango es un error explícito, no se corrige en silencio."""
        for name, value, low, high in (("low", self.low_db, -MAX_BAND_DB, MAX_BAND_DB),
                                       ("mid", self.mid_db, -MAX_BAND_DB, MAX_BAND_DB),
                                       ("high", self.high_db, -MAX_BAND_DB, MAX_BAND_DB),
                                       ("mid_hz", self.mid_hz, MIN_MID_HZ, MAX_MID_HZ),
                                       ("high_pass", self.high_pass_hz, 0.0, MAX_HIGH_PASS_HZ)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise CodedError("mix-state-invalid", f"{field_name}.{name}={value!r} fuera de {low} a {high}")
        if 0.0 < self.high_pass_hz < MIN_HIGH_PASS_HZ:
            raise CodedError("mix-state-invalid", f"{field_name}.high_pass={self.high_pass_hz!r} fuera de 0 y de "
                                                  f"{MIN_HIGH_PASS_HZ} a {MAX_HIGH_PASS_HZ}")
        return self


FLAT_EQ = EqSettings()
# Lo que se aplica a una pista: los ajustes de sus madres y los suyos, sin los planos.
EqChain = tuple[EqSettings, ...]


def eq_payload(settings: EqSettings) -> dict[str, float]:
    """Los ajustes como se guardan en obra.json y viajan por el CLI."""
    return {"low": settings.low_db, "mid": settings.mid_db, "mid_hz": settings.mid_hz, "high": settings.high_db,
            "high_pass": settings.high_pass_hz}


def read_eq_payload(raw: object, field_name: str = "eq") -> EqSettings:
    """Los ajustes de un `eq` guardado; lo que falte vale el valor por omisión."""
    if not isinstance(raw, dict):
        raise CodedError("mix-state-invalid", f"{field_name} no es un objeto")
    return EqSettings(low_db=raw.get("low", 0.0), mid_db=raw.get("mid", 0.0), mid_hz=raw.get("mid_hz", DEFAULT_MID_HZ),
                      high_db=raw.get("high", 0.0), high_pass_hz=raw.get("high_pass", 0.0)).validated(field_name)


def chain_to_text(chain: EqChain) -> str:
    """La cadena en una línea de JSON para el argumento `--eq pista=<json>` del CLI."""
    return json.dumps([eq_payload(settings) for settings in chain], separators=(",", ":"), sort_keys=True)


def chain_from_text(text: str) -> EqChain:
    """La inversa de `chain_to_text`; un texto que no es una cadena válida es un error explícito."""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise CodedError("mix-state-invalid", f"eq ilegible: {error}") from error
    if not isinstance(parsed, list):
        raise CodedError("mix-state-invalid", "eq no es una lista")
    return tuple(read_eq_payload(entry) for entry in parsed)


def non_flat(*settings: EqSettings) -> EqChain:
    """La cadena con los ajustes dados, sin los planos."""
    return tuple(entry for entry in settings if not entry.is_flat())


# Diseño de los filtros ---------------------------------------------------------------------------------------------


def _shelf(sample_rate: int, frequency: float, gain_db: float, is_high: bool) -> np.ndarray:
    """Estante de pendiente 1 (RBJ): graves (`is_high` False) o agudos."""
    amplitude = 10.0 ** (gain_db / 40.0)
    omega = 2.0 * math.pi * frequency / sample_rate
    cosine, sine = math.cos(omega), math.sin(omega)
    alpha = sine / 2.0 * math.sqrt(2.0)
    root = 2.0 * math.sqrt(amplitude) * alpha
    if is_high:
        b0 = amplitude * ((amplitude + 1) + (amplitude - 1) * cosine + root)
        b1 = -2.0 * amplitude * ((amplitude - 1) + (amplitude + 1) * cosine)
        b2 = amplitude * ((amplitude + 1) + (amplitude - 1) * cosine - root)
        a0 = (amplitude + 1) - (amplitude - 1) * cosine + root
        a1 = 2.0 * ((amplitude - 1) - (amplitude + 1) * cosine)
        a2 = (amplitude + 1) - (amplitude - 1) * cosine - root
    else:
        b0 = amplitude * ((amplitude + 1) - (amplitude - 1) * cosine + root)
        b1 = 2.0 * amplitude * ((amplitude - 1) - (amplitude + 1) * cosine)
        b2 = amplitude * ((amplitude + 1) - (amplitude - 1) * cosine - root)
        a0 = (amplitude + 1) + (amplitude - 1) * cosine + root
        a1 = -2.0 * ((amplitude - 1) + (amplitude + 1) * cosine)
        a2 = (amplitude + 1) + (amplitude - 1) * cosine - root
    return np.array([b0, b1, b2, a0, a1, a2]) / a0


def _peak(sample_rate: int, frequency: float, gain_db: float) -> np.ndarray:
    """Campana de los medios (RBJ)."""
    amplitude = 10.0 ** (gain_db / 40.0)
    omega = 2.0 * math.pi * frequency / sample_rate
    alpha = math.sin(omega) / (2.0 * MID_QUALITY)
    cosine = math.cos(omega)
    b0, b1, b2 = 1.0 + alpha * amplitude, -2.0 * cosine, 1.0 - alpha * amplitude
    a0, a1, a2 = 1.0 + alpha / amplitude, -2.0 * cosine, 1.0 - alpha / amplitude
    return np.array([b0, b1, b2, a0, a1, a2]) / a0


def _high_pass(sample_rate: int, frequency: float) -> np.ndarray:
    """Pasa altos de 2º orden (Butterworth, 12 dB por octava)."""
    omega = 2.0 * math.pi * frequency / sample_rate
    alpha = math.sin(omega) / (2.0 * BUTTERWORTH_QUALITY)
    cosine = math.cos(omega)
    b0, b1, b2 = (1.0 + cosine) / 2.0, -(1.0 + cosine), (1.0 + cosine) / 2.0
    a0, a1, a2 = 1.0 + alpha, -2.0 * cosine, 1.0 - alpha
    return np.array([b0, b1, b2, a0, a1, a2]) / a0


def design_sections(settings: EqSettings, sample_rate: int) -> dict[str, np.ndarray]:
    """Las secciones de 2º orden (filas SOS) de una pista, por banda; las bandas planas no tienen sección."""
    nyquist_limit = sample_rate * 0.45
    sections: dict[str, np.ndarray] = {}
    if settings.high_pass_hz > 0.0:
        sections["high_pass"] = _high_pass(sample_rate, min(settings.high_pass_hz, nyquist_limit))
    if abs(settings.low_db) >= GAIN_EPSILON_DB:
        sections["low"] = _shelf(sample_rate, LOW_SHELF_HZ, settings.low_db, is_high=False)
    if abs(settings.mid_db) >= GAIN_EPSILON_DB:
        sections["mid"] = _peak(sample_rate, min(settings.mid_hz, nyquist_limit), settings.mid_db)
    if abs(settings.high_db) >= GAIN_EPSILON_DB:
        sections["high"] = _shelf(sample_rate, min(HIGH_SHELF_HZ, nyquist_limit), settings.high_db, is_high=True)
    return sections


def chain_response_db(chain: EqChain, frequency: float, sample_rate: int) -> float:
    """Ganancia en dB de la cadena a `frequency`, calculada de los coeficientes (para dibujar y para las pruebas)."""
    omega = 2.0 * math.pi * frequency / sample_rate
    point = complex(math.cos(omega), -math.sin(omega))
    response = 1.0 + 0.0j
    for settings in chain:
        for row in design_sections(settings, sample_rate).values():
            numerator = row[0] + row[1] * point + row[2] * point ** 2
            denominator = row[3] + row[4] * point + row[5] * point ** 2
            response *= numerator / denominator
    return 20.0 * math.log10(max(abs(response), 1e-12))


# Estado y proceso --------------------------------------------------------------------------------------------------

StageKey = tuple[int, str]


class _Filter:
    """Una cadena diseñada con el estado (2 cuadros de retardo por canal) de cada sección."""

    def __init__(self, chain: EqChain, sample_rate: int) -> None:
        self.chain = chain
        self.sections: dict[StageKey, np.ndarray] = {}
        for index, settings in enumerate(chain):
            for kind, row in design_sections(settings, sample_rate).items():
                self.sections[(index, kind)] = row
        self.state = {key: np.zeros((2, 2)) for key in self.sections}

    def inherit_state(self, other: _Filter) -> None:
        """Toma el estado de las secciones que `other` también tiene: un cambio de ajuste no corta la señal."""
        for key in self.state.keys() & other.state.keys():
            self.state[key] = other.state[key].copy()

    def clone(self) -> _Filter:
        copy = _Filter.__new__(_Filter)
        copy.chain, copy.sections = self.chain, self.sections
        copy.state = {key: value.copy() for key, value in self.state.items()}
        return copy

    def reset(self) -> None:
        for value in self.state.values():
            value[:] = 0.0

    def run(self, block: np.ndarray) -> np.ndarray:
        """El bloque (2, n) float32 filtrado, con el estado que sigue al del bloque anterior."""
        if not self.sections:
            return block
        keys = list(self.sections)
        rows = np.stack([self.sections[key] for key in keys])
        initial = np.stack([self.state[key] for key in keys])
        filtered, final = sosfilt(rows, block.astype(np.float64), axis=-1, zi=initial)
        for position, key in enumerate(keys):
            self.state[key] = final[position]
        return filtered.astype(np.float32)


class _TrackEqualizer:
    def __init__(self, filter_: _Filter) -> None:
        self.filter = filter_
        self.previous: _Filter | None = None
        self.next_frame: int | None = None


class EqualizerBank:
    """El ecualizador de cada fuente de una mezcla (por el mismo nombre que su ganancia): ajustes, estado de los filtros
    y rampa de los cambios. Cada fuente se procesa por bloques consecutivos; si un bloque no empieza donde terminó el
    anterior (un salto, el loop, una pista que estuvo callada) el filtro arranca de cero."""

    def __init__(self, sample_rate: int) -> None:
        self.sample_rate = sample_rate
        self._tracks: dict[str, _TrackEqualizer] = {}

    def has_chain(self, name: str) -> bool:
        return name in self._tracks

    def set_chains(self, chains: dict[str, EqChain] | None, is_ramped: bool = False) -> None:
        """Los ajustes de cada fuente (las que no están, o con la cadena vacía, quedan planas). Con `is_ramped`, el
        próximo bloque de cada fuente que cambió cruza del filtro viejo al nuevo."""
        wanted = {name: chain for name, chain in (chains or {}).items() if chain}
        for name in list(self._tracks):
            if name not in wanted:
                if is_ramped:
                    self._retire(name)
                else:
                    del self._tracks[name]
        for name, chain in wanted.items():
            existing = self._tracks.get(name)
            if existing is not None and existing.filter.chain == chain:
                continue
            fresh = _Filter(chain, self.sample_rate)
            if existing is None:
                self._tracks[name] = _TrackEqualizer(fresh)
                continue
            fresh.inherit_state(existing.filter)
            existing.previous = existing.filter.clone() if is_ramped else None
            existing.filter = fresh

    def _retire(self, name: str) -> None:
        """La fuente ya no tiene ajustes: queda un filtro plano que cruza desde el viejo y después se borra."""
        existing = self._tracks[name]
        existing.previous = existing.filter.clone()
        existing.filter = _Filter((), self.sample_rate)

    def process(self, name: str, block: np.ndarray, start_frame: int, ramp_frames: int = 0) -> np.ndarray:
        """El bloque de la fuente ecualizado; el que no tiene ajustes vuelve igual."""
        track = self._tracks.get(name)
        if track is None:
            return block
        if track.next_frame != start_frame:
            track.filter.reset()
            track.previous = None
        track.next_frame = start_frame + block.shape[1]
        filtered = track.filter.run(block)
        if track.previous is not None and ramp_frames > 0 and block.shape[1] > 0:
            length = min(ramp_frames, block.shape[1])
            old = track.previous.run(block[:, :length])
            fade = np.linspace(0.0, 1.0, length, dtype=np.float32)
            filtered = np.array(filtered, copy=True)
            filtered[:, :length] = old * (1.0 - fade) + filtered[:, :length] * fade
        track.previous = None
        if not track.filter.sections:
            del self._tracks[name]
        return filtered
