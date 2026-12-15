"""Embedded libmpv: the player options and creation, and the QRhi (OpenGL) widget where mpv draws the video with its
render API."""
from __future__ import annotations

import ctypes
import locale
import logging

import mpv
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QOpenGLContext

from zapada.app.player.pitch_speed import HIGH_QUALITY_RESAMPLER
from zapada.app.ui.gpu import QuadBatch, QuadRenderer, RhiCanvas
from zapada.audio.audio_output import is_null_output

logger = logging.getLogger(__name__)

BACK_CACHE_BYTES = "1GiB"
GL_GET_INTEGER = ctypes.CFUNCTYPE(None, ctypes.c_uint, ctypes.POINTER(ctypes.c_int))
FORWARD_CACHE_BYTES = "512MiB"


def is_headless() -> bool:
    """With the offscreen platform there is no GL context: mpv runs without video (vo=null)."""
    return QGuiApplication.platformName() in ("offscreen", "minimal")


def build_mpv_options(headless: bool) -> dict:
    """mpv options: no user config or scripts (uosc), the app draws its own controls. No sound card without a screen
    or with ZAPADA_AUDIO_DEVICE=null (the tests)."""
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
        # The high quality resampling serves the coupled mode (the speed drags the pitch).
        "audio_swresample_o": HIGH_QUALITY_RESAMPLER,
        # With the non-blocking render API, mpv must not advance frames waiting for vsync.
        "video_timing_offset": 0,
        # Without hardware decoding its OpenGL bridges are not needed; probing them when creating the render context
        # cost about 180 ms of frozen interface on open.
        "gpu_hwdec_interop": "no",
        "vo": "null" if headless else "libmpv",
    }
    if headless or is_null_output():
        options["ao"] = "null"
    return options


def raise_mpv_error(error_code: int, _function, *arguments) -> None:
    """Error check of the libmpv functions, with the same exceptions as python-mpv but without its cycle:
    `ErrorCode.raise_for_ec` keeps the exception in a local variable before raising it, and the exception, its
    traceback and that frame stay in a cycle that holds the whole calling stack (finished frames with their local
    variables, `self` included) until the collector runs. python-mpv fails that way several times when creating each
    `MPV` (its Python attributes first go through an mpv property that does not exist) and each time an unavailable
    property is read: the work view that created the player stayed alive after it was deleted."""
    if error_code < 0:
        raise mpv.ErrorCode.exception_for_ec(error_code, *arguments)


def install_cycle_free_mpv_errors() -> None:
    """Replaces python-mpv's error check with `raise_mpv_error` in the libmpv functions that use it (idempotent).
    python-mpv 1.0.8, the latest version, still has the cycle."""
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
    """The address of an OpenGL function in the current context, for mpv. It is a plain function and not a method: the
    pointer that wraps it lives in the widget, and a method would close a widget, pointer, method, widget cycle."""
    gl_context = QOpenGLContext.currentContext()
    if gl_context is None:
        return 0
    address = gl_context.getProcAddress(name)
    return int(address) if address else 0


class MpvVideoWidget(RhiCanvas):
    """Video surface: a QRhi (OpenGL) widget where mpv draws with its render API and, on top, in the same pass, the
    overlaid scenes (the keyboard over the video). It works on Wayland, X11 and Windows (WGL).

    mpv draws without blocking (block_for_target_time off): that way the interface is not tied to the video's frames
    per second and the other visualizations move at the screen rate.
    """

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
        # Narrow and without a minimum height: with the multitrack strip, a viewer and the jobs panel open, the splitter
        # gives the video what is left and the window fits a 1280 x 645 area.
        self.setMinimumSize(96, 0)
        self.setMouseTracking(True)
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(QGuiApplication.styleHints().mouseDoubleClickInterval())
        self._click_timer.timeout.connect(self.clicked)

    def displayed_video_size(self) -> tuple[int, int] | None:
        """The width and height the open video is shown at (mpv's video-params dw and dh, rotation applied), or None
        while no video is decoded."""
        params = self.player.video_params
        if not params or not params.get("dw") or not params.get("dh"):
            return None
        return int(params["dw"]), int(params["dh"])

    def is_ready_for_playback(self) -> bool:
        """mpv can only open the libmpv vo once the render context exists."""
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
            logger.error("OpenGL without glGetIntegerv: the video cannot be drawn")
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
        """mpv draws into the framebuffer of the open pass (this widget's), outside QRhi's control."""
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
        """A click pauses; it waits the double-click interval so it does not pause when going full screen."""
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
        """Frees the render context with the GL context current; it comes before terminating mpv."""
        if self._render_context is None:
            return
        rhi = self.rhi()
        if rhi is not None:
            rhi.makeThreadLocalNativeContextCurrent()
        self._render_context.update_cb = None
        self._render_context.free()
        self._render_context = None
