"""Reproductor: libmpv embebido con la API de render en un widget QRhi (OpenGL), y su controlador."""
from __future__ import annotations

import ctypes
import locale
import logging
from enum import Enum
from pathlib import Path

import mpv
from PySide6.QtCore import QCoreApplication, QObject, QT_TRANSLATE_NOOP, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QOpenGLContext

from piano_lab.app.clock import PlaybackClock
from piano_lab.app.gpu import QuadBatch, QuadRenderer, RhiCanvas
from piano_lab.app.live_piano import LivePiano
from piano_lab.live_piano import LIVE_OUTPUT_GAIN
from piano_lab.app.pitch_speed import (
    HIGH_QUALITY_RESAMPLER, STRETCH_FILTER, apply_audio_settings, coupled_speed_percent, plan_audio,
)
from piano_lab.app.practice import LoopBounds, PracticeSession, has_loop_wrapped

logger = logging.getLogger(__name__)

MIN_SPEED_PERCENT = 25
MAX_SPEED_PERCENT = 150
SPEED_STEP_PERCENT = 5
DEFAULT_SPEED_PERCENT = 100
DEFAULT_TRANSPOSE_SEMITONES = 0
DEFAULT_VOLUME_PERCENT = 100
DEFAULT_MIX_BALANCE = 0.5
MAX_TRANSPOSE_SEMITONES = 12
SILENT_SAMPLE_RATE = 8000
BACK_CACHE_BYTES = "1GiB"
GL_GET_INTEGER = ctypes.CFUNCTYPE(None, ctypes.c_uint, ctypes.POINTER(ctypes.c_int))
FORWARD_CACHE_BYTES = "512MiB"


class ListeningMode(Enum):
    ORIGINAL = "original"
    TRANSCRIPTION = "midi"
    BOTH = "both"


DEFAULT_LISTENING_MODE = ListeningMode.ORIGINAL

LISTENING_LABELS = {
    ListeningMode.ORIGINAL: QT_TRANSLATE_NOOP("Listening", "Original"),
    ListeningMode.TRANSCRIPTION: QT_TRANSLATE_NOOP("Listening", "MIDI"),
    ListeningMode.BOTH: QT_TRANSLATE_NOOP("Listening", "Both"),
}


def listening_label(mode: ListeningMode) -> str:
    return QCoreApplication.translate("Listening", LISTENING_LABELS[mode])


def is_headless() -> bool:
    """Con la plataforma offscreen no hay contexto GL: mpv corre sin video (vo=null)."""
    return QGuiApplication.platformName() in ("offscreen", "minimal")


def build_mpv_options(headless: bool) -> dict:
    """Opciones de mpv: sin config ni scripts del usuario (uosc), la app dibuja sus controles."""
    options = {
        "config": False,
        "load_scripts": False,
        "input_default_bindings": False,
        "input_vo_keyboard": False,
        "osc": False,
        "osd_level": 0,
        "ytdl": False,
        "idle": "yes",
        "keep_open": "yes",
        "pause": True,
        "hr_seek": "yes",
        "hr_seek_framedrop": False,
        "hwdec": "no",
        "audio_display": "no",
        "sid": "no",
        "cache": "yes",
        "demuxer_max_bytes": FORWARD_CACHE_BYTES,
        "demuxer_max_back_bytes": BACK_CACHE_BYTES,
        "audio_pitch_correction": True,
        # La app arranca en el modo independiente: el estiramiento Rubber Band R3 ya está en la cadena (cambiarlo
        # con la obra sonando da un chasquido; ver `apply_audio_settings`).
        "af": STRETCH_FILTER,
        # El remuestreo de alta calidad sirve al modo acoplado (la velocidad arrastra la altura).
        "audio_swresample_o": HIGH_QUALITY_RESAMPLER,
        # Con la API de render sin bloquear, mpv no debe adelantar los cuadros esperando el vsync.
        "video_timing_offset": 0,
        # Sin decodificación por hardware no hacen falta sus puentes con OpenGL; probarlos al crear el contexto
        # de render costaba unos 180 ms de interfaz congelada al abrir.
        "gpu_hwdec_interop": "no",
        "vo": "null" if headless else "libmpv",
        "log_handler": log_mpv_message,
        "loglevel": "warn",
    }
    if headless:
        options["ao"] = "null"
    return options


