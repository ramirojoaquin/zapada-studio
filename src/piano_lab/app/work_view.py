"""Vista de obra: video con mpv, transporte, línea de tiempo, piano roll y paneles laterales."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl, Signal, Qt
from PySide6.QtGui import QCursor, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QMenu, QMessageBox, QPushButton,
    QSlider, QSpinBox, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from piano_lab import library
from piano_lab.app import theme
from piano_lab.app.jobs import PIPELINE_LABELS, JobQueue, JobStatus, pipeline_steps
from piano_lab.app.markers_store import MarkersDocument
from piano_lab.app.midi_render import MidiRenderer
from piano_lab.app.note_index import NoteIndex
from piano_lab.app.panels import (
    AudioPanel, LoopsPanel, MarkersPanel, PracticePanel, WorkActionsPanel, format_precise_time, make_button,
)
from piano_lab.app.piano_roll import PianoRollWidget, RollLayer
from piano_lab.app.player import (
    MAX_SPEED_PERCENT, MIN_SPEED_PERCENT, SPEED_STEP_PERCENT, ListeningMode, MpvVideoWidget, PlayerController,
)
from piano_lab.app.spectrogram import SpectrogramTiles
from piano_lab.app.timeline import TimelineWidget
from piano_lab.notes_io import read_notes_file
from piano_lab.work import WorkPaths, load_work

logger = logging.getLogger(__name__)

PREFERRED_SOURCES = ("fused", "audio", "video", "omr")
REFRESH_INTERVAL_MS = 16
POLL_INTERVAL_MS = 2000
SCORE_PATTERNS = ("*.pdf", "*.musicxml", "*.mxl")


def pick_default_source(sources: tuple[str, ...]) -> str | None:
    return next((source for source in PREFERRED_SOURCES if source in sources), None)


def source_color(name: str, is_second: bool):
    return theme.COMPARE_SECOND_COLOR if is_second else theme.SOURCE_COLORS.get(name, theme.ACCENT)


class WorkView(QWidget):
    library_requested = Signal()
    jobs_requested = Signal()
    message_posted = Signal(str)
    work_converted = Signal(object)

    def __init__(self, queue: JobQueue, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.paths: WorkPaths | None = None
        self.work_document: dict = {}
        self.is_quick = False
        self.markers: MarkersDocument | None = None
        self.available_sources: tuple[str, ...] = ()
        self._note_cache: dict[str, tuple[float, NoteIndex]] = {}
        self._signature: tuple = ()
        self._pending_mode: ListeningMode | None = None
        self._rendered_source: str | None = None
        self._pending_video: Path | None = None

        self.video = MpvVideoWidget()
        self.controller = PlayerController(self.video.player, self)
        self.renderer = MidiRenderer(self)
        self.roll = PianoRollWidget(self.controller.clock)
        self.timeline = TimelineWidget(self.controller.clock)
        self.markers_panel = MarkersPanel()
        self.loops_panel = LoopsPanel()
        self.practice_panel = PracticePanel(self.controller)
        self.audio_panel = AudioPanel()
        self.actions_panel = WorkActionsPanel()
        self._build_layout()
        self._connect_signals()

        self.frame_timer = QTimer(self)
        self.frame_timer.setInterval(REFRESH_INTERVAL_MS)
        self.frame_timer.timeout.connect(self._tick)
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(POLL_INTERVAL_MS)
        self.poll_timer.timeout.connect(self._poll_files)

    def _build_layout(self) -> None:
        self.back_button = make_button("◀ Biblioteca (Ctrl+B)")
        self.title_label = QLabel("")
        self.title_label.setObjectName("title")
        header = QHBoxLayout()
        header.addWidget(self.back_button)
        header.addWidget(self.title_label, 1)

        self.play_button = make_button("Reproducir", "Espacio")
        self.play_button.setMinimumWidth(110)
        self.back_5_button = make_button("◀ 5 s", "Flecha izquierda")
        self.forward_5_button = make_button("5 s ▶", "Flecha derecha")
        self.frame_back_button = make_button("◀ cuadro", "Coma")
        self.frame_forward_button = make_button("cuadro ▶", "Punto")
        self.time_label = QLabel("0:00.0 / 0:00.0")
        self.time_label.setMinimumWidth(130)
        transport = QHBoxLayout()
        for widget in (self.back_5_button, self.frame_back_button, self.play_button, self.frame_forward_button,
                       self.forward_5_button, self.time_label):
            transport.addWidget(widget)
        transport.addStretch(1)

        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(MIN_SPEED_PERCENT, MAX_SPEED_PERCENT)
        self.speed_slider.setSingleStep(SPEED_STEP_PERCENT)
        self.speed_slider.setPageStep(SPEED_STEP_PERCENT)
        self.speed_slider.setTickInterval(SPEED_STEP_PERCENT)
        self.speed_slider.setValue(100)
        self.speed_slider.setMinimumWidth(180)
        self.speed_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.speed_label = QLabel("Velocidad 100 %")
        self.speed_label.setMinimumWidth(110)
        self.speed_reset_button = make_button("100 %", "Barra invertida")
        self.transpose_spin = QSpinBox()
        self.transpose_spin.setRange(-12, 12)
        self.transpose_spin.setSuffix(" semitonos")
        self.transpose_spin.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.transpose_spin.setToolTip("Transponer (flechas arriba y abajo); el tempo no cambia")
        self.loop_a_button = make_button("Marcar A")
        self.loop_b_button = make_button("Marcar B")
        self.loop_clear_button = make_button("Sin loop", "Ctrl+L")
        self.loop_label = QLabel("Loop: sin definir")
        self.loop_label.setObjectName("muted")
        controls = QHBoxLayout()
        for widget in (self.speed_label, self.speed_slider, self.speed_reset_button, QLabel("Transponer"),
                       self.transpose_spin, self.loop_a_button, self.loop_b_button, self.loop_clear_button,
                       self.loop_label):
            controls.addWidget(widget)
        controls.addStretch(1)

        self.source_combo = QComboBox()
        self.source_combo.setMinimumWidth(110)
        self.compare_check = QCheckBox("Comparar con")
        self.compare_combo = QComboBox()
        self.compare_combo.setMinimumWidth(110)
        self.compare_combo.setEnabled(False)
        self.spectrogram_check = QCheckBox("Espectrograma")
        self.spectrogram_slider = QSlider(Qt.Orientation.Horizontal)
        self.spectrogram_slider.setRange(10, 100)
        self.spectrogram_slider.setValue(75)
        self.spectrogram_slider.setMaximumWidth(100)
        self.spectrogram_slider.setToolTip("Opacidad del espectrograma")
        self.roll_status_label = QLabel("")
        self.roll_status_label.setObjectName("muted")
        for widget in (self.source_combo, self.compare_check, self.compare_combo, self.spectrogram_check,
                       self.spectrogram_slider):
            widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        roll_options = QHBoxLayout()
        roll_options.addWidget(QLabel("Fuente"))
        for widget in (self.source_combo, self.compare_check, self.compare_combo, self.spectrogram_check,
                       self.spectrogram_slider, self.roll_status_label):
            roll_options.addWidget(widget)
        roll_options.addStretch(1)

        lower = QWidget()
        lower_layout = QVBoxLayout(lower)
        lower_layout.setContentsMargins(0, 0, 0, 0)
        lower_layout.addLayout(transport)
        lower_layout.addLayout(controls)
        lower_layout.addWidget(self.timeline)
        lower_layout.addLayout(roll_options)
        lower_layout.addWidget(self.roll, 1)

        vertical = QSplitter(Qt.Orientation.Vertical)
        vertical.addWidget(self.video)
        vertical.addWidget(lower)
        vertical.setStretchFactor(0, 2)
        vertical.setStretchFactor(1, 3)
        self.roll.setMinimumHeight(260)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addLayout(header)
        left_layout.addWidget(vertical, 1)

        self.tabs = QTabWidget()
        self.tabs.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tabs.addTab(self.markers_panel, "Marcadores")
        self.tabs.addTab(self.loops_panel, "Loops")
        self.tabs.addTab(self.practice_panel, "Práctica")
        self.tabs.addTab(self.audio_panel, "Audio")
        self.tabs.addTab(self.actions_panel, "Obra")
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setMinimumWidth(400)
        self.tabs.setMaximumWidth(480)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(left, 1)
        layout.addWidget(self.tabs)

    def _connect_signals(self) -> None:
        controller = self.controller
        self.back_button.clicked.connect(self.library_requested)
        self.play_button.clicked.connect(controller.toggle_pause)
        self.back_5_button.clicked.connect(lambda: controller.seek_relative(-5))
        self.forward_5_button.clicked.connect(lambda: controller.seek_relative(5))
        self.frame_back_button.clicked.connect(lambda: controller.step_frame(-1))
        self.frame_forward_button.clicked.connect(lambda: controller.step_frame(1))
        self.video.clicked.connect(controller.toggle_pause)
        self.video.render_ready.connect(self._load_pending_video)
        self.speed_slider.valueChanged.connect(controller.set_speed_percent)
        self.speed_reset_button.clicked.connect(lambda: controller.set_speed_percent(100))
        self.transpose_spin.valueChanged.connect(controller.set_transpose)
        self.loop_a_button.clicked.connect(controller.mark_loop_start)
        self.loop_b_button.clicked.connect(controller.mark_loop_end)
        self.loop_clear_button.clicked.connect(controller.clear_loop)
        controller.pause_changed.connect(self._on_pause_changed)
        controller.position_changed.connect(self._on_position_changed)
        controller.speed_changed.connect(self._on_speed_changed)
        controller.transpose_changed.connect(self._on_transpose_changed)
        controller.duration_changed.connect(lambda _duration: self.timeline.update())
        controller.loop_changed.connect(self._on_loop_changed)
        controller.error_occurred.connect(self.message_posted)
        self.roll.seek_requested.connect(controller.seek)
        self.timeline.seek_requested.connect(controller.seek)
        self.markers_panel.jump_requested.connect(controller.seek)
        self.markers_panel.add_requested.connect(self.add_marker_here)
        self.loops_panel.play_requested.connect(controller.play_loop)
        self.loops_panel.save_requested.connect(self.save_current_loop)
        self.audio_panel.listening_requested.connect(self.request_listening_mode)
        self.audio_panel.balance_changed.connect(controller.set_mix_balance)
        self.renderer.rendered.connect(self._on_rendered)
        self.renderer.failed.connect(self._on_render_failed)
        self.source_combo.activated.connect(lambda _index: self._on_source_choice_changed())
        self.compare_combo.activated.connect(lambda _index: self._on_source_choice_changed())
        self.compare_check.toggled.connect(self._on_compare_toggled)
        self.spectrogram_check.toggled.connect(self.roll.set_spectrogram_visible)
        self.spectrogram_slider.valueChanged.connect(self._on_spectrogram_opacity_changed)
        self.actions_panel.run_step_requested.connect(self.run_step)
        self.actions_panel.run_pipeline_requested.connect(self.run_pipeline)
        self.actions_panel.open_score_requested.connect(self.open_score)
        self.actions_panel.import_pdf_requested.connect(self.import_pdf)
        self.actions_panel.convert_requested.connect(self.convert_to_project)
        self.queue.job_finished.connect(self._on_job_finished)

    def callbacks(self) -> dict:
        """Acciones de la vista de obra por identificador (ver shortcuts.SHORTCUTS)."""
        controller = self.controller
        return {
            "play_pause": controller.toggle_pause,
            "seek_back_5": lambda: controller.seek_relative(-5),
            "seek_forward_5": lambda: controller.seek_relative(5),
            "seek_back_1": lambda: controller.seek_relative(-1),
            "seek_forward_1": lambda: controller.seek_relative(1),
            "seek_back_30": lambda: controller.seek_relative(-30),
            "seek_forward_30": lambda: controller.seek_relative(30),
            "frame_back": lambda: controller.step_frame(-1),
            "frame_forward": lambda: controller.step_frame(1),
            "speed_down": lambda: controller.change_speed(-1),
            "speed_up": lambda: controller.change_speed(1),
            "speed_reset": lambda: controller.set_speed_percent(100),
            "transpose_up": lambda: controller.set_transpose(controller.transpose_semitones + 1),
            "transpose_down": lambda: controller.set_transpose(controller.transpose_semitones - 1),
            "transpose_reset": lambda: controller.set_transpose(0),
            "go_start": lambda: controller.seek(0.0),
            "go_end": lambda: controller.seek(max(0.0, controller.clock.duration - 0.1)),
            "add_marker": self.add_marker_here,
            "add_marker_named": lambda: self.add_marker_here(ask_label=True),
            "add_downbeat": self.add_downbeat_here,
            "undo_downbeat": self.undo_downbeat,
            "clear_downbeats": self.markers_panel.clear_downbeats,
            "previous_marker": self.jump_previous_marker,
            "next_marker": self.jump_next_marker,
            "cycle_loop": controller.cycle_loop_point,
            "save_loop": self.save_current_loop,
            "clear_loop": controller.clear_loop,
            "toggle_practice": self.practice_panel.toggle,
            "cycle_listening": self.cycle_listening_mode,
            "cycle_source": self.cycle_source,
            "toggle_compare": self.compare_check.toggle,
            "toggle_spectrogram": self.spectrogram_check.toggle,
            "zoom_in": lambda: self.roll.zoom(1),
            "zoom_out": lambda: self.roll.zoom(-1),
            "reload_sources": lambda: self.reload_sources(force=True),
        }

    def open_work(self, root: Path) -> None:
        """Carga una obra: video (proxy), marcadores y fuentes de notas; reinicia el estado del reproductor."""
        paths, document = load_work(root)
        self.paths, self.work_document = paths, document
        self.is_quick = paths.root.parent == library.QUICK_ROOT
        self.title_label.setText(str(document.get("title") or paths.root.name))
        self.actions_panel.set_is_quick(self.is_quick)
        self.controller.stop_practice()
        self.controller.set_loop(None, None)
        self.controller.set_speed_percent(100)
        self.controller.set_transpose(0)
        self.controller.set_listening_mode(ListeningMode.ORIGINAL)
        self.audio_panel.set_mode(ListeningMode.ORIGINAL)
        self.controller.clock.duration = float(document.get("duration") or 0.0)
        self._rendered_source = None
        self._pending_mode = None
        self.speed_slider.setValue(100)
        self.transpose_spin.setValue(0)
        video = self._resolve_video(paths, document)
        self._pending_video = video
        self._load_pending_video()
        if self.markers is not None:
            self.markers.deleteLater()
        self.markers = MarkersDocument(paths.markers_file, self)
        self.markers.changed.connect(self._on_markers_changed)
        self.markers.error_occurred.connect(self.message_posted)
        self.markers_panel.set_document(self.markers)
        self.loops_panel.set_document(self.markers)
        self._note_cache.clear()
        self._signature = ()
        self.reload_sources(force=True)
        self._on_markers_changed()
        self.frame_timer.start()
        self.poll_timer.start()

    def _load_pending_video(self) -> None:
        """Carga el video apenas el widget tiene contexto de render; antes mpv no puede abrir el vo."""
        if self._pending_video is None or not self.video.is_ready_for_playback():
            return
        video, self._pending_video = self._pending_video, None
        self.controller.load(video)

    def _resolve_video(self, paths: WorkPaths, document: dict) -> Path | None:
        proxy = Path(document.get("proxy", ""))
        if proxy.is_file():
            return proxy
        original = paths.root / document.get("original", "Video/original.mkv")
        if original.is_file():
            self.message_posted.emit("Falta el proxy de edición: se usa el original (los cuadros no serán instantáneos).")
            logger.warning("Sin proxy %s, se reproduce el original %s", proxy, original)
            return original
        self.message_posted.emit(f"No se encontró el video de la obra (proxy {proxy}). Corré ./run.sh fetch otra vez.")
        logger.error("No hay proxy ni original para %s", paths.root)
        return None

    def close_work(self) -> None:
        self.frame_timer.stop()
        self.poll_timer.stop()
        self.controller.pause()

    def shutdown(self) -> None:
        """Idempotente: closeEvent puede llegar más de una vez y mpv ya no responde tras terminarlo."""
        if self.controller.is_terminated:
            return
        self.close_work()
        self.video.release_render_context()
        self.controller.shutdown()

    def _tick(self) -> None:
        if self.controller.clock.is_playing:
            self.roll.update()
            self.timeline.update()
            self._update_time_label()

    def _update_time_label(self) -> None:
        clock = self.controller.clock
        self.time_label.setText(f"{format_precise_time(clock.now())} / {format_precise_time(clock.duration)}")

    def _on_position_changed(self, _position: float) -> None:
        self._update_time_label()
        if not self.controller.clock.is_playing:
            self.roll.update()
            self.timeline.update()

    def _on_pause_changed(self, is_paused: bool) -> None:
        self.play_button.setText("Reproducir" if is_paused else "Pausar")
        self.roll.update()

    def _on_speed_changed(self, percent: int) -> None:
        self.speed_label.setText(f"Velocidad {percent} %")
        self.speed_slider.blockSignals(True)
        self.speed_slider.setValue(percent)
        self.speed_slider.blockSignals(False)

    def _on_transpose_changed(self, semitones: int) -> None:
        self.transpose_spin.blockSignals(True)
        self.transpose_spin.setValue(semitones)
        self.transpose_spin.blockSignals(False)

    def _on_loop_changed(self, start: float | None, end: float | None) -> None:
        loop_range = (start, end) if start is not None and end is not None else None
        self.roll.set_loop_range(loop_range)
        self.timeline.set_loop_range(loop_range)
        if start is None:
            self.loop_label.setText("Loop: sin definir")
        elif end is None:
            self.loop_label.setText(f"Loop: A {format_precise_time(start)}, falta B")
        else:
            self.loop_label.setText(f"Loop: {format_precise_time(start)} a {format_precise_time(end)}")

    def _on_markers_changed(self) -> None:
        if self.markers is None:
            return
        self.timeline.set_markers(self.markers.data)
        self.roll.set_markers([marker.time for marker in self.markers.data.markers])

    def add_marker_here(self, ask_label: bool = False) -> None:
        if self.markers is None:
            return
        label = ""
        position = self.controller.current_time()
        if ask_label:
            label, accepted = QInputDialog.getText(self, "Nuevo marcador", "Nombre del marcador:")
            if not accepted:
                return
        marker = self.markers.add_marker(position, label.strip())
        self.markers_panel.select_marker(marker.id)
        self.message_posted.emit(f"Marcador agregado en {format_precise_time(position)}")

    def add_downbeat_here(self) -> None:
        if self.markers is None:
            return
        self.markers.add_downbeat(self.controller.current_time())

    def undo_downbeat(self) -> None:
        if self.markers is None:
            return
        if self.markers.undo_downbeat() is None:
            self.message_posted.emit("No hay compases marcados para deshacer.")

    def jump_previous_marker(self) -> None:
        target = None if self.markers is None else self.markers.previous_marker_time(self.controller.current_time())
        self.controller.seek(0.0 if target is None else target)

    def jump_next_marker(self) -> None:
        target = None if self.markers is None else self.markers.next_marker_time(self.controller.current_time())
        if target is not None:
            self.controller.seek(target)

    def save_current_loop(self) -> None:
        if self.markers is None:
            return
        if not self.controller.has_loop():
            self.message_posted.emit("No hay un loop A-B para guardar: marcá A y B con la tecla L.")
            return
        label, accepted = QInputDialog.getText(self, "Guardar loop", "Nombre del loop:")
        if accepted:
            self.markers.add_loop(self.controller.loop_start, self.controller.loop_end, label.strip())
            self.tabs.setCurrentWidget(self.loops_panel)

    def _source_path_state(self) -> tuple:
        if self.paths is None:
            return ()
        files = [self.paths.analysis_dir / "cqt.json"] + [self.paths.notes_file(name) for name in library.NOTE_SOURCES]
        state = []
        for path in files:
            try:
                state.append((path.name, path.stat().st_mtime_ns))
            except FileNotFoundError:
                continue
        return tuple(state)

    def _poll_files(self) -> None:
        if self._source_path_state() != self._signature:
            self.reload_sources()

    def reload_sources(self, force: bool = False) -> None:
        """Relee las fuentes de notas y el espectrograma si cambiaron en disco."""
        if self.paths is None:
            return
        state = self._source_path_state()
        if state == self._signature and not force:
            return
        self._signature = state
        self.available_sources = library.list_available_sources(self.paths)
        current = self.source_combo.currentText() or pick_default_source(self.available_sources)
        compare = self.compare_combo.currentText()
        for combo in (self.source_combo, self.compare_combo):
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(list(self.available_sources))
            combo.blockSignals(False)
        if current in self.available_sources:
            self.source_combo.setCurrentText(current)
        elif self.available_sources:
            self.source_combo.setCurrentText(pick_default_source(self.available_sources))
        others = [name for name in self.available_sources if name != self.source_combo.currentText()]
        if compare in self.available_sources and compare != self.source_combo.currentText():
            self.compare_combo.setCurrentText(compare)
        elif others:
            self.compare_combo.setCurrentText(others[0])
        self.compare_check.setEnabled(len(self.available_sources) > 1)
        if len(self.available_sources) < 2:
            self.compare_check.setChecked(False)
        self.roll.set_spectrogram(SpectrogramTiles.load(self.paths.analysis_dir))
        self.spectrogram_check.setEnabled(self.roll.spectrogram is not None)
        self._rebuild_layers()

    def _load_note_index(self, source: str) -> NoteIndex | None:
        if self.paths is None:
            return None
        path = self.paths.notes_file(source)
        try:
            modified = path.stat().st_mtime
            cached = self._note_cache.get(source)
            if cached is not None and cached[0] == modified:
                return cached[1]
            notes, _pedal = read_notes_file(path)
            index = NoteIndex(notes)
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
            logger.error("No se pudieron leer las notas de %s: %s", path, error)
            self.message_posted.emit(f"No se pudieron leer las notas de {source}: {error}")
            return None
        self._note_cache[source] = (modified, index)
        return index

    def _rebuild_layers(self) -> None:
        layers: list[RollLayer] = []
        names = [self.source_combo.currentText()]
        if self.compare_check.isChecked():
            names.append(self.compare_combo.currentText())
        for position, name in enumerate(names):
            if not name:
                continue
            index = self._load_note_index(name)
            if index is not None:
                layers.append(RollLayer(name, index, source_color(name, is_second=position == 1)))
        self.roll.set_layers(layers)
        if layers:
            counts = "  ".join(f"{layer.name}: {len(layer.index)} notas" for layer in layers)
            self.roll_status_label.setText(counts)
        else:
            self.roll_status_label.setText("Sin notas todavía: corré el pipeline en la pestaña Obra.")

    def _on_source_choice_changed(self) -> None:
        self._rebuild_layers()
        if self._pending_mode is None and self.controller.listening_mode != ListeningMode.ORIGINAL:
            self._pending_mode = self.controller.listening_mode
        if self._pending_mode is not None:
            self._start_render()

    def _on_compare_toggled(self, is_checked: bool) -> None:
        self.compare_combo.setEnabled(is_checked)
        self._rebuild_layers()

    def _on_spectrogram_opacity_changed(self, value: int) -> None:
        self.roll.spectrogram_opacity = value / 100
        self.roll.update()

    def cycle_source(self) -> None:
        sources = list(self.available_sources)
        if len(sources) < 2:
            return
        position = sources.index(self.source_combo.currentText()) if self.source_combo.currentText() in sources else -1
        self.source_combo.setCurrentText(sources[(position + 1) % len(sources)])
        self._on_source_choice_changed()

    def request_listening_mode(self, mode: ListeningMode) -> None:
        if mode == ListeningMode.ORIGINAL:
            self._pending_mode = None
            self.controller.set_listening_mode(mode)
            self.audio_panel.set_status("Se oye el audio original.")
            return
        self._pending_mode = mode
        self._start_render()

    def cycle_listening_mode(self) -> None:
        modes = list(ListeningMode)
        following = modes[(modes.index(self.controller.listening_mode) + 1) % len(modes)]
        self.audio_panel.set_mode(following)
        self.request_listening_mode(following)

    def _start_render(self) -> None:
        source = self.source_combo.currentText()
        if self.paths is None or not source:
            self.audio_panel.set_status("No hay fuente de notas para escuchar: corré primero una transcripción.")
            self._pending_mode = None
            self.audio_panel.set_mode(ListeningMode.ORIGINAL)
            return
        if self._rendered_source == source and self.controller.transcription_path is not None:
            self._apply_pending_mode()
            return
        if self.renderer.is_busy():
            return
        self.audio_panel.set_status(f"Renderizando el MIDI de \"{source}\" con FluidSynth...")
        self.renderer.render(self.paths, source)

    def _on_rendered(self, source: str, wav: str) -> None:
        self.controller.attach_transcription(Path(wav))
        self._rendered_source = source
        self.audio_panel.set_status(f"Transcripción \"{source}\" lista ({Path(wav).name}, en la caché de la obra).")
        if self.source_combo.currentText() != source:
            self._start_render()
            return
        self._apply_pending_mode()

    def _apply_pending_mode(self) -> None:
        if self._pending_mode is not None:
            self.controller.set_listening_mode(self._pending_mode)
            self.audio_panel.set_mode(self._pending_mode)
            self._pending_mode = None

    def _on_render_failed(self, message: str) -> None:
        self._pending_mode = None
        self.audio_panel.set_mode(ListeningMode.ORIGINAL)
        self.audio_panel.set_status(message)
        self.message_posted.emit(message)

    def run_step(self, step: str) -> None:
        if self.paths is None:
            return
        arguments = [step, str(self.paths.root)]
        if step == "score":
            source = self.source_combo.currentText()
            if not source:
                self.message_posted.emit("No hay fuente de notas para generar la partitura.")
                return
            arguments.append(source)
        self.queue.enqueue(PIPELINE_LABELS[step], arguments, self.paths.root)
        self.message_posted.emit(f"En cola: {PIPELINE_LABELS[step]}")
        self.jobs_requested.emit()

    def run_pipeline(self, include_video: bool) -> None:
        for step in pipeline_steps(include_video):
            self.run_step(step)

    def _on_job_finished(self, job) -> None:
        if self.paths is not None and job.work_root == self.paths.root and job.status == JobStatus.DONE:
            self.reload_sources(force=True)

    def score_files(self) -> list[Path]:
        if self.paths is None:
            return []
        folders = [self.paths.score_dir, self.paths.root / "Partitura"]
        found = [path for folder in folders if folder.is_dir() for pattern in SCORE_PATTERNS
                 for path in sorted(folder.glob(pattern))]
        return found

    def open_score(self) -> None:
        files = self.score_files()
        if not files:
            self.message_posted.emit("Todavía no hay partitura: generá un borrador o importá un PDF.")
            return
        if len(files) == 1:
            self._open_with_system(files[0])
            return
        menu = QMenu(self)
        for path in files:
            menu.addAction(f"{path.parent.name}/{path.name}", lambda target=path: self._open_with_system(target))
        menu.exec(QCursor.pos())

    def _open_with_system(self, path: Path) -> None:
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            logger.error("El sistema no pudo abrir %s", path)
            self.message_posted.emit(f"El sistema no pudo abrir {path}")

    def import_pdf(self) -> None:
        if self.paths is None:
            return
        pdf, _filter = QFileDialog.getOpenFileName(self, "Importar partitura PDF", str(Path.home()), "PDF (*.pdf)")
        if pdf:
            self.queue.enqueue("Importar partitura PDF (OMR)", ["pdf2midi", pdf, str(self.paths.transcription_dir)],
                               self.paths.root)
            self.message_posted.emit("En cola: importar partitura PDF")
            self.jobs_requested.emit()

    def convert_to_project(self) -> None:
        if self.paths is None or not self.is_quick:
            return
        if any(job.work_root == self.paths.root and job.status in (JobStatus.QUEUED, JobStatus.RUNNING)
               for job in self.queue.jobs):
            QMessageBox.warning(self, "Convertir en proyecto", "Hay trabajos en curso en esta obra: esperá a que terminen.")
            return
        suggestion = str(self.work_document.get("title") or self.paths.root.name)
        name, accepted = QInputDialog.getText(self, "Convertir en proyecto", "Nombre del proyecto:", text=suggestion)
        if not accepted:
            return
        try:
            target = library.convert_quick_to_project(self.paths.root, name)
        except (library.LibraryError, OSError) as error:
            logger.error("No se pudo convertir en proyecto: %s", error)
            QMessageBox.warning(self, "Convertir en proyecto", str(error))
            return
        self.message_posted.emit(f"Obra convertida en proyecto: {target}")
        self.work_converted.emit(target)
