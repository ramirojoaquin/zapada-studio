"""Salida de audio con callback para el piano en vivo: sounddevice sobre PortAudio (ALSA, que en esta máquina pasa por
PipeWire). El callback corre en el hilo de audio de PortAudio, que se pasa a tiempo real (SCHED_FIFO) para que la
máquina cargada no lo deje esperando. Sin Qt."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable

import numpy as np

from zapada.errors import CodedError

logger = logging.getLogger(__name__)

# Sample rate of every live output (piano, metronome, calibration): the one the mixer and the devices run at.
SAMPLE_RATE = 48_000
CHANNELS = 2
# Buffer que se pide a PortAudio ("low": unos 11 ms en PipeWire). Alcanza con el hilo de audio en tiempo real y en un
# proceso propio; la latencia se compensa con el tiempo de DAC.
OUTPUT_LATENCY = "low"
# Prioridad de tiempo real del hilo de audio: por debajo del hilo de datos de PipeWire (88), que tiene que correr antes.
REALTIME_PRIORITY = 70
CALLBACK_THREAD_WAIT_SECONDS = 1.0
NORMAL_SCHEDULING = "normal"
# Tope de CPU continua de un hilo de tiempo real (lo exige rtkit, y si el hilo de audio se colgara el kernel corta el
# proceso de audio en vez de la máquina).
REALTIME_CPU_LIMIT_MICROSECONDS = 200_000


def limit_realtime_cpu(microseconds: int = REALTIME_CPU_LIMIT_MICROSECONDS) -> bool:
    """Pone el tope de CPU continua de tiempo real (RLIMIT_RTTIME) al proceso de audio. Solo existe en Linux: en macOS
    y Windows no hay equivalente, el proceso corre sin ese tope (el hilo de audio igual intenta subir de prioridad en
    make_thread_realtime). Devuelve si lo aplicó."""
    try:
        import resource
        limit = resource.RLIMIT_RTTIME
    except (ImportError, AttributeError):
        return False
    try:
        hard_limit = resource.getrlimit(limit)[1]
        wanted = microseconds if hard_limit == resource.RLIM_INFINITY else min(microseconds, hard_limit)
        resource.setrlimit(limit, (wanted, wanted))
    except (ValueError, OSError) as error:
        logger.warning("No se pudo fijar el tope de CPU de tiempo real: %s", error)
        return False
    return True


def make_thread_realtime(thread_id: int, priority: int = REALTIME_PRIORITY) -> str:
    """Pasa el hilo a SCHED_FIFO: directo si el límite RLIMIT_RTPRIO del usuario lo permite (grupo audio), si no por
    rtkit (el servicio de PipeWire para esto, por D-Bus). Devuelve cómo quedó; si no se pudo, sigue con prioridad
    normal y lo registra."""
    if not hasattr(os, "sched_setscheduler"):
        logger.warning("Sin tiempo real para el audio: %s no ofrece SCHED_FIFO", sys.platform)
        return NORMAL_SCHEDULING
    try:
        os.sched_setscheduler(thread_id, os.SCHED_FIFO, os.sched_param(priority))
        return f"SCHED_FIFO {priority}"
    except ProcessLookupError as error:
        logger.warning("Sin tiempo real para el audio: el hilo %d ya no existe (%s)", thread_id, error)
        return NORMAL_SCHEDULING
    except PermissionError as error:
        direct_error = error
    command = ["busctl", "--system", "call", "org.freedesktop.RealtimeKit1", "/org/freedesktop/RealtimeKit1",
               "org.freedesktop.RealtimeKit1", "MakeThreadRealtimeWithPID", "ttu", str(os.getpid()), str(thread_id),
               str(priority)]
    try:
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=5)
    except FileNotFoundError:
        logger.warning("Sin tiempo real para el audio (%s) y no está busctl para pedírselo a rtkit", direct_error)
        return NORMAL_SCHEDULING
    except subprocess.CalledProcessError as error:
        logger.warning("Sin tiempo real para el audio (%s); rtkit respondió: %s", direct_error, error.stderr.strip())
        return NORMAL_SCHEDULING
    except subprocess.TimeoutExpired:
        logger.warning("Sin tiempo real para el audio (%s); rtkit no respondió", direct_error)
        return NORMAL_SCHEDULING
    return f"SCHED_FIFO {priority} (rtkit)"


class SoundDeviceOutput:
    """Un flujo de salida estéreo float32 de bloque fijo. Cuenta los bloques, los vacíos de buffer (underflows) y el
    tiempo de CPU del callback, para medir."""

    def __init__(self, render: Callable[[np.ndarray, float], None], sample_rate: int, block_frames: int,
                 latency: str | float = OUTPUT_LATENCY) -> None:
        self._render = render
        self.requested_latency = latency
        self.sample_rate = sample_rate
        self.block_frames = block_frames
        self._stream = None
        self._callback_thread_id = 0
        self._callback_started = threading.Event()
        self.blocks = 0
        self.underflows = 0
        self.busy_seconds = 0.0
        self.latency = 0.0
        self.scheduling = NORMAL_SCHEDULING

    def start(self) -> None:
        """Abre y arranca el flujo y pasa su hilo a tiempo real; lanza CodedError si PortAudio no puede abrir la
        salida."""
        try:
            import sounddevice
        except OSError as error:
            raise CodedError("live-piano-device-failed", str(error)) from error
        self._forget_callback_thread()
        try:
            self._stream = sounddevice.OutputStream(
                samplerate=self.sample_rate, blocksize=self.block_frames, channels=CHANNELS, dtype="float32",
                latency=self.requested_latency, callback=self._callback)
            self.latency = float(self._stream.latency)
            self._stream.start()
        except sounddevice.PortAudioError as error:
            self._stream = None
            raise CodedError("live-piano-device-failed", str(error)) from error
        if self._callback_started.wait(CALLBACK_THREAD_WAIT_SECONDS):
            self.scheduling = make_thread_realtime(self._callback_thread_id)
        else:
            logger.warning("El callback de audio no arrancó en %.0f s: sigue con prioridad normal",
                           CALLBACK_THREAD_WAIT_SECONDS)

    def _forget_callback_thread(self) -> None:
        """Cada flujo nuevo corre su callback en un hilo nuevo: el id del anterior ya no sirve."""
        self._callback_thread_id = 0
        self._callback_started.clear()

    def _callback(self, output: np.ndarray, _frames: int, timing, status) -> None:
        began = time.perf_counter()
        if not self._callback_started.is_set():
            self._callback_thread_id = threading.get_native_id()
            self._callback_started.set()
        if status.output_underflow:
            self.underflows += 1
        lead = timing.outputBufferDacTime - timing.currentTime
        heard_at = time.monotonic() + (lead if 0.0 < lead < 1.0 else self.latency)
        self._render(output, heard_at)
        self.blocks += 1
        self.busy_seconds += time.perf_counter() - began

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
