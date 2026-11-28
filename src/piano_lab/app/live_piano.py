"""El piano en vivo dentro de la app: carga el SFZ una vez por ejecución en un hilo aparte (sin bloquear la interfaz),
abre la salida de audio solo mientras hace falta y le pasa al motor las notas, la transposición, el loop y el volumen.
Hasta que está listo (o si falla) la app sigue con el WAV renderizado."""
from __future__ import annotations

import logging
import resource
import threading
import time
from collections.abc import Callable
from enum import Enum

from PySide6.QtCore import QObject, Signal

from piano_lab.app.clock import PlaybackClock
from piano_lab.audio_output import SoundDeviceOutput
from piano_lab.errors import CodedError, ErrorInfo
from piano_lab.live_piano import BLOCK_FRAMES, SAMPLE_RATE, LivePianoEngine, PianoEvents
from piano_lab.sfizz_library import SfizzSynth, find_libsfizz, load_library
from piano_lab.soundfont import PIANO_POLYPHONY, PIANO_RESAMPLING_QUALITY, find_piano_sfz

logger = logging.getLogger(__name__)

# Cuadros de cada muestra que quedan en memoria (el resto se lee del disco mientras suena): 8192 a 48 kHz son 170 ms,
# de sobra para que el hilo de lectura de sfizz llegue con el FLAC siguiente.
PRELOAD_FRAMES = 8192


class LivePianoState(Enum):
    IDLE = "idle"
    LOADING = "loading"
    READY = "ready"
    FAILED = "failed"
    CLOSED = "closed"


def load_sfizz_synth() -> SfizzSynth:
    """Crea el sintetizador y carga el piano abierto; lanza CodedError con el motivo si falta algo."""
    library_path = find_libsfizz()
    if library_path is None:
        raise CodedError("live-piano-library-missing")
    sfz = find_piano_sfz()
    if sfz is None:
        raise CodedError("live-piano-sfz-missing")
    synth = SfizzSynth(load_library(library_path), SAMPLE_RATE, BLOCK_FRAMES)
    synth.configure(PIANO_POLYPHONY, PRELOAD_FRAMES, PIANO_RESAMPLING_QUALITY)
    synth.load(sfz)
    return synth


class LivePiano(QObject):
    """Estado del piano en vivo para la interfaz. `synth_loader` y `output_factory` se reemplazan en las pruebas."""

    ready = Signal()
    failed = Signal(object)
    _loaded = Signal(object, float, float)
    _load_failed = Signal(object)

    def __init__(self, clock: PlaybackClock, parent: QObject | None = None,
                 synth_loader: Callable[[], object] = load_sfizz_synth,
                 output_factory: Callable[..., SoundDeviceOutput] = SoundDeviceOutput) -> None:
        super().__init__(parent)
        self.clock = clock
        self.state = LivePianoState.IDLE
        self.error: ErrorInfo | None = None
        self.engine: LivePianoEngine | None = None
        self.output: SoundDeviceOutput | None = None
        self.load_seconds = 0.0
        self.load_resident_bytes = 0.0
        self.events: PianoEvents | None = None
        self.transpose = 0
        self.loop: tuple[float, float] | None = None
        self.gain = 0.0
        self.is_active = False
        self._synth_loader = synth_loader
        self._output_factory = output_factory
        self._loaded.connect(self._on_loaded)
        self._load_failed.connect(self._on_load_failed)

    def is_ready(self) -> bool:
        return self.state == LivePianoState.READY

    def is_loading(self) -> bool:
        return self.state == LivePianoState.LOADING

    def start_loading(self) -> None:
        """Una sola vez por ejecución: sfizz lee el SFZ y precarga el comienzo de cada muestra en otro hilo."""
        if self.state != LivePianoState.IDLE:
            return
        self.state = LivePianoState.LOADING
        threading.Thread(target=self._load, name="piano-en-vivo", daemon=True).start()

    def _load(self) -> None:
        began = time.perf_counter()
        resident_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        try:
            synth = self._synth_loader()
        except CodedError as error:
            self._load_failed.emit(error.info)
            return
        resident_after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        self._loaded.emit(synth, time.perf_counter() - began, (resident_after - resident_before) * 1024.0)

    def _on_loaded(self, synth, seconds: float, resident_bytes: float) -> None:
        if self.state == LivePianoState.CLOSED:
            synth.close()
            return
        self.load_seconds, self.load_resident_bytes = seconds, resident_bytes
        logger.info("Piano en vivo listo en %.1f s (memoria máxima +%.0f MB)", seconds, resident_bytes / 1e6)
        engine = LivePianoEngine(synth, self.clock)
        engine.post_events(self.events)
        engine.post_transpose(self.transpose)
        engine.post_loop(self.loop)
        engine.post_gain(self.gain)
        self.engine = engine
        self.state = LivePianoState.READY
        self.ready.emit()
        if self.is_active:
            self._open_output()

    def _on_load_failed(self, info: ErrorInfo) -> None:
        self._fail(info)

    def _fail(self, info: ErrorInfo) -> None:
        logger.error("Piano en vivo no disponible: %s", info)
        self.state = LivePianoState.FAILED
        self.error = info
        self.failed.emit(info)

    def set_events(self, events: PianoEvents | None) -> None:
        if events is self.events:
            return
        self.events = events
        if self.engine is not None:
            self.engine.post_events(events)

    def set_transpose(self, semitones: int) -> None:
        self.transpose = semitones
        if self.engine is not None:
            self.engine.post_transpose(semitones)

    def set_loop(self, loop: tuple[float, float] | None) -> None:
        self.loop = loop
        if self.engine is not None:
            self.engine.post_loop(loop)

    def set_gain(self, gain: float) -> None:
        self.gain = gain
        if self.engine is not None:
            self.engine.post_gain(gain)

    def set_active(self, is_active: bool) -> None:
        """Abre la salida de audio mientras el piano tiene que sonar y la cierra cuando no."""
        if is_active == self.is_active:
            return
        self.is_active = is_active
        if not self.is_ready():
            return
        if is_active:
            self._open_output()
        else:
            self._close_output()

    def _open_output(self) -> None:
        # Lo que quedó sonando al cerrar la salida no sigue al volver: se arranca de cero en la posición actual.
        self.engine.post_events(self.events)
        output = self._output_factory(self.engine.render, SAMPLE_RATE, BLOCK_FRAMES)
        try:
            output.start()
        except CodedError as error:
            self.is_active = False
            self._fail(error.info)
            return
        self.output = output
        logger.info("Salida del piano en vivo abierta: bloque de %d cuadros, latencia %.1f ms", BLOCK_FRAMES,
                    output.latency * 1000)

    def _close_output(self) -> None:
        output, self.output = self.output, None
        if output is not None:
            output.stop()
            logger.info("Salida del piano en vivo cerrada: %d bloques, %d vacíos de buffer", output.blocks,
                        output.underflows)

    def shutdown(self) -> None:
        self._close_output()
        if self.engine is not None:
            self.engine.synth.close()
            self.engine = None
        self.state = LivePianoState.CLOSED
