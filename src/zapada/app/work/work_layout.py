"""Disposición de la vista de obra: pantalla completa con el transporte flotante, la barra lateral, el mezclador
acoplado, la parte abierta sola y el lugar del teclado en pantalla completa."""
from __future__ import annotations

import logging

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect, QWidget,
)

from zapada.app.mixer.mixer_dock import DEFAULT_MIXER_HEIGHT
from zapada.app.settings import FULLSCREEN_KEYBOARD_CHOICES, FULLSCREEN_KEYBOARD_LABELS, settings_label
from zapada.app.ui.live_text import translate

logger = logging.getLogger(__name__)

# El alto máximo de un widget en Qt (QWIDGETSIZE_MAX, que PySide6 no exporta).
QWIDGET_MAX_SIZE = (1 << 24) - 1
MIN_WORK_AREA_HEIGHT = 160


class WorkLayoutMixin:
    """La disposición de WorkView: qué se ve, dónde y con qué tamaño."""

    def _reapply_work_layout(self) -> None:
        """Con el medio cargado, la multipista puede volver a ocultar el escenario (va fuera del dibujo del video)."""
        if self.paths is not None:
            self._apply_work_layout()

    def _save_splitter_sizes(self) -> None:
        if not self.is_fullscreen:
            saved = self.settings.splitter_sizes(self.stage.roll_mode)
            self.settings.set_splitter_sizes(self.stage.roll_mode, self.stage.sizes_to_save(saved))

    def cycle_keyboard_placement(self) -> None:
        choices = FULLSCREEN_KEYBOARD_CHOICES
        current = self.settings.fullscreen_keyboard
        self.set_keyboard_placement(choices[(choices.index(current) + 1) % len(choices)], is_announced=True)

    def set_keyboard_placement(self, code: str, is_announced: bool = False) -> None:
        """Dónde va el teclado en pantalla completa: oculto, sobre las teclas del video, flotante o abajo."""
        self.settings.fullscreen_keyboard = code
        self.stage.set_fullscreen(self.is_fullscreen, code)
        self.transport.set_keyboard_placement(code)
        self.state_changed.emit()
        if is_announced:
            self.message_posted.emit(translate("WorkView", "Fullscreen keyboard: {placement}").format(
                placement=settings_label(FULLSCREEN_KEYBOARD_LABELS[code])))

    def _on_floating_geometry_changed(self, geometry) -> None:
        self.settings.floating_keyboard_geometry = geometry

    def set_fullscreen(self, is_fullscreen: bool) -> None:
        """Pantalla completa: sin barra lateral, el transporte flota sobre el video y se oculta solo."""
        if is_fullscreen == self.is_fullscreen:
            return
        if not is_fullscreen:
            self._save_splitter_sizes()
        self.is_fullscreen = is_fullscreen
        self._apply_mixer_layout()
        frame = self.stage.video_frame
        self.sidebar.setVisible(not is_fullscreen)
        self.overlay_timer.stop()
        self.overlay_animation.stop()
        if is_fullscreen:
            self.center_layout.removeWidget(self.transport)
            self.transport.setParent(frame)
            self.transport.set_overlay(True)
            self.transport.setGraphicsEffect(self.overlay_effect)
            self.overlay_effect.setEnabled(False)
            frame.overlay_transport = self.transport
            self.transport.show()
        else:
            frame.overlay_transport = None
            self.transport.setGraphicsEffect(None)
            self.overlay_effect = QGraphicsOpacityEffect(self.transport)
            self.overlay_animation.setTargetObject(self.overlay_effect)
            self.transport.set_overlay(False)
            self.center_layout.addWidget(self.transport)
            self.transport.show()
            self.video.unsetCursor()
        self.stage.set_fullscreen(is_fullscreen, self.settings.fullscreen_keyboard)
        if not is_fullscreen:
            self.stage.apply_sizes(self.settings.splitter_sizes(self.stage.roll_mode))
        frame.place_overlays()
        self._on_overlay_activity()
        self.state_changed.emit()

    def toast_area(self, window: QWidget) -> QRect:
        """Dónde van los avisos, en coordenadas de `window`: el escenario y la multipista (o su franja), que abajo a
        la derecha solo tienen el contenido de los visores o de los carriles. Afuera quedan el transporte y la barra
        lateral (abajo del panel Pistas están Optimizar y su estado); en pantalla completa, el transporte que flota
        sobre el video."""
        area = QRect()
        for widget in (self.multitrack.view, self.stage):
            if widget.isVisible():
                area = area.united(QRect(widget.mapTo(window, QPoint(0, 0)), widget.size()))
        if area.isNull():
            area = QRect(self.stage.mapTo(window, QPoint(0, 0)), self.stage.size())
        if self.is_fullscreen:
            area.setBottom(self.transport.mapTo(window, QPoint(0, 0)).y() - 1)
        return area

    def _on_overlay_activity(self) -> None:
        if not self.is_fullscreen:
            return
        self._show_overlay()
        if self.controller.clock.is_playing:
            self.overlay_timer.start()

    def _show_overlay(self) -> None:
        if not self.is_fullscreen:
            return
        self.video.unsetCursor()
        if self.overlay_effect.opacity() < 1.0:
            self.transport.show()
            self.overlay_effect.setEnabled(True)
            self.overlay_animation.stop()
            self.overlay_animation.setStartValue(self.overlay_effect.opacity())
            self.overlay_animation.setEndValue(1.0)
            self.overlay_animation.start()

    def _hide_overlay(self) -> None:
        if not self.is_fullscreen or not self.controller.clock.is_playing or self.transport.underMouse():
            return
        self.video.setCursor(Qt.CursorShape.BlankCursor)
        self.overlay_effect.setEnabled(True)
        self.overlay_animation.stop()
        self.overlay_animation.setStartValue(self.overlay_effect.opacity())
        self.overlay_animation.setEndValue(0.0)
        self.overlay_animation.start()

    def _on_overlay_faded(self) -> None:
        """Invisible, la barra se oculta (deja de repintarse a cada cuadro); opaca, sobra el efecto de opacidad,
        que la haría pintar dos veces."""
        if self.overlay_animation.endValue() == 0.0:
            if self.is_fullscreen:
                self.transport.hide()
        else:
            self.overlay_effect.setEnabled(False)

    def _on_sidebar_collapsed(self, is_collapsed: bool) -> None:
        self.settings.sidebar_collapsed = is_collapsed
        self.state_changed.emit()

    def _on_sidebar_page(self, page: str) -> None:
        if not self._is_sidebar_adjusting:
            self.settings.sidebar_page = page

    def _on_tracks_availability_changed(self, is_available: bool) -> None:
        """La obra pasó a tener (o dejó de tener) varias pistas. Con Pistas disponible y sin una sección elegida a mano
        queda abierto Pistas (la de omisión); lo que el sistema mueve solo no cuenta como elección de la persona."""
        self._is_sidebar_adjusting = True
        try:
            self.sidebar.set_page_available("tracks", is_available)
            if is_available and not self.settings.has_sidebar_page:
                self.sidebar.show_page("tracks")
        finally:
            self._is_sidebar_adjusting = False
        if self.paths is not None:
            self._apply_work_layout()

    def _apply_work_layout(self) -> None:
        """Con más de 1 instrumento la obra se ve en la multipista y el escenario aparece al abrir una parte; con 1
        (o sin mezclador) se ve el escenario solo. La parte abierta se conserva aunque sus carriles todavía no estén
        (el mezclador llega después de abrir la obra)."""
        section = self.multitrack
        is_multitrack = section.is_multitrack()
        is_open = is_multitrack and self._is_part_track(self.open_part_track)
        self.stage_slots.open_part_track = self.open_part_track if is_open else ""
        self.stage_slots.refresh_bars()
        view = section.view
        view.set_strip(is_open, self.open_part_track if is_open else "")
        if is_open:
            view.setMinimumHeight(view.strip_minimum_height())
            view.setMaximumHeight(view.strip_height())
        else:
            view.setMinimumHeight(0)
            view.setMaximumHeight(QWIDGET_MAX_SIZE)
        self.work_layout.setStretchFactor(view, 0 if is_open else 1)
        view.setVisible(is_multitrack)
        is_awaiting_context = self._is_awaiting_render_context()
        self.stage.setVisible(not is_multitrack or is_open or is_awaiting_context)
        self.stage.set_awaiting_render_context(is_awaiting_context)
        self.stage.set_video_collapsed(is_open and not self.has_video)
        self.mix.panel.set_lane_tracks(frozenset(section.contents) if is_multitrack else frozenset())
        self._apply_mixer_layout()
        self._repaint_visuals()

    def is_mixer_shown(self) -> bool:
        """El mezclador se ve con la multipista y fuera de la pantalla completa."""
        return (self.view_settings.is_mixer_open and self.multitrack.is_multitrack() and not self.is_fullscreen)

    def _apply_mixer_layout(self) -> None:
        dock = self.multitrack.dock
        is_shown = self.is_mixer_shown()
        is_maximized = is_shown and self.view_settings.is_mixer_maximized
        dock.setVisible(is_shown)
        self.work_area.setVisible(not is_maximized)
        dock.set_maximized(self.view_settings.is_mixer_maximized)
        self.multitrack.view.set_mixer_open(self.view_settings.is_mixer_open)
        if is_shown and not is_maximized:
            total = max(self.center_splitter.height(), self.height() - self.transport.height())
            height = min(max(self.view_settings.mixer_height or DEFAULT_MIXER_HEIGHT, dock.minimumHeight()),
                         max(total - MIN_WORK_AREA_HEIGHT, dock.minimumHeight()))
            self.center_splitter.setSizes([max(total - height, 0), height])

    def set_mixer_open(self, is_open: bool) -> None:
        if is_open == self.view_settings.is_mixer_open:
            return
        self.view_settings.is_mixer_open = is_open
        if not is_open:
            self.view_settings.is_mixer_maximized = False
        self._apply_mixer_layout()
        self._save_view_settings()
        self.state_changed.emit()

    def set_mixer_maximized(self, is_maximized: bool) -> None:
        if is_maximized == self.view_settings.is_mixer_maximized and self.view_settings.is_mixer_open:
            return
        self.view_settings.is_mixer_open = self.view_settings.is_mixer_open or is_maximized
        self.view_settings.is_mixer_maximized = is_maximized
        self._apply_mixer_layout()
        self._save_view_settings()
        self.state_changed.emit()

    def toggle_mixer_maximized(self) -> None:
        self.set_mixer_maximized(not self.view_settings.is_mixer_maximized)

    def _on_center_splitter_moved(self, _position: int, _index: int) -> None:
        """Arrastrar el divisor guarda la altura del mezclador (con una demora, como los demás divisores)."""
        if self.multitrack.dock.isVisible() and not self.view_settings.is_mixer_maximized:
            self.view_settings.mixer_height = self.multitrack.dock.height()
            self.split_save_timer.start()

    def open_part(self, track: str) -> None:
        """Abre una parte de la multipista (doble clic, Abrir o clic en la franja): su visor abajo y la franja arriba
        con la parte resaltada."""
        if not self.multitrack.is_multitrack() or not self._is_part_track(track):
            return
        if track == self.open_part_track and self.stage.isVisible():
            return
        if not self.stage_slots.open_part(track):
            return
        self.open_part_track = track
        self.view_settings.is_mixer_maximized = False
        self._apply_work_layout()
        self._save_view_settings()
        self.state_changed.emit()

    def open_selected_part(self) -> None:
        """Abre la parte del carril elegido (clic en su cabecera o en su fila) de la multipista."""
        track = self.multitrack.view.canvas.selected_track
        if track:
            self.open_part(track)

    def _is_part_track(self, track: str) -> bool:
        """Una parte de la obra se abre aunque no tenga carril (Otros con instrumentos recuperados): la franja
        resalta su carril si lo tiene."""
        return track in self.multitrack.contents or any(part.track == track for part in self.stage_slots.parts)

    def show_all_parts(self) -> None:
        """Vuelve a todas las partes (Escape, la ruta o la X de la parte)."""
        if not self.open_part_track:
            return
        self.open_part_track = ""
        self.stage_slots.close_part()
        self._apply_work_layout()
        self._save_view_settings()
        self.state_changed.emit()

    def is_part_open(self) -> bool:
        return bool(self.stage_slots.open_part_track)

    def _sync_open_part(self) -> None:
        """Si la parte del visor de arriba cambió por el menú Parte (Ctrl+8), la franja resalta la nueva; si la nueva
        no es un carril (la mezcla), no hay a quién resaltar y se vuelve a todas las partes (una parte sin carril sí queda abierta)."""
        if not self.is_part_open() or not self.stage.slots:
            return
        part = self.stage_slots.part_of(self.stage.slots[0].viewer)
        if part is None:
            self.show_all_parts()
        elif part.track != self.open_part_track:
            self.open_part_track = part.track
            self._apply_work_layout()