def create_mpv(headless: bool) -> mpv.MPV:
    """Crea el mpv de la app; libmpv exige el locale numérico C o termina el proceso."""
    locale.setlocale(locale.LC_NUMERIC, "C")
    return mpv.MPV(**build_mpv_options(headless))


def log_mpv_message(level: str, prefix: str, text: str) -> None:
    if level in ("fatal", "error"):
        logger.error("mpv %s: %s", prefix, text.strip())
    else:
        logger.warning("mpv %s: %s", prefix, text.strip())


def clamp_speed_percent(percent: int) -> int:
    return max(MIN_SPEED_PERCENT, min(MAX_SPEED_PERCENT, percent))


def mix_gains(balance: float) -> tuple[float, float]:
    """Ganancias del original y de la transcripción en "Both": balance va de 0 (solo original) a 1 (solo
    transcripción); el centro deja ambos a volumen pleno."""
    original_gain = 1.0 if balance <= 0.5 else 2.0 * (1.0 - balance)
    transcription_gain = 1.0 if balance >= 0.5 else 2.0 * balance
    return original_gain, transcription_gain


def listening_gains(mode: ListeningMode, balance: float, has_recording: bool) -> tuple[float, float]:
    """Ganancia del audio de mpv y del piano en vivo según qué se escucha. Una obra sin grabación (partitura o
    MIDI) no tiene otro sonido que sus notas: con el piano en vivo suena solo él, en cualquier modo."""
    if not has_recording or mode == ListeningMode.TRANSCRIPTION:
        return 0.0, 1.0
    if mode == ListeningMode.BOTH:
        return mix_gains(balance)
    return 1.0, 0.0


def mpv_volume(volume_percent: int, gain: float) -> float:
    """El volumen de mpv es cúbico (la amplitud es (volumen/100)^3): la ganancia se aplica con su raíz cúbica."""
    return volume_percent * gain ** (1.0 / 3.0)


def live_piano_amplitude(volume_percent: int, gain: float) -> float:
    """La misma curva cúbica que mpv, para que el control de volumen mueva igual a los dos."""
    return (volume_percent / 100.0) ** 3 * gain * LIVE_OUTPUT_GAIN


def silent_source_url(duration: float) -> str:
    """Fuente de silencio de mpv para una obra sin audio: mpv sigue llevando el reloj (velocidad, saltos, loops)."""
    return f"av://lavfi:anullsrc=r={SILENT_SAMPLE_RATE}:cl=mono:d={duration:.3f}"


def build_mix_filter(original_id: int, transcription_id: int, balance: float) -> str:
    """Filtro lavfi-complex que mezcla el audio original y la transcripción (el WAV renderizado, cuando el piano en
    vivo no está disponible)."""
    original_gain, transcription_gain = mix_gains(balance)
    return (
        f"[aid{original_id}]volume={original_gain:.3f}[original];"
        f"[aid{transcription_id}]volume={transcription_gain:.3f}[transcription];"
        "[original][transcription]amix=inputs=2:duration=longest:normalize=0[ao]"
    )


