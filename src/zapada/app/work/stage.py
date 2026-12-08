"""Centro de la vista de obra: el escenario. Arriba el video; debajo hasta 2 visores (piano, pentagrama, rollo o
tablatura), cada uno con su barra (VIS-03). El visor de piano tiene el teclado y las notas, que se reordenan según la
vista de notas (scroll: teclado y notas; falling: notas que caen y teclado) y se muestran u ocultan por separado. En
pantalla completa el transporte y, según lo elegido, un teclado sobre las teclas del video o un teclado flotante
aparte van encima del video. Con el mouse sobre el video aparece un botón de pantalla completa en la esquina."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QSplitter, QStackedWidget, QVBoxLayout, QWidget

from zapada.app.player.clock import PlaybackClock
from zapada.app.player.mpv_video import MpvVideoWidget
from zapada.app.ui.controls import RestorePartButton
from zapada.app.viewers.drums.drum_viewer import DrumWidget
from zapada.app.viewers.note_choice_options import NoteChoiceOptions
from zapada.app.viewers.notes_modes import NotesModeOptions, NotesModes
from zapada.app.viewers.piano.falling_roll import FallingRollWidget
from zapada.app.viewers.piano.floating_keyboard import FloatingKeyboard
from zapada.app.viewers.piano.key_geometry import VideoRect, fit_video_rect
from zapada.app.viewers.piano.keyboard import KeyboardWidget, OverlayKeyboard
from zapada.app.viewers.piano.piano_roll import PianoRollWidget
from zapada.app.viewers.score.score_view import ScoreView
from zapada.app.viewers.song_viewer_options import (
    DrumOptions,
    KaraokeOptions,
    StaffPitchOptions,
    VoiceOptions,
    ZoomOptions,
)
from zapada.app.viewers.strings.string_viewer_controls import StringViewers
from zapada.app.viewers.strings.tablature import TablatureWidget
from zapada.app.viewers.viewer_catalog import (
    DRUM_VIEWER,
    KARAOKE_VIEWER,
    PIANO_VIEWER,
    ROLL_VIEWER,
    STAFF_VIEWER,
    TABLATURE_VIEWER,
    VOICE_VIEWER,
)
from zapada.app.viewers.voice.karaoke import KaraokeWidget
from zapada.app.viewers.voice.voice_panel import VoicePanel
from zapada.app.viewers.winds.fingering_viewers import FingeringViewers
from zapada.app.work.notes_statistics import NotesStatisticsBar
from zapada.app.work.stage_bars import RollToolbar, SelectionBar, TablatureOptions, ViewerBar
from zapada.app.work.video_frame import KeyboardStrip, VideoFrame, overlay_keyboard_band, visual_palette
from zapada.app.work.view_state import (
    DEFAULT_PARTS_VISIBLE,
    DEFAULT_ROLL_MODE,
    DEFAULT_STAGE_SLOTS,
    NOTES_VIEWERS,
    STAGE_SIZE_COUNT,
    VIEWERS,
    StageSlot,
)

# Partes del escenario que se muestran u ocultan: el video y, dentro del visor de piano, el teclado y las notas.
STAGE_PARTS = ("video", "keyboard", "roll")
# Las partes del visor de piano, que se muestran u ocultan por separado.
PIANO_PARTS = ("keyboard", "roll")
PIANO_PART_ORDER = {"scroll": ("keyboard", "roll"), "falling": ("roll", "keyboard")}
# Alturas relativas [video, visores, primera y segunda parte del piano]: las mismas proporciones de antes de los
# visores (video arriba; teclado de 104 y notas de 300 debajo).
DEFAULT_SIZES = {"scroll": [270, 404, 104, 300], "falling": [260, 404, 300, 104]}
SPLIT_REFERENCE_HEIGHT = 1000
DEFAULT_FRAME_SIZE = (1920, 1080)


class ViewerPane(QFrame):
    """Un visor del escenario: su barra arriba y su cuerpo (el widget del visor) debajo."""

    def __init__(self, viewer: str, body: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.viewer = viewer
        self.bar = ViewerBar()
        self.body = body
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.bar)
        layout.addWidget(body, 1)


class Stage(QWidget):
    """El escenario (VIS-03, VIS-07): el video arriba y debajo hasta 2 visores, cada uno con su barra. Los visores
    son piano (teclado con el rollo o la cascada, VIS-09), pentagrama (VIS-18), rollo, tablatura (VIS-25), los de
    cuerdas y de digitación, batería (VIS-16), voz (VIS-17) y karaoke (LYR-06); cada uno tiene un solo panel, que
    se ordena y se muestra según los lugares (`slots`). Dentro del piano, el teclado y las
    notas se siguen mostrando u ocultando por separado (`visible_parts`). La lógica de qué parte ve cada lugar es de
    la vista de obra; el escenario solo la muestra y avisa lo que pide la persona."""

    parts_changed = Signal()
    floating_geometry_changed = Signal(object)
    close_requested = Signal(str)
    viewer_close_requested = Signal(str)
    part_menu_requested = Signal(str)
    viewer_menu_requested = Signal(str)
    back_to_my_part_requested = Signal(str)
    split_requested = Signal()
    split_moved = Signal()
    all_parts_requested = Signal()
    restore_requested = Signal(str)
    viewer_restore_requested = Signal()

    def __init__(self, video: MpvVideoWidget, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.clock = clock
        self.video = video
        self.video_frame = VideoFrame(self.video)
        self.keyboard_strip = KeyboardStrip(clock)
        self.keyboard = self.keyboard_strip.keyboard
        self.roll_toolbar = RollToolbar()
        self.roll = PianoRollWidget(clock)
        self.falling = FallingRollWidget(clock)
        self.falling.set_palette(visual_palette())
        self.score_view = ScoreView(clock)
        self.generic_roll = PianoRollWidget(clock)
        self.tablature = TablatureWidget(clock)
        self.drums = DrumWidget(clock)
        self.voice_panel = VoicePanel(clock)
        self.voice = self.voice_panel.voice
        self.voice_karaoke = self.voice_panel.karaoke
        self.karaoke = KaraokeWidget(clock)
        self.roll_widgets = {"scroll": self.roll, "falling": self.falling}
        self.statistics_bar = NotesStatisticsBar()
        self.roll_stack = QStackedWidget()
        self.roll_stack.addWidget(self.roll)
        self.roll_stack.addWidget(self.falling)
        self.selection_bar = SelectionBar(self.roll_stack)
        self.roll_stack.currentChanged.connect(lambda _index: self.selection_bar.raise_())
        self.roll_part = QWidget()
        roll_layout = QVBoxLayout(self.roll_part)
        roll_layout.setContentsMargins(0, 0, 0, 0)
        roll_layout.setSpacing(0)
        roll_layout.addWidget(self.roll_toolbar)
        roll_layout.addWidget(self.roll_stack, 1)
        roll_layout.addWidget(self.statistics_bar)
        # Lo dibuja el propio video en su pasada; coordenadas de video_frame, donde el video ocupa todo.
        self.overlay_keyboard = OverlayKeyboard(clock, self.video)
        self.overlay_keyboard.set_palette(visual_palette())
        self.video.overlays.append(self.overlay_keyboard)
        self.floating_keyboard = FloatingKeyboard(clock, visual_palette(), self.video_frame)
        self.floating_keyboard.hide()
        self.floating_keyboard.reset_requested.connect(self.reset_floating_geometry)
        self.floating_keyboard.geometry_committed.connect(self._on_floating_committed)
        self.video_frame.close_requested.connect(lambda: self.close_requested.emit("video"))
        self.keyboard_strip.close_requested.connect(lambda: self.close_requested.emit("keyboard"))
        self.roll_toolbar.close_requested.connect(lambda: self.close_requested.emit("roll"))
        self.score_view.close_requested.connect(lambda: self.viewer_close_requested.emit(STAFF_VIEWER))
        self.piano_splitter = QSplitter(Qt.Orientation.Vertical)
        self.piano_splitter.setChildrenCollapsible(False)
        self.piano_splitter.setHandleWidth(6)
        self._piano_widgets = {"keyboard": self.keyboard_strip, "roll": self.roll_part}
        for name in PIANO_PART_ORDER["scroll"]:
            self.piano_splitter.addWidget(self._piano_widgets[name])
        # Las franjas para volver a mostrar el teclado o las notas van fuera del divisor (sus alturas guardadas no
        # cambian), en el borde donde estaba cada parte.
        self.restore_buttons = {
            "video": RestorePartButton(lambda: self.tr("Show the video"), "toggle_video"),
            "keyboard": RestorePartButton(lambda: self.tr("Show the keyboard"), "toggle_keyboard"),
            "roll": RestorePartButton(lambda: self.tr("Show the notes"), "toggle_roll"),
        }
        self.viewer_restore_button = RestorePartButton(lambda: self.tr("Show a viewer"), "choose_viewer")
        for part, button in self.restore_buttons.items():
            button.clicked.connect(lambda _checked=False, name=part: self.restore_requested.emit(name))
        self.viewer_restore_button.clicked.connect(self.viewer_restore_requested)
        self.piano_body = QWidget()
        self.piano_body_layout = QVBoxLayout(self.piano_body)
        self.piano_body_layout.setContentsMargins(0, 0, 0, 0)
        self.piano_body_layout.setSpacing(0)
        self.piano_body_layout.addWidget(self.piano_splitter, 1)
        self._place_piano_restore_buttons("scroll")
        self.roll_options = ZoomOptions()
        self.tablature_options = TablatureOptions()
        self.drum_options = DrumOptions()
        self.voice_options = VoiceOptions()
        self.karaoke_options = KaraokeOptions()
        self.staff_pitch_options = StaffPitchOptions()
        # Visores de familia, cada uno con sus opciones en la barra: los de cuerdas (F9a: guitarra, bajo, ukelele y
        # frotadas), los de digitación (F9b: llaves, pistones, vara, armónica y bandoneón) y los de F9c (batería, voz y
        # karaoke, y Escrita o Altura real en el pentagrama).
        self.strings = StringViewers(clock, self)
        self.fingering = FingeringViewers(clock, self)
        self.song_canvases = {DRUM_VIEWER: self.drums, VOICE_VIEWER: self.voice, KARAOKE_VIEWER: self.karaoke}
        song_option_widgets = {DRUM_VIEWER: self.drum_options, VOICE_VIEWER: self.voice_options,
                               KARAOKE_VIEWER: self.karaoke_options, STAFF_VIEWER: self.staff_pitch_options}
        bodies = {PIANO_VIEWER: self.piano_body, STAFF_VIEWER: self.score_view, ROLL_VIEWER: self.generic_roll,
                  TABLATURE_VIEWER: self.tablature, **self.strings.canvases, **self.fingering.canvases,
                  **self.song_canvases, VOICE_VIEWER: self.voice_panel}
        self.panes = {viewer: ViewerPane(viewer, bodies[viewer]) for viewer in VIEWERS}
        self.panes[ROLL_VIEWER].bar.add_options(self.roll_options)
        self.panes[TABLATURE_VIEWER].bar.add_options(self.tablature_options)
        for viewer, options in {**self.strings.option_widgets, **self.fingering.option_widgets,
                                **song_option_widgets}.items():
            self.panes[viewer].bar.add_options(options)
        # Notas: la representación propia o el pianoroll en Scroll o Falling, en los visores con alturas (VIS-28).
        notes_canvases = {viewer: bodies[viewer] for viewer in NOTES_VIEWERS}
        notes_canvases[VOICE_VIEWER] = self.voice
        self.notes_options = {viewer: NotesModeOptions(viewer) for viewer in NOTES_VIEWERS}
        for viewer, options in self.notes_options.items():
            self.panes[viewer].bar.add_options(options)
        self.notes_modes = NotesModes(self.notes_options, notes_canvases, self)
        # Sensibilidad y Motor de la parte (ronda 6), después de las opciones propias de cada visor; el karaoke no
        # muestra notas.
        self.note_choice_options = {viewer: NoteChoiceOptions() for viewer in VIEWERS if viewer != KARAOKE_VIEWER}
        for viewer, options in self.note_choice_options.items():
            self.panes[viewer].bar.add_options(options)
        for viewer, pane in self.panes.items():
            pane.bar.part_requested.connect(lambda name=viewer: self.part_menu_requested.emit(name))
            pane.bar.viewer_requested.connect(lambda name=viewer: self.viewer_menu_requested.emit(name))
            pane.bar.back_requested.connect(lambda name=viewer: self.back_to_my_part_requested.emit(name))
            pane.bar.split_requested.connect(self.split_requested)
            pane.bar.close_requested.connect(lambda name=viewer: self.viewer_close_requested.emit(name))
            pane.bar.all_parts_requested.connect(self.all_parts_requested)
        self.viewer_splitter = QSplitter(Qt.Orientation.Vertical)
        self.viewer_splitter.setChildrenCollapsible(False)
        self.viewer_splitter.setHandleWidth(6)
        for viewer in VIEWERS:
            self.viewer_splitter.addWidget(self.panes[viewer])
        self.viewer_splitter.splitterMoved.connect(lambda _position, _index: self.split_moved.emit())
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(6)
        self.splitter.addWidget(self.video_frame)
        self.splitter.addWidget(self.viewer_splitter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.restore_buttons["video"])
        layout.addWidget(self.splitter, 1)
        layout.addWidget(self.viewer_restore_button)
        self.is_video_collapsed = False
        self.is_awaiting_render_context = False
        self.roll_mode = DEFAULT_ROLL_MODE
        self.visible_parts = {part: DEFAULT_PARTS_VISIBLE[part] for part in STAGE_PARTS}
        self.slots: tuple[StageSlot, ...] = DEFAULT_STAGE_SLOTS
        self.is_fullscreen = False
        self.fullscreen_keyboard = "overlay"
        self.frame_size = DEFAULT_FRAME_SIZE
        self.video_frame.resized.connect(self.update_video_rect)
        self.splitter.splitterMoved.connect(lambda _position, _index: self.update_video_rect())
        self.piano_splitter.splitterMoved.connect(lambda _position, _index: self.update_video_rect())
        self.apply_sizes(DEFAULT_SIZES["scroll"])
        self._apply_visibility()

    def sizeHint(self) -> QSize:
        """El escenario pide solo su mínimo de alto: el resto lo toma por stretch, así la franja de la multipista
        (que pide el alto de todos sus carriles) no se achica cuando hay lugar."""
        hint = super().sizeHint()
        hint.setHeight(self.minimumSizeHint().height())
        return hint
    def visual_widgets(self) -> tuple:
        return (self.keyboard, self.falling, self.overlay_keyboard)

    def note_keyboards(self) -> tuple[KeyboardWidget, ...]:
        """Teclados que encienden notas y pedal (el flotante va completo o, si se pide, alineado con el video)."""
        return (self.keyboard, self.overlay_keyboard, self.floating_keyboard.keyboard)

    def set_floating_geometry(self, geometry: tuple[float, float, float, float] | None) -> None:
        self.video_frame.floating_geometry = geometry
        self.video_frame.place_overlays()

    def reset_floating_geometry(self) -> None:
        self.set_floating_geometry(None)
        self.floating_geometry_changed.emit(None)

    def _on_floating_committed(self, geometry: tuple) -> None:
        self.video_frame.floating_geometry = geometry
        self.floating_geometry_changed.emit(geometry)

    def set_frame_size(self, frame_size: tuple[int, int] | None) -> None:
        """Tamaño del cuadro del video, para saber dónde se ve dentro del widget; sin dato, el de omisión."""
        if frame_size and frame_size[0] > 0 and frame_size[1] > 0:
            self.frame_size = frame_size
        else:
            self.frame_size = DEFAULT_FRAME_SIZE
        self.update_video_rect()

    def set_keyboard_mode(self, mode: str) -> None:
        for widget in (self.keyboard, self.falling):
            widget.set_geometry_mode(mode)
        self.keyboard_strip.set_mode(mode)

    def set_manual_alignment(self, alignment) -> None:
        for widget in self.visual_widgets():
            widget.set_manual_alignment(alignment)

    def set_roll_mode(self, mode: str) -> None:
        """Reordena el teclado y las notas dentro del visor de piano y recupera los tamaños de ese modo."""
        if mode == self.roll_mode and self.roll_stack.currentWidget() is self.roll_widgets[mode]:
            return
        self.roll_mode = mode
        self.roll_stack.setCurrentWidget(self.roll_widgets[mode])
        self.roll_toolbar.set_view_mode(mode)
        for position, name in enumerate(PIANO_PART_ORDER[mode]):
            self.piano_splitter.insertWidget(position, self._piano_widgets[name])
        self._place_piano_restore_buttons(mode)
        self.update_video_rect()

    def _place_piano_restore_buttons(self, mode: str) -> None:
        """Cada franja de volver a mostrar queda en el borde donde está su parte: la primera del modo arriba, la
        segunda abajo."""
        first, second = PIANO_PART_ORDER[mode]
        self.piano_body_layout.removeWidget(self.restore_buttons[first])
        self.piano_body_layout.removeWidget(self.restore_buttons[second])
        self.piano_body_layout.insertWidget(0, self.restore_buttons[first])
        self.piano_body_layout.addWidget(self.restore_buttons[second])

    def ordered_parts(self) -> tuple[str, ...]:
        """El video y, dentro del visor de piano, el teclado y las notas en el orden del modo."""
        return ("video", *PIANO_PART_ORDER[self.roll_mode])

    # Visores: qué lugar muestra cada uno.

    def set_slots(self, slots: tuple[StageSlot, ...]) -> None:
        """Los visores del escenario de arriba abajo (0, 1 o 2)."""
        self.slots = tuple(slots)
        if PIANO_VIEWER in self.shown_viewers() and not any(self.visible_parts[part] for part in PIANO_PARTS):
            # El piano vuelve al escenario con el teclado y las notas (salió al ocultarse los 2).
            self.visible_parts.update({part: True for part in PIANO_PARTS})
        for position, slot in enumerate(self.slots):
            self.viewer_splitter.insertWidget(position, self.panes[slot.viewer])
        is_split = len(self.slots) > 1
        for pane in self.panes.values():
            pane.bar.set_split(is_split)
            pane.bar.close_button.setVisible(True)
        self._apply_visibility()
        self.parts_changed.emit()

    def shown_viewers(self) -> tuple[str, ...]:
        return tuple(slot.viewer for slot in self.slots)

    def is_viewer_shown(self, viewer: str) -> bool:
        """El visor está en el escenario y se ve (en pantalla completa solo el video, y el teclado si va abajo)."""
        if self.is_fullscreen:
            return viewer == PIANO_VIEWER and self.fullscreen_keyboard == "below"
        return viewer in self.shown_viewers()

    def split_sizes(self) -> tuple[int, int] | None:
        """Las alturas de los 2 visores cuando el escenario está dividido; None si no lo está."""
        if len(self.slots) < 2:
            return None
        sizes = dict(zip(VIEWERS, self._viewer_sizes(), strict=False))
        return sizes[self.slots[0].viewer], sizes[self.slots[1].viewer]

    def apply_split_sizes(self, split: tuple[int, int]) -> None:
        if len(self.slots) < 2:
            return
        # Antes de mostrarse el divisor no tiene alturas: se reparte una de referencia y Qt la escala al mostrarse.
        total = sum(self._viewer_sizes()) or SPLIT_REFERENCE_HEIGHT
        first = round(total * split[0] / max(1, sum(split)))
        sizes = {self.slots[0].viewer: first, self.slots[1].viewer: total - first}
        self.viewer_splitter.setSizes([sizes.get(self.viewer_splitter.widget(index).viewer, 0)
                                       for index in range(self.viewer_splitter.count())])

    def _viewer_sizes(self) -> list[int]:
        """Alturas de los paneles en el orden de VIEWERS (el divisor los tiene en el orden de los lugares)."""
        by_viewer = {self.viewer_splitter.widget(index).viewer: size
                     for index, size in enumerate(self.viewer_splitter.sizes())}
        return [by_viewer[viewer] for viewer in VIEWERS]

    # Alturas: video y visores, y dentro del piano el teclado y las notas.

    def sizes_to_save(self, saved: list[int]) -> list[int]:
        """[video, visores, primera y segunda parte del piano en el orden del modo]: las que se ven ahora y, para
        las ocultas, las guardadas (o las de omisión), así al volver a mostrarlas recuperan su altura."""
        sizes = list(saved) if len(saved) == STAGE_SIZE_COUNT else list(DEFAULT_SIZES[self.roll_mode])
        video_size, viewers_size = self.splitter.sizes()
        if self.is_part_shown("video") and video_size > 0:
            sizes[0] = video_size
        if self.slots and viewers_size > 0:
            sizes[1] = viewers_size
        for position, (name, size) in enumerate(zip(PIANO_PART_ORDER[self.roll_mode], self.piano_splitter.sizes(), strict=False)):
            if self.is_part_shown(name) and size > 0:
                sizes[2 + position] = size
        return sizes

    def refresh_palette(self) -> None:
        """Cambió la paleta de datos: el teclado, la cascada y los teclados de pantalla completa vuelven a tomar los
        colores del tema (el cambio invalida sus cachés de dibujo)."""
        for widget in (self.keyboard, self.falling, self.overlay_keyboard, self.floating_keyboard.keyboard):
            widget.set_palette(visual_palette())
        self.update()

    def apply_sizes(self, sizes: list[int]) -> None:
        sizes = sizes if len(sizes) == STAGE_SIZE_COUNT else DEFAULT_SIZES[self.roll_mode]
        self.splitter.setSizes(sizes[:2])
        self.piano_splitter.setSizes(sizes[2:])

    def set_part_visible(self, part: str, is_visible: bool) -> None:
        self.visible_parts[part] = is_visible
        self._apply_visibility()
        self.parts_changed.emit()

    def set_fullscreen(self, is_fullscreen: bool, keyboard_placement: str) -> None:
        self.is_fullscreen = is_fullscreen
        self.fullscreen_keyboard = keyboard_placement
        self._apply_visibility()

    def set_video_collapsed(self, is_collapsed: bool) -> None:
        """Una obra sin video con una parte abierta en la multipista no deja el cuadro negro del video arriba de su visor:
        el audio lo sigue llevando el reproductor aunque el cuadro no se vea (igual que con la multipista sola)."""
        if is_collapsed != self.is_video_collapsed:
            self.is_video_collapsed = is_collapsed
            self._apply_visibility()

    def set_awaiting_render_context(self, is_awaiting: bool) -> None:
        """El video solo crea su contexto de render al mostrarse y mpv no carga el medio (ni el audio) sin él: hasta
        entonces el cuadro se muestra aunque la vista lo oculte, y después vuelve a lo que la persona eligió."""
        if is_awaiting != self.is_awaiting_render_context:
            self.is_awaiting_render_context = is_awaiting
            self._apply_visibility()

    def _apply_visibility(self) -> None:
        overlay = self.is_fullscreen and self.fullscreen_keyboard == "overlay"
        floating = self.is_fullscreen and self.fullscreen_keyboard == "floating"
        if not self.is_fullscreen and not self.slots:
            self.visible_parts["video"] = True
        self.video_frame.setVisible(self.is_awaiting_render_context
                                    or (self.is_part_shown("video") and not self.is_video_collapsed))
        for viewer, pane in self.panes.items():
            pane.setVisible(self.is_viewer_shown(viewer))
            pane.bar.setVisible(not self.is_fullscreen)
        for name, widget in self._piano_widgets.items():
            widget.setVisible(self.is_part_shown(name))
        self.viewer_splitter.setVisible(any(self.is_viewer_shown(viewer) for viewer in VIEWERS))
        self._apply_restore_buttons_visibility()
        self.overlay_keyboard.setVisible(overlay)
        self.video_frame.overlay_keyboard = self.overlay_keyboard if overlay else None
        self.floating_keyboard.setVisible(floating)
        self.video_frame.floating_keyboard = self.floating_keyboard if floating else None
        self.video_frame.set_fullscreen_state(self.is_fullscreen)
        self.keyboard_strip.set_closable(not self.is_fullscreen)
        self.update_video_rect()

    def _apply_restore_buttons_visibility(self) -> None:
        """Las franjas de volver a mostrar: solo fuera de pantalla completa y solo de lo que se cerró (el video de una
        obra sin video no se ofrece; sin ningún visor, la franja abre el menú Visor)."""
        can_restore = not self.is_fullscreen
        has_piano = PIANO_VIEWER in self.shown_viewers()
        self.restore_buttons["video"].setVisible(
            can_restore and not self.visible_parts["video"] and not self.is_video_collapsed and bool(self.slots))
        for part in PIANO_PARTS:
            self.restore_buttons[part].setVisible(can_restore and has_piano and not self.visible_parts[part])
        self.viewer_restore_button.setVisible(can_restore and not self.slots)

    def is_part_shown(self, part: str) -> bool:
        """En pantalla completa se ve el video y, si va abajo, el teclado; las notas se ocultan. El teclado y las
        notas se ven solo con el visor de piano en el escenario."""
        if part == "video":
            return self.is_fullscreen or self.visible_parts["video"]
        if self.is_fullscreen:
            return part == "keyboard" and self.fullscreen_keyboard == "below"
        return PIANO_VIEWER in self.shown_viewers() and self.visible_parts[part]

    def update_video_rect(self) -> None:
        """Pasa a cada visualización dónde se ve el video, en sus propias coordenadas (misma x que el divisor)."""
        frame_width, frame_height = self.frame_size
        if self.is_part_shown("video"):
            rect = fit_video_rect(self.video_frame.width(), self.video_frame.height(), frame_width, frame_height)
            shared = VideoRect(rect.x, 0.0, rect.width, 0.0)
        else:
            rect, shared = None, None
        for widget in (self.keyboard, self.falling):
            widget.set_video_rect(shared)
        if rect is not None:
            top, height = overlay_keyboard_band(rect)
            self.video_frame.keyboard_band = (top, height)
            self.overlay_keyboard.set_video_rect(VideoRect(rect.x, 0.0, rect.width, height))
            self.floating_keyboard.keyboard.set_video_rect(VideoRect(rect.x, 0.0, rect.width, 0.0))
        self.video_frame.place_overlays()
