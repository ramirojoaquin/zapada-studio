"""Audio outputs with callback (the mixer, the live piano and voices, the tap calibration's click): sounddevice over
PortAudio (ALSA, often through PipeWire). Each opens on the driver, device and buffer chosen in Settings > Audio
(`OutputSettings`). The callback runs on PortAudio's audio thread, which is moved to real time (SCHED_FIFO) so a loaded
machine does not leave it waiting. Without Qt."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable

import numpy as np

from zapada.audio.output_devices import OutputSettings, resolve_device
from zapada.errors import CodedError
from zapada.runtime.processes import hidden_window_options

logger = logging.getLogger(__name__)

# ZAPADA_AUDIO_DEVICE chooses the output of the mixer and of the live outputs (piano, metronome, calibration): empty,
# the system's default; "null", none (the tests use it, so nothing ever sounds on the sound card); any other value,
# the name of a PortAudio device.
AUDIO_DEVICE_ENV = "ZAPADA_AUDIO_DEVICE"
NULL_AUDIO_DEVICE = "null"
# Sample rate of every live output (piano, metronome, calibration): the one the mixer and the devices run at.
SAMPLE_RATE = 48_000
CHANNELS = 2
# Real-time priority of the audio thread: below PipeWire's data thread (88), which has to run first.
REALTIME_PRIORITY = 70
CALLBACK_THREAD_WAIT_SECONDS = 1.0
NORMAL_SCHEDULING = "normal"
# Cap on continuous CPU of a real-time thread (rtkit requires it, and if the audio thread hung the kernel kills the
# audio process instead of the machine).
REALTIME_CPU_LIMIT_MICROSECONDS = 200_000


def limit_realtime_cpu(microseconds: int = REALTIME_CPU_LIMIT_MICROSECONDS) -> bool:
    """Sets the real-time continuous CPU cap (RLIMIT_RTTIME) on the audio process. It only exists on Linux: on macOS and
    Windows there is no equivalent, the process runs without that cap (the audio thread still tries to raise its
    priority in make_thread_realtime). Returns whether it applied it."""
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
        logger.warning("Could not set the real-time CPU limit: %s", error)
        return False
    return True


def make_thread_realtime(thread_id: int, priority: int = REALTIME_PRIORITY) -> str:
    """Moves the thread to SCHED_FIFO: directly if the user's RLIMIT_RTPRIO limit allows it (audio group), otherwise
    through rtkit (PipeWire's service for this, over D-Bus). Returns how it ended up; if it could not, it continues
    with normal priority and logs it."""
    if not hasattr(os, "sched_setscheduler"):
        logger.warning("No real-time priority for the audio: %s has no SCHED_FIFO", sys.platform)
        return NORMAL_SCHEDULING
    try:
        os.sched_setscheduler(thread_id, os.SCHED_FIFO, os.sched_param(priority))
        return f"SCHED_FIFO {priority}"
    except ProcessLookupError as error:
        logger.warning("No real-time priority for the audio: thread %d no longer exists (%s)", thread_id, error)
        return NORMAL_SCHEDULING
    except PermissionError as error:
        direct_error = error
    command = ["busctl", "--system", "call", "org.freedesktop.RealtimeKit1", "/org/freedesktop/RealtimeKit1",
               "org.freedesktop.RealtimeKit1", "MakeThreadRealtimeWithPID", "ttu", str(os.getpid()), str(thread_id),
               str(priority)]
    try:
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=5, **hidden_window_options())
    except FileNotFoundError:
        logger.warning("No real-time priority for the audio (%s) and no busctl to ask rtkit for it", direct_error)
        return NORMAL_SCHEDULING
    except subprocess.CalledProcessError as error:
        logger.warning("No real-time priority for the audio (%s); rtkit answered: %s", direct_error,
                       error.stderr.strip())
        return NORMAL_SCHEDULING
    except subprocess.TimeoutExpired:
        logger.warning("No real-time priority for the audio (%s); rtkit did not answer", direct_error)
        return NORMAL_SCHEDULING
    return f"SCHED_FIFO {priority} (rtkit)"


class NullStatus:
    output_underflow = False


class NullStream:
    """Output without a device: a thread calls the callback every block, at the monotonic clock's pace, and discards the
    audio. It has the same interface as sounddevice.OutputStream in what MixOutput and SoundDeviceOutput use; the
    callback gets no timing (None), so each one falls back to its own latency."""

    is_device = False

    def __init__(self, samplerate: float, channels: int, blocksize: int, callback: Callable, **_options) -> None:
        self.samplerate = samplerate
        self.channels = channels
        self.blocksize = blocksize
        self.latency = 0.0
        self._callback = callback
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="null-audio-output", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        period = self.blocksize / self.samplerate
        deadline = time.monotonic()
        buffer = np.zeros((self.blocksize, self.channels), dtype=np.float32)
        while not self._stop.is_set():
            self._callback(buffer, self.blocksize, None, NullStatus())
            deadline += period
            self._stop.wait(max(0.0, deadline - time.monotonic()))

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def close(self) -> None:
        self.stop()


def is_null_output() -> bool:
    return os.environ.get(AUDIO_DEVICE_ENV, "") == NULL_AUDIO_DEVICE


def open_output_stream(settings: OutputSettings | None = None, error_code: str = "mix-device-failed", **options):
    """The output stream of the settings (or the one ZAPADA_AUDIO_DEVICE asks for); raises CodedError with
    `error_code` if the device cannot be opened."""
    device = os.environ.get(AUDIO_DEVICE_ENV, "")
    if device == NULL_AUDIO_DEVICE:
        return NullStream(**options)
    try:
        import sounddevice
    except OSError as error:
        raise CodedError(error_code, str(error)) from error
    try:
        return sounddevice.OutputStream(device=device or resolve_device(settings or OutputSettings(), sounddevice),
                                        **options)
    except (sounddevice.PortAudioError, ValueError) as error:
        raise CodedError(error_code, str(error)) from error
    except CodedError as error:
        raise CodedError(error_code, error.info.detail) from error


def stream_latency(stream, settings: OutputSettings, sample_rate: int) -> float:
    """The output latency in seconds: the one the stream reports or, if it reports none (JACK, PulseAudio, the null
    output), the one asked for, so what is heard stays in sync with the picture."""
    reported = float(getattr(stream, "latency", 0.0) or 0.0)
    return reported if reported > 0.0 else settings.suggested_latency(sample_rate)


class SoundDeviceOutput:
    """A float32 stereo output stream on the chosen driver, device and buffer (blocks of the buffer's size, two queued).
    It counts the blocks and the buffer underflows, to measure."""

    def __init__(self, render: Callable[[np.ndarray, float], None], sample_rate: int,
                 settings: OutputSettings | None = None) -> None:
        self._render = render
        self.sample_rate = sample_rate
        self.settings = settings or OutputSettings()
        self._stream = None
        self._callback_thread_id = 0
        self._callback_started = threading.Event()
        self.blocks = 0
        self.underflows = 0
        self.latency = 0.0
        self.scheduling = NORMAL_SCHEDULING

    @property
    def block_frames(self) -> int:
        return self.settings.block_frames

    def start(self) -> None:
        """Opens and starts the stream and moves its thread to real time; raises CodedError if PortAudio cannot open
        the output. With ZAPADA_AUDIO_DEVICE=null nothing is opened: a thread renders the blocks and discards them."""
        self._forget_callback_thread()
        stream = open_output_stream(
            self.settings, "live-piano-device-failed", samplerate=self.sample_rate, channels=CHANNELS,
            blocksize=self.block_frames, dtype="float32", latency=self.settings.suggested_latency(self.sample_rate),
            callback=self._callback)
        self.latency = stream_latency(stream, self.settings, self.sample_rate)
        try:
            stream.start()
        except OSError as error:
            raise CodedError("live-piano-device-failed", str(error)) from error
        self._stream = stream
        if not getattr(stream, "is_device", True):
            return
        if self._callback_started.wait(CALLBACK_THREAD_WAIT_SECONDS):
            self.scheduling = make_thread_realtime(self._callback_thread_id)
        else:
            logger.warning("The audio callback did not start in %.0f s: it keeps the normal priority",
                           CALLBACK_THREAD_WAIT_SECONDS)

    def _forget_callback_thread(self) -> None:
        """Each new stream runs its callback on a new thread: the previous id is no longer valid."""
        self._callback_thread_id = 0
        self._callback_started.clear()

    def _callback(self, output: np.ndarray, _frames: int, timing, status) -> None:
        if not self._callback_started.is_set():
            self._callback_thread_id = threading.get_native_id()
            self._callback_started.set()
        if status.output_underflow:
            self.underflows += 1
        lead = timing.outputBufferDacTime - timing.currentTime if timing is not None else 0.0
        heard_at = time.monotonic() + (lead if 0.0 < lead < 1.0 else self.latency)
        self._render(output, heard_at)
        self.blocks += 1

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