class PlayerController(QObject):
    """Envuelve una instancia de mpv: transporte, velocidad, transposición, loop A-B y práctica."""

    position_changed = Signal(float)
    pause_changed = Signal(bool)
    speed_changed = Signal(int)
    transpose_changed = Signal(int)
    coupling_changed = Signal(bool)
    duration_changed = Signal(float)
    loop_changed = Signal(object, object)
    file_loaded = Signal()
    practice_changed = Signal()
    error_occurred = Signal(str)
    listening_changed = Signal()

    _time_observed = Signal(float)
    _pause_observed = Signal(bool)
    _duration_observed = Signal(float)
    _loop_observed = Signal()
    _file_loaded_event = Signal()
    _command_failed = Signal(str, str)

    def __init__(self, player: mpv.MPV, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.player = player
        self.clock = PlaybackClock()
        self.speed_percent = DEFAULT_SPEED_PERCENT
        # La velocidad propia del usuario: vale en el modo independiente y se recupera al desacoplar.
        self.independent_speed_percent = DEFAULT_SPEED_PERCENT
        self.is_coupled = False
        self.transpose_semitones = DEFAULT_TRANSPOSE_SEMITONES
        self.loop_start: float | None = None
        self.loop_end: float | None = None
        self.practice: PracticeSession | None = None
        self.listening_mode = DEFAULT_LISTENING_MODE
        self.transcription_path: Path | None = None
        self.mix_balance = DEFAULT_MIX_BALANCE
        self.volume_percent = DEFAULT_VOLUME_PERCENT
        self.is_muted = False
        self.is_silenced = False
        self.live_piano: LivePiano | None = None
        self.has_recording = True
        self._fixed_duration: float | None = None
        self._previous_time = 0.0
        self.is_terminated = False
        self._time_observed.connect(self._on_time_observed)
        self._pause_observed.connect(self._on_pause_observed)
        self._duration_observed.connect(self._on_duration_observed)
        self._loop_observed.connect(self._on_loop_observed)
        self._file_loaded_event.connect(self.file_loaded)
        self._command_failed.connect(self._report_failure)
        player.observe_property("time-pos", self._observe_time)
        player.observe_property("pause", self._observe_pause)
        player.observe_property("duration", self._observe_duration)
        player.observe_property("ab-loop-a", self._observe_loop)
        player.observe_property("ab-loop-b", self._observe_loop)
        player.event_callback("file-loaded")(self._observe_file_loaded)

    def _observe_time(self, _name: str, value: float | None) -> None:
        if value is not None:
            self._time_observed.emit(float(value))

    def _observe_pause(self, _name: str, value: bool | None) -> None:
        if value is not None:
            self._pause_observed.emit(bool(value))

    def _observe_duration(self, _name: str, value: float | None) -> None:
        if value is not None:
            self._duration_observed.emit(float(value))

    def _observe_loop(self, _name: str, _value: float | str | None) -> None:
        self._loop_observed.emit()

    def _observe_file_loaded(self, _event: object) -> None:
        self._file_loaded_event.emit()

    def _on_time_observed(self, position: float) -> None:
        self.clock.observe(position)
        self._count_loop_repetition(position)
        self._previous_time = position
        self.position_changed.emit(position)

    def _on_pause_observed(self, is_paused: bool) -> None:
        self.clock.set_playing(not is_paused)
        self.pause_changed.emit(is_paused)

    def _on_duration_observed(self, duration: float) -> None:
        if self._fixed_duration is not None:
            return
        self.clock.duration = duration
        self.duration_changed.emit(duration)

    def _on_loop_observed(self) -> None:
        self.loop_start = self._read_loop_point("ab-loop-a")
        self.loop_end = self._read_loop_point("ab-loop-b")
        if self.practice is not None and not self.has_loop():
            self.stop_practice()
        if self.live_piano is not None:
            self.live_piano.set_loop((self.loop_start, self.loop_end) if self.has_loop() else None)
        self.loop_changed.emit(self.loop_start, self.loop_end)

    def _read_loop_point(self, name: str) -> float | None:
        try:
            value = getattr(self.player, name.replace("-", "_"))
        except (mpv.ShutdownError, SystemError):
            return None
        return float(value) if isinstance(value, (int, float)) else None

    def _run(self, description: str, action) -> None:
        """Ejecuta una orden de mpv; una falla se informa a la interfaz y queda en el log."""
        if self.is_terminated:
            return
        try:
            action()
        except (mpv.ShutdownError, SystemError, TypeError, ValueError) as error:
            self._report_failure(description, str(error))

    def _run_async(self, description: str, *command: str) -> None:
        """Orden de mpv sin esperar su respuesta: un salto mientras mpv carga o decodifica tardaba hasta 100 ms
        en volver y congelaba la interfaz. La falla llega desde el hilo de eventos de mpv por una señal."""
        def on_reply(error: Exception | None, _result: object) -> None:
            if error is not None:
                self._command_failed.emit(description, str(error))

        self._run(description, lambda: self.player.command_async(*command, callback=on_reply))

    def _report_failure(self, description: str, error: str) -> None:
        logger.error("mpv: falló %s: %s", description, error)
        message = QCoreApplication.translate("Player", "Could not {action}: {error}")
        self.error_occurred.emit(message.format(action=QCoreApplication.translate("Player", description),
                                                error=error))

    def load(self, video: Path) -> None:
        self._fixed_duration = None
        self._run(QT_TRANSLATE_NOOP("Player", "load the video"), lambda: self.player.loadfile(str(video)))

    def load_silence(self, duration: float) -> None:
        """Una obra sin audio con el piano en vivo: mpv reproduce silencio de esa duración para llevar el reloj.
        La duración que informa mpv de esa fuente es una estimación, así que vale la de la obra."""
        self._fixed_duration = duration
        self.clock.duration = duration
        self._run(QT_TRANSLATE_NOOP("Player", "load the video"),
                  lambda: self.player.loadfile(silent_source_url(duration)))
        self.duration_changed.emit(duration)

    def attach_live_piano(self, live_piano: LivePiano) -> None:
        """El piano en vivo reemplaza al WAV renderizado apenas está listo; si falla, sigue el WAV."""
        self.live_piano = live_piano
        live_piano.ready.connect(self.apply_listening_mode)
        live_piano.failed.connect(lambda _info: self.apply_listening_mode())
        live_piano.set_transpose(self.transpose_semitones)

    def is_silent_source(self) -> bool:
        return self._fixed_duration is not None

    def is_live_piano_ready(self) -> bool:
        return self.live_piano is not None and self.live_piano.is_ready()

    def has_loop(self) -> bool:
        return self.loop_start is not None and self.loop_end is not None

    def is_paused(self) -> bool:
        return not self.clock.is_playing

    def current_time(self) -> float:
        return self.clock.now()

    def toggle_pause(self) -> None:
        self._run(QT_TRANSLATE_NOOP("Player", "pause"), lambda: setattr(self.player, "pause", self.clock.is_playing))

    def pause(self) -> None:
        self._run(QT_TRANSLATE_NOOP("Player", "pause"), lambda: setattr(self.player, "pause", True))

    def resume(self) -> None:
        self._run(QT_TRANSLATE_NOOP("Player", "play"), lambda: setattr(self.player, "pause", False))

    def seek(self, seconds: float) -> None:
        """Posición absoluta y exacta (hr-seek); el reloj salta enseguida para que la interfaz no espere a mpv."""
        target = max(0.0, min(seconds, self.clock.duration or seconds))
        self.clock.jump(target)
        self._previous_time = target
        self._run_async(QT_TRANSLATE_NOOP("Player", "seek"), "seek", str(target), "absolute+exact")
        self.position_changed.emit(target)

    def seek_relative(self, delta_seconds: float) -> None:
        self.seek(self.clock.now() + delta_seconds)

    def step_frame(self, direction: int) -> None:
        command = "frame-step" if direction > 0 else "frame-back-step"
        self._run_async(QT_TRANSLATE_NOOP("Player", "step a frame"), command)

    def set_speed_percent(self, percent: int) -> None:
        """Velocidad propia (modo independiente). Acoplada, la velocidad sigue a la transposición: se recuerda el
        valor para cuando se desacople, pero no se aplica."""
        self.independent_speed_percent = clamp_speed_percent(percent)
        if self.is_coupled:
            return
        self._apply_audio()

    def change_speed(self, steps: int) -> None:
        self.set_speed_percent(self.independent_speed_percent + steps * SPEED_STEP_PERCENT)

    def set_transpose(self, semitones: int) -> None:
        self.transpose_semitones = max(-MAX_TRANSPOSE_SEMITONES, min(MAX_TRANSPOSE_SEMITONES, semitones))
        self._apply_audio()
        if self.live_piano is not None:
            self.live_piano.set_transpose(self.transpose_semitones)
        self.transpose_changed.emit(self.transpose_semitones)

    def set_coupled(self, is_coupled: bool) -> None:
        """Acopla (o desacopla) altura y tempo. El cambio no mueve la posición: solo cambian velocidad y altura."""
        if is_coupled == self.is_coupled:
            return
        if is_coupled:
            self.stop_practice()
        self.is_coupled = is_coupled
        self._apply_audio()
        self.coupling_changed.emit(is_coupled)

    def _apply_audio(self) -> None:
        """Velocidad y altura que corresponden al modo vigente, en mpv, en el reloj visual y en la interfaz."""
        settings = plan_audio(self.is_coupled, self.independent_speed_percent, self.transpose_semitones)
        self.speed_percent = (coupled_speed_percent(self.transpose_semitones) if self.is_coupled
                              else self.independent_speed_percent)
        self.clock.set_speed(settings.speed)
        self._run(QT_TRANSLATE_NOOP("Player", "change the speed"), lambda: apply_audio_settings(self.player, settings))
        self.speed_changed.emit(self.speed_percent)

    def set_loop(self, start: float | None, end: float | None) -> None:
        def apply() -> None:
            self.player.ab_loop_a = "no" if start is None else start
            self.player.ab_loop_b = "no" if end is None else end

        self._run(QT_TRANSLATE_NOOP("Player", "set the loop"), apply)

    def cycle_loop_point(self) -> None:
        """L: la primera vez marca A, la segunda marca B y la tercera borra el loop."""
        position = self.clock.now()
        if self.loop_start is None:
            self.set_loop(position, None)
        elif self.loop_end is None:
            if position <= self.loop_start:
                self.set_loop(position, self.loop_start)
            else:
                self.set_loop(self.loop_start, position)
        else:
            self.clear_loop()

    def mark_loop_start(self) -> None:
        position = self.clock.now()
        end = self.loop_end if self.loop_end is not None and self.loop_end > position else None
        self.set_loop(position, end)

    def mark_loop_end(self) -> None:
        position = self.clock.now()
        start = self.loop_start if self.loop_start is not None and self.loop_start < position else 0.0
        self.set_loop(start, position)

    def clear_loop(self) -> None:
        self.stop_practice()
        self.set_loop(None, None)

    def play_loop(self, start: float, end: float) -> None:
        self.set_loop(start, end)
        self.seek(start)
        self._run(QT_TRANSLATE_NOOP("Player", "play"), lambda: setattr(self.player, "pause", False))

    def start_practice(self, session: PracticeSession) -> bool:
        """Empieza la práctica progresiva sobre el loop actual; devuelve False si no hay loop."""
        if not self.has_loop():
            return False
        self.set_coupled(False)
        self.practice = session
        self.set_speed_percent(session.speed_percent)
        self.seek(self.loop_start)
        self._run(QT_TRANSLATE_NOOP("Player", "play"), lambda: setattr(self.player, "pause", False))
        self.practice_changed.emit()
        return True

    def stop_practice(self) -> None:
        if self.practice is not None:
            self.practice = None
            self.practice_changed.emit()

    def _count_loop_repetition(self, position: float) -> None:
        if self.practice is None or not self.has_loop() or not self.clock.is_playing:
            return
        bounds = LoopBounds(self.loop_start, self.loop_end)
        if not has_loop_wrapped(self._previous_time, position, bounds):
            return
        if self.practice.complete_repetition():
            if self.practice.is_finished:
                self.pause()
                self.practice_changed.emit()
                return
            self.set_speed_percent(self.practice.speed_percent)
        self.practice_changed.emit()

    def _audio_track_ids(self) -> tuple[int | None, int | None]:
        """Id de la pista de audio original y de la agregada (la transcripción), si existen."""
        original = transcription = None
        for track in self.player.track_list:
            if track.get("type") != "audio":
                continue
            if track.get("external"):
                transcription = track["id"]
            elif original is None:
                original = track["id"]
        return original, transcription

    def attach_transcription(self, wav: Path) -> None:
        """Agrega el WAV renderizado como pista extra (sigue velocidad, loops y seeks) y lo deja disponible."""
        def apply() -> None:
            self.player.lavfi_complex = ""
            _, previous = self._audio_track_ids()
            if previous is not None:
                self.player.command("audio-remove", str(previous))
            self.player.command("audio-add", str(wav), "select", "Transcripción")
        self._run(QT_TRANSLATE_NOOP("Player", "add the transcription"), apply)
        self.transcription_path = wav
        self.apply_listening_mode()

    def set_listening_mode(self, mode: ListeningMode) -> None:
        self.listening_mode = mode
        self.apply_listening_mode()

    def set_mix_balance(self, balance: float) -> None:
        self.mix_balance = max(0.0, min(1.0, balance))
        if self.is_live_piano_ready():
            self._apply_levels()
        elif self.listening_mode == ListeningMode.BOTH:
            self.apply_listening_mode()

    def apply_listening_mode(self) -> None:
        if self.is_live_piano_ready():
            self._apply_live_listening()
            return
        if self.live_piano is not None:
            self.live_piano.set_active(False)

        def apply() -> None:
            original, transcription = self._audio_track_ids()
            mode = self.listening_mode
            if transcription is None or original is None:
                mode = ListeningMode.ORIGINAL
            if mode == ListeningMode.BOTH:
                self.player.lavfi_complex = build_mix_filter(original, transcription, self.mix_balance)
                return
            self.player.lavfi_complex = ""
            if transcription is not None and original is not None:
                self.player.aid = transcription if mode == ListeningMode.TRANSCRIPTION else original

        self._run(QT_TRANSLATE_NOOP("Player", "change what you hear"), apply)
        self._apply_levels()
        self.listening_changed.emit()

    def _apply_live_listening(self) -> None:
        """Con el piano en vivo mpv solo da el audio original (o el silencio que lleva el reloj): el MIDI lo toca
        el piano a la velocidad elegida, sin estirar nada."""
        def apply() -> None:
            self.player.lavfi_complex = ""
            original, _ = self._audio_track_ids()
            if original is not None:
                self.player.aid = original

        self._run(QT_TRANSLATE_NOOP("Player", "change what you hear"), apply)
        self._apply_levels()
        self.listening_changed.emit()

    def listening_gains(self) -> tuple[float, float]:
        """Ganancia vigente del audio de mpv y del piano en vivo (0 si no está listo)."""
        if not self.is_live_piano_ready():
            return 1.0, 0.0
        return listening_gains(self.listening_mode, self.mix_balance, self.has_recording)

    def _apply_levels(self) -> None:
        original_gain, live_gain = self.listening_gains()
        volume = mpv_volume(self.volume_percent, original_gain)
        self._run(QT_TRANSLATE_NOOP("Player", "change the volume"), lambda: setattr(self.player, "volume", volume))
        if self.live_piano is None or not self.live_piano.is_ready():
            return
        is_mute = self.is_muted or self.is_silenced
        self.live_piano.set_gain(0.0 if is_mute else live_piano_amplitude(self.volume_percent, live_gain))
        self.live_piano.set_active(live_gain > 0.0)

    def set_volume(self, percent: int) -> None:
        self.volume_percent = max(0, min(100, int(percent)))
        self._apply_levels()

    def set_muted(self, is_muted: bool) -> None:
        self.is_muted = is_muted
        self._apply_mute()

    def set_silenced(self, is_silenced: bool) -> None:
        """El modo de espera calla la grabación sin tocar el silencio que eligió el usuario."""
        self.is_silenced = is_silenced
        self._apply_mute()

    def _apply_mute(self) -> None:
        is_mute = self.is_muted or self.is_silenced
        self._run(QT_TRANSLATE_NOOP("Player", "mute"), lambda: setattr(self.player, "mute", is_mute))
        self._apply_levels()

    def shutdown(self) -> None:
        if self.is_terminated:
            return
        self.is_terminated = True
        if self.live_piano is not None:
            self.live_piano.shutdown()
        try:
            self.player.terminate()
        except (mpv.ShutdownError, SystemError) as error:
            logger.error("mpv: falló al cerrar: %s", error)


GL_FRAMEBUFFER_BINDING = 0x8CA6


class MpvVideoWidget(RhiCanvas):
    """Superficie de video: un widget QRhi (OpenGL) donde mpv dibuja con su API de render, y encima, en la misma
    pasada, las escenas superpuestas (el teclado sobre el video). Sirve en Wayland, X11 y Windows (WGL).

    mpv dibuja sin bloquear (block_for_target_time desactivado): así la interfaz no queda atada a los cuadros por
    segundo del video y el resto de las visualizaciones se mueve a la frecuencia de la pantalla."""

    frame_requested = Signal()
    clicked = Signal()
    double_clicked = Signal()
    render_ready = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.is_headless = is_headless()
        self.player = create_mpv(self.is_headless)
        self.overlays: list = []
        self._render_context: mpv.MpvRenderContext | None = None
        self._proc_address_function = mpv.MpvGlGetProcAddressFn(self._resolve_symbol)
        self._get_integer = None
        self.frame_requested.connect(self.update)
        self.setMinimumSize(160, 90)
        self.setMouseTracking(True)
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(QGuiApplication.styleHints().mouseDoubleClickInterval())
        self._click_timer.timeout.connect(self.clicked)

    def _resolve_symbol(self, _context: object, name: bytes) -> int:
        gl_context = QOpenGLContext.currentContext()
        if gl_context is None:
            return 0
        address = gl_context.getProcAddress(name)
        return int(address) if address else 0

    def is_ready_for_playback(self) -> bool:
        """mpv solo puede abrir el vo libmpv cuando ya existe el contexto de render."""
        return self.is_headless or self._render_context is not None

    def clear_color(self) -> QColor:
        return QColor(0, 0, 0)

    def initialize(self, command_buffer) -> None:
        super().initialize(command_buffer)
        if self.is_headless or self._render_context is not None:
            return
        self._render_context = mpv.MpvRenderContext(
            self.player, "opengl", opengl_init_params={"get_proc_address": self._proc_address_function}
        )
        self._render_context.update_cb = self.frame_requested.emit
        address = self._resolve_symbol(None, b"glGetIntegerv")
        self._get_integer = GL_GET_INTEGER(address) if address else None
        if self._get_integer is None:
            logger.error("OpenGL sin glGetIntegerv: el video no se puede dibujar")
        self.render_ready.emit()

    def paint_scene(self, batch: QuadBatch, renderer: QuadRenderer) -> None:
        for overlay in self.overlays:
            if not overlay.isVisible():
                continue
            scene = QuadBatch()
            overlay.paint_scene(scene, renderer)
            place = overlay.geometry()
            scene.translate(place.x() - self.x(), place.y() - self.y())
            batch.extend(scene)

    def render(self, command_buffer) -> None:
        batch = QuadBatch()
        self.paint_scene(batch, self.renderer)
        self.render_batch(command_buffer, batch, before_draw=self._render_video)

    def _render_video(self, command_buffer) -> None:
        """mpv dibuja en el framebuffer de la pasada abierta (el de este widget), fuera del control de QRhi."""
        if self._render_context is None or self._get_integer is None:
            return
        size = self.renderTarget().pixelSize()
        command_buffer.beginExternal()
        framebuffer = ctypes.c_int(0)
        self._get_integer(GL_FRAMEBUFFER_BINDING, ctypes.byref(framebuffer))
        self._render_context.render(
            flip_y=True,
            block_for_target_time=False,
            opengl_fbo={"fbo": framebuffer.value, "w": size.width(), "h": size.height()},
        )
        command_buffer.endExternal()

    def mousePressEvent(self, event) -> None:
        """Un clic pausa; se espera el intervalo de doble clic para no pausar al pasar a pantalla completa."""
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_timer.start()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            self.double_clicked.emit()

    def releaseResources(self) -> None:
        self.release_render_context()
        super().releaseResources()

    def release_render_context(self) -> None:
        """Libera el contexto de render con el contexto GL activo; va antes de terminar mpv."""
        if self._render_context is None:
            return
        rhi = self.rhi()
        if rhi is not None:
            rhi.makeThreadLocalNativeContextCurrent()
        self._render_context.update_cb = None
        self._render_context.free()
        self._render_context = None
