"""Limpieza de audio sin IA (COMP-21): zumbido de red de 50 o 60 Hz con sus armónicos, ruido de fondo con una compuerta
espectral (noisereduce, MIT) y clics. Es procesamiento de señal puro (numpy y scipy), sin Qt ni archivos: el paso
`clean-audio` (zapada.works.clean_audio) lo corre y escribe la salida aparte, sin tocar nunca el original.

El audio es (muestras, canales) en float32. Cada etapa se puede apagar con `CleanOptions`."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from scipy import signal
from scipy.ndimage import binary_dilation

logger = logging.getLogger(__name__)

MAINS_FREQUENCIES = (50.0, 60.0)
# Cuánto sobresale el zumbido de lo que lo rodea (dB) para tomarlo como zumbido y no como música.
HUM_DETECTION_DB = 12.0
HUM_NOTCH_Q = 40.0
MAX_HUM_HARMONICS = 8
HUM_WINDOW_SECONDS = 4.0
# Compuerta espectral: cuánto del ruido estimado se resta (1 = todo) y el piso de la máscara.
DEFAULT_NOISE_REDUCTION = 0.85
# Clics: un residuo (cada muestra contra el promedio de sus vecinas) más de CLICK_THRESHOLD veces la desviación robusta
# del residuo, en tramos de a lo sumo CLICK_MAX_SECONDS (más largo ya es parte de la música, como el ataque de un
# platillo).
CLICK_THRESHOLD = 12.0
CLICK_MAX_SECONDS = 0.002
# Piso absoluto (fracción de la escala completa): en señales muy lisas la desviación robusta es 0 y todo sería un clic.
CLICK_MIN_LEVEL = 0.05
CLICK_MARGIN_SAMPLES = 2
# Perfil de ruido: el 10 % de cuadros de 50 ms más calmos.
NOISE_PROFILE_FRACTION = 0.1
NOISE_FRAME_SECONDS = 0.05
# Suavizado de la máscara en frecuencia: el de fábrica (500 Hz) se come las notas sueltas de una música poco densa.
NOISE_SMOOTH_HZ = 100
LEVEL_FLOOR_DB = -120.0


@dataclass(frozen=True)
class CleanOptions:
    """Qué se limpia y cuánto. `mains_hz` en 0 detecta si hay zumbido y de cuál red es."""

    is_hum_removed: bool = True
    is_noise_reduced: bool = True
    are_clicks_removed: bool = True
    mains_hz: float = 0.0
    noise_reduction: float = DEFAULT_NOISE_REDUCTION


@dataclass(frozen=True)
class CleanReport:
    """Lo que se hizo y lo que se midió, antes y después (en dB; el piso de ruido es el nivel de los tramos más
    calmos)."""

    hum_hz: float
    hum_before_db: float
    hum_after_db: float
    clicks_removed: int
    noise_floor_before_db: float
    noise_floor_after_db: float


def to_db(value: float) -> float:
    return max(20.0 * float(np.log10(max(value, 1e-9))), LEVEL_FLOOR_DB)


def noise_floor_db(audio: np.ndarray, rate: int, frame_seconds: float = NOISE_FRAME_SECONDS) -> float:
    """El nivel (RMS, dB) de los tramos más calmos: el décimo percentil de la energía por cuadro."""
    mono = audio.mean(axis=1)
    size = max(int(rate * frame_seconds), 1)
    frames = len(mono) // size
    if frames == 0:
        return to_db(float(np.sqrt(np.mean(mono ** 2))) if len(mono) else 0.0)
    energy = np.sqrt(np.mean(mono[: frames * size].reshape(frames, size) ** 2, axis=1))
    return to_db(float(np.percentile(energy, 10)))


@dataclass(frozen=True, slots=True)
class Spectrum:
    """Power spectrum of the mono mix, measured once with a long Welch window and read by every hum measurement."""

    frequencies: np.ndarray
    power: np.ndarray


def measure_spectrum(audio: np.ndarray, rate: int) -> Spectrum:
    mono = audio.mean(axis=1)
    size = int(min(len(mono), rate * HUM_WINDOW_SECONDS))
    frequencies, power = signal.welch(mono, rate, nperseg=max(size, 256), window="hann")
    return Spectrum(frequencies, power)


def band_level_db(spectrum: Spectrum, frequency: float, half_width_hz: float = 1.0) -> float:
    """El nivel (dB) de una banda angosta alrededor de `frequency`."""
    freqs, power = spectrum.frequencies, spectrum.power
    selected = (freqs >= frequency - half_width_hz) & (freqs <= frequency + half_width_hz)
    if not selected.any():
        return LEVEL_FLOOR_DB
    return to_db(float(np.sqrt(power[selected].sum() * (freqs[1] - freqs[0]))))


def hum_prominence_db(spectrum: Spectrum, frequency: float) -> float:
    """Cuánto sobresale la banda de `frequency` (dB) de las bandas vecinas, de 4 a 12 Hz a cada lado."""
    freqs, power = spectrum.frequencies, spectrum.power
    distance = np.abs(freqs - frequency)
    center = distance <= max(1.0, freqs[1] - freqs[0])
    sides = (distance >= 4.0) & (distance <= 12.0)
    if not center.any() or not sides.any():
        return 0.0
    return 10.0 * float(np.log10(max(float(power[center].max()), 1e-18) / max(float(np.median(power[sides])), 1e-18)))


def detect_mains(spectrum: Spectrum) -> float:
    """50 o 60 Hz si alguno sobresale con claridad de su entorno; 0 si no hay zumbido."""
    best, best_db = 0.0, HUM_DETECTION_DB
    for frequency in MAINS_FREQUENCIES:
        prominence = hum_prominence_db(spectrum, frequency)
        if prominence > best_db:
            best, best_db = frequency, prominence
    return best


def remove_hum(audio: np.ndarray, rate: int, mains_hz: float) -> np.ndarray:
    """Filtros de muesca (fase cero) en la frecuencia de red y en cada armónico por debajo de Nyquist."""
    cleaned = audio.astype(np.float64)
    nyquist = rate / 2
    for harmonic in range(1, MAX_HUM_HARMONICS + 1):
        frequency = mains_hz * harmonic
        if frequency >= nyquist * 0.98:
            break
        numerator, denominator = signal.iirnotch(frequency, HUM_NOTCH_Q, fs=rate)
        cleaned = signal.filtfilt(numerator, denominator, cleaned, axis=0)
    return cleaned.astype(np.float32)


def find_click_mask(channel: np.ndarray, rate: int) -> np.ndarray:
    """Las muestras de los clics de un canal: picos del residuo contra sus vecinas, cortos y bien por encima del
    ruido."""
    residual = np.zeros(len(channel))
    residual[1:-1] = channel[1:-1] - (channel[:-2] + channel[2:]) / 2
    deviation = float(np.median(np.abs(residual))) / 0.6745
    is_peak = np.abs(residual) > max(CLICK_THRESHOLD * deviation, CLICK_MIN_LEVEL)
    longest = max(int(rate * CLICK_MAX_SECONDS), 1)
    labels = np.flatnonzero(np.diff(np.concatenate(([0], is_peak.astype(np.int8), [0]))))
    mask = np.zeros(len(channel), dtype=bool)
    for start, end in zip(labels[::2], labels[1::2], strict=True):
        if end - start <= longest:
            mask[start:end] = True
    return binary_dilation(mask, iterations=CLICK_MARGIN_SAMPLES) if mask.any() else mask


def remove_clicks(audio: np.ndarray, rate: int) -> tuple[np.ndarray, int]:
    """Repara cada clic con una recta entre las muestras sanas de los costados; devuelve el audio y cuántos clics."""
    cleaned = audio.copy()
    count = 0
    for index in range(audio.shape[1]):
        mask = find_click_mask(audio[:, index], rate)
        if not mask.any():
            continue
        good = np.flatnonzero(~mask)
        cleaned[mask, index] = np.interp(np.flatnonzero(mask), good, audio[good, index])
        count += int(np.count_nonzero(np.diff(np.concatenate(([0], mask.astype(np.int8)))) == 1))
    return cleaned, count


def quietest_segment(channel: np.ndarray, rate: int, fraction: float = NOISE_PROFILE_FRACTION) -> np.ndarray:
    """Los cuadros más calmos del canal, juntos: el ruido de fondo sin la música (el perfil que pide la compuerta)."""
    size = max(int(rate * NOISE_FRAME_SECONDS), 1)
    frames = len(channel) // size
    if frames < 4:
        return channel
    blocks = channel[: frames * size].reshape(frames, size)
    energy = np.sqrt(np.mean(blocks ** 2, axis=1))
    count = max(int(frames * fraction), 2)
    return blocks[np.argsort(energy)[:count]].reshape(-1)


def reduce_noise(audio: np.ndarray, rate: int, amount: float = DEFAULT_NOISE_REDUCTION) -> np.ndarray:
    """Compuerta espectral (noisereduce) por canal. El perfil del ruido sale de los tramos más calmos de la propia
    señal, así una nota sostenida no se toma por ruido; sin tramos calmos, el perfil es la señal entera y la
    compuerta es más agresiva con lo estable."""
    import noisereduce

    channels = [noisereduce.reduce_noise(y=audio[:, index], sr=rate, y_noise=quietest_segment(audio[:, index], rate),
                                         stationary=True, prop_decrease=amount, n_jobs=1,
                                         freq_mask_smooth_hz=NOISE_SMOOTH_HZ)
                for index in range(audio.shape[1])]
    return np.stack(channels, axis=1).astype(np.float32)


def clean_audio(audio: np.ndarray, rate: int, options: CleanOptions,
                report_progress: Callable[[float], None] | None = None) -> tuple[np.ndarray, CleanReport]:
    """Aplica las etapas elegidas (zumbido, clics y ruido, en ese orden) y mide el antes y el después.

    `report_progress(fraction)` avisa el avance de 0 a 1."""
    def advance(fraction: float) -> None:
        if report_progress is not None:
            report_progress(fraction)

    cleaned = audio.astype(np.float32)
    spectrum_before = measure_spectrum(cleaned, rate) if options.mains_hz or options.is_hum_removed else None
    mains = options.mains_hz or (detect_mains(spectrum_before) if options.is_hum_removed else 0.0)
    hum_before = band_level_db(spectrum_before, mains) if mains else LEVEL_FLOOR_DB
    floor_before = noise_floor_db(cleaned, rate)
    advance(0.1)
    if options.is_hum_removed and mains:
        cleaned = remove_hum(cleaned, rate, mains)
    advance(0.3)
    clicks = 0
    if options.are_clicks_removed:
        cleaned, clicks = remove_clicks(cleaned, rate)
    advance(0.5)
    if options.is_noise_reduced:
        cleaned = reduce_noise(cleaned, rate, options.noise_reduction)
    advance(0.95)
    peak = float(np.max(np.abs(cleaned))) if cleaned.size else 0.0
    if peak > 1.0:
        cleaned = cleaned / peak
    hum_after = band_level_db(measure_spectrum(cleaned, rate), mains) if mains else LEVEL_FLOOR_DB
    report = CleanReport(
        hum_hz=mains, hum_before_db=hum_before, hum_after_db=hum_after,
        clicks_removed=clicks, noise_floor_before_db=floor_before, noise_floor_after_db=noise_floor_db(cleaned, rate))
    advance(1.0)
    return cleaned, report
