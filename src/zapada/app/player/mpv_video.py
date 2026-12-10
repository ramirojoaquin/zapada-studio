"""libmpv embebido: las opciones y la creación del reproductor y el widget QRhi (OpenGL) donde mpv dibuja el video con
su API de render."""
from __future__ import annotations

import ctypes
import locale
import logging

import mpv
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QOpenGLContext

from zapada.app.player.pitch_speed import HIGH_QUALITY_RESAMPLER, STRETCH_FILTER
from zapada.app.ui.gpu import QuadBatch, QuadRenderer, RhiCanvas

logger = logging.getLogger(__name__)

BACK_CACHE_BYTES = "1GiB"
GL_GET_INTEGER = ctypes.CFUNCTYPE(None, ctypes.c_uint, ctypes.POINTER(ctypes.c_int))
FORWARD_CACHE_BYTES = "512MiB"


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
    }
    if headless:
        options["ao"] = "null"
    return options


def raise_mpv_error(error_code: int, _function, *arguments) -> None:
    """Chequeo de errores de las funciones de libmpv, con las mismas excepciones que python-mpv pero sin su ciclo:
    `ErrorCode.raise_for_ec` guarda la excepción en una variable local antes de lanzarla, y la excepción, su
    traceback y ese cuadro quedan en un ciclo que retiene a toda la pila que llamó (cuadros terminados con sus
    variables locales, `self` incluido) hasta que pase el recolector. python-mpv falla así varias veces al crear
    cada `MPV` (sus atributos de Python pasan primero por una propiedad de mpv que no existe) y cada vez que se lee
    una propiedad no disponible: la vista de obra que creó el reproductor quedaba viva después de borrarla."""
    if error_code < 0:
        raise mpv.ErrorCode.exception_for_ec(error_code, *arguments)


def install_cycle_free_mpv_errors() -> None:
    """Reemplaza el chequeo de errores de python-mpv por `raise_mpv_error` en las funciones de libmpv que lo usan
    (idempotente). python-mpv 1.0.8, la última versión, sigue con el ciclo."""
    for function in vars(mpv.backend).values():
        if getattr(function, "errcheck", None) is mpv.ec_errcheck:
            function.errcheck = raise_mpv_error


def create_mpv_with(options: dict) -> mpv.MPV:
    """An mpv with `options`, its warnings in the app log and the conditions libmpv needs: the C numeric locale (or
    it ends the process) and python-mpv's error check without its reference cycle."""
    locale.setlocale(locale.LC_NUMERIC, "C")
    install_cycle_free_mpv_errors()
    return mpv.MPV(**options, log_handler=log_mpv_message, loglevel="warn")


def create_mpv(headless: bool) -> mpv.MPV:
    """The player of the app."""
    return create_mpv_with(build_mpv_options(headless))


def log_mpv_message(level: str, prefix: str, text: str) -> None:
    if level in ("fatal", "error"):
        logger.error("mpv %s: %s", prefix, text.strip())
    else:
        logger.warning("mpv %s: %s", prefix, text.strip())

GL_FRAMEBUFFER_BINDING = 0x8CA6


def resolve_gl_symbol(_context: object, name: bytes) -> int:
    """La dirección de una función de OpenGL en el contexto actual, para mpv. Es una función suelta y no un método:
    el puntero que la envuelve vive en el widget, y un método cerraría un ciclo widget, puntero, método, widget."""
    gl_context = QOpenGLContext.currentContext()
    if gl_context is None:
        return 0
    address = gl_context.getProcAddress(name)
    return int(address) if address else 0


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
        self._proc_address_function = mpv.MpvGlGetProcAddressFn(resolve_gl_symbol)
        self._get_integer = None
        self.frame_requested.connect(self.update)
        # 16:9 chico: con la franja de la multipista, el visor dividido y el panel de trabajos la ventana no crece.
        self.setMinimumSize(96, 54)
        self.setMouseTracking(True)
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(QGuiApplication.styleHints().mouseDoubleClickInterval())
        self._click_timer.timeout.connect(self.clicked)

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
        address = resolve_gl_symbol(None, b"glGetIntegerv")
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
