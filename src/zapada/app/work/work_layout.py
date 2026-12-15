"""Layout of the work view: the top row (multitrack and video side by side), full screen with its floating controls and
the viewers over the video, the sidebar, the docked mixer, the open part on its own and the place of the keyboard in
full screen."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QRect, Qt, QTimer
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from zapada.app.mixer.mixer_dock import DEFAULT_MIXER_HEIGHT
from zapada.app.settings import FULLSCREEN_KEYBOARD_CHOICES, FULLSCREEN_KEYBOARD_LABELS, settings_label
from zapada.app.ui import theme
from zapada.app.ui.live_text import translate
from zapada.app.work.fullscreen_bar import FullscreenBar, FullscreenControls
from zapada.app.work.stage import KEYBOARD_FLOATING, KEYBOARD_HIDDEN
from zapada.app.work.video_row import QWIDGET_MAX_SIZE
from zapada.works.view_state import StageSlot

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

logger = logging.getLogger(__name__)

MIN_WORK_AREA_HEIGHT = 160


class WorkLayoutMixin(WorkViewHost):
    """The layout of WorkView: what is shown, where and with what size."""

    def _init_layout_state(self) -> None:
        self.is_fullscreen = False
        self._is_sidebar_adjusting = False
        # The part the person opened from the multitrack (empty: every part in its lane; every work opens that way).
        # It is kept even while its lanes are not there yet; the part open right now is `stage_slots.open_part_track`.
        self.requested_part_track = ""
        # In full screen the viewers go over the video (on by default each time); the person can take them off.
        self.is_viewer_overlay_on = True
        # The placement of the keyboard before the floating keyboard of the full screen bar, to go back to it.
        self.keyboard_placement_before_floating = KEYBOARD_HIDDEN
        # The person asked for the floating keyboard in this full screen: it shows even over a viewer with its own
        # keyboard, which otherwise starts it off.
        self.is_floating_keyboard_requested = False
        self.fullscreen_bar = FullscreenBar()
        self.fullscreen_controls = FullscreenControls(self.fullscreen_bar, self)
        self.fullscreen_controls.hide()
        self.overlay_timer = QTimer(self)
        self.overlay_timer.setSingleShot(True)
        self.overlay_timer.setInterval(theme.OVERLAY_HIDE_DELAY_MS)
        self.overlay_timer.timeout.connect(self._hide_overlay)
        self.overlay_effect = QGraphicsOpacityEffect(self.fullscreen_controls)
        self.overlay_effect.setOpacity(1.0)
        self.overlay_effect.setEnabled(False)
        self.fullscreen_controls.setGraphicsEffect(self.overlay_effect)
        self.overlay_animation = QPropertyAnimation(self.overlay_effect, b"opacity", self)
        self.overlay_animation.setDuration(theme.DURATION_BASE)
        self.overlay_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.overlay_animation.finished.connect(self._on_overlay_faded)

    def _connect_layout_signals(self) -> None:
        dock = self.multitrack.dock
        dock.maximize_toggled.connect(self.set_mixer_maximized)
        dock.close_requested.connect(lambda: self.set_mixer_open(False))
        self.center_splitter.splitterMoved.connect(self._on_center_splitter_moved)
        self.multitrack.view.mixer_toggled.connect(self.set_mixer_open)
        self.multitrack.open_requested.connect(self.open_part)
        self.multitrack.read_as_requested.connect(self.stage_slots.show_track_read_as_menu)
        self.stage_slots.read_as_track_chosen.connect(self._open_part_read_as)
        self.stage.all_parts_requested.connect(self.show_all_parts)
        self.video.double_clicked.connect(lambda: self.fullscreen_requested.emit(not self.is_fullscreen))
        self.stage.video_frame.fullscreen_toggled.connect(
            lambda: self.fullscreen_requested.emit(not self.is_fullscreen))
        self.stage.video_frame.mouse_moved.connect(self._on_overlay_activity)
        self.transport.keyboard_placement_requested.connect(
            lambda code: self.set_keyboard_placement(code, is_announced=True))
        self.stage.floating_keyboard.close_requested.connect(
            lambda: self.set_keyboard_placement(KEYBOARD_HIDDEN, is_announced=True))
        self.stage.floating_geometry_changed.connect(self._on_floating_geometry_changed)
        bar = self.fullscreen_bar
        bar.viewer_overlay_toggled.connect(self.set_viewer_overlay)
        bar.part_requested.connect(lambda: self._choose_from_fullscreen(self.stage_slots.show_part_menu,
                                                                        bar.part_button))
        bar.viewer_requested.connect(lambda: self._choose_from_fullscreen(self.stage_slots.show_viewer_menu,
                                                                          bar.viewer_button))
        bar.read_as_requested.connect(lambda: self._choose_from_fullscreen(self.stage_slots.show_read_as_menu,
                                                                           bar.read_as_button))
        bar.floating_keyboard_toggled.connect(self._set_floating_keyboard)
        self.stage_slots.bars_refreshed.connect(self._sync_fullscreen_bar)
        self.stage.parts_changed.connect(self._sync_fullscreen_bar)
        self.sidebar.collapsed_changed.connect(self._on_sidebar_collapsed)
        self.sidebar.page_changed.connect(self._on_sidebar_page)
        self.mix.availability_changed.connect(self._on_tracks_availability_changed)
        self.mix.page_requested.connect(self.sidebar.show_page)

    def _reapply_work_layout(self) -> None:
        """With the media loaded, the multitrack can hide the stage again (outside the drawing of the video)."""
        if self.paths is not None:
            self._apply_work_layout()

    def _save_splitter_sizes(self) -> None:
        if not self.is_fullscreen:
            saved = self.settings.splitter_sizes(self.stage.roll_mode)
            self.settings.set_splitter_sizes(self.stage.roll_mode, self.stage.sizes_to_save(saved))

    def cycle_keyboard_placement(self) -> None:
        choices = FULLSCREEN_KEYBOARD_CHOICES
        current = self.fullscreen_keyboard_placement()
        self.set_keyboard_placement(choices[(choices.index(current) + 1) % len(choices)], is_announced=True)

    def set_keyboard_placement(self, code: str, is_announced: bool = False) -> None:
        """Where the keyboard goes in full screen: hidden, over the keys of the video, floating or below."""
        self.settings.fullscreen_keyboard = code
        if is_announced:
            self.is_floating_keyboard_requested = code == KEYBOARD_FLOATING
        self.transport.set_keyboard_placement(code)
        self._arrange_fullscreen_stage()
        self.state_changed.emit()
        if is_announced:
            self.message_posted.emit(translate("WorkView", "Fullscreen keyboard: {placement}").format(
                placement=settings_label(FULLSCREEN_KEYBOARD_LABELS[code])))

    def _on_floating_geometry_changed(self, geometry: tuple[float, float, float, float] | None) -> None:
        self.settings.floating_keyboard_geometry = geometry

    def set_fullscreen(self, is_fullscreen: bool) -> None:
        """Full screen: the video fills the screen without the sidebar, the multitrack or the mixer. With a viewer open
        it goes over the video; the bar of full screen and the transport float over it and hide by themselves. The
        video widget does not move (only its panel changes size), so mpv keeps playing in sync."""
        if is_fullscreen == self.is_fullscreen:
            return
        if not is_fullscreen:
            self._save_splitter_sizes()
        self.is_fullscreen = is_fullscreen
        self.is_viewer_overlay_on = True
        self.is_floating_keyboard_requested = False
        frame = self.stage.video_frame
        self.sidebar.setVisible(not is_fullscreen)
        self.overlay_timer.stop()
        self.overlay_animation.stop()
        self.overlay_effect.setOpacity(1.0)
        self.overlay_effect.setEnabled(False)
        controls = self.fullscreen_controls
        if is_fullscreen:
            self.center_layout.removeWidget(self.transport)
            self.transport.set_overlay(True)
            controls.set_transport(self.transport)
            controls.setParent(frame)
            frame.overlay_transport = controls
            controls.show()
            self.transport.show()
        else:
            frame.overlay_transport = None
            controls.set_transport(None)
            controls.hide()
            controls.setParent(self)
            self.transport.set_overlay(False)
            self.center_layout.addWidget(self.transport)
            self.transport.show()
            self.video.unsetCursor()
        if self.paths is not None:
            self._apply_work_layout()
        else:
            self._apply_mixer_layout()
            self._arrange_fullscreen_stage()
        if not is_fullscreen:
            self.stage.apply_sizes(self.settings.splitter_sizes(self.stage.roll_mode))
        frame.place_overlays()
        self._on_overlay_activity()
        self.state_changed.emit()

    def is_viewer_open(self) -> bool:
        """A viewer is on the stage right now: with the multitrack, only with a part open."""
        return bool(self.stage.slots) and (not self.multitrack.is_multitrack() or self.is_part_open())

    def set_viewer_overlay(self, is_on: bool) -> None:
        """The viewers over the video in full screen. Turning them on without a viewer open opens the part of the top
        viewer (or, without any viewer, the Viewer menu)."""
        if not self.is_fullscreen:
            return
        self.is_viewer_overlay_on = is_on
        if is_on and not self.is_viewer_open():
            self._open_viewer_from_fullscreen()
        self._arrange_fullscreen_stage()
        self._on_overlay_activity()
        self.state_changed.emit()

    def _open_viewer_from_fullscreen(self) -> None:
        if not self.stage.slots:
            self.stage_slots.show_viewer_menu(anchor=self.fullscreen_bar.viewer_button)
            return
        self._reveal_stage_of_multitrack()

    def _choose_from_fullscreen(self, show_menu, anchor: QWidget) -> None:
        """Part, Viewer and View as of the full screen bar act on the top viewer, which comes over the video first."""
        if not self.is_viewer_open() or not self.is_viewer_overlay_on:
            self.is_viewer_overlay_on = True
            if self.stage.slots:
                self._open_viewer_from_fullscreen()
            self._arrange_fullscreen_stage()
        self.overlay_timer.stop()
        show_menu(anchor=anchor)

    def _set_floating_keyboard(self, is_on: bool) -> None:
        """The floating keyboard of the full screen bar; turning it off goes back to the placement it had before."""
        current = self.settings.fullscreen_keyboard
        if is_on:
            if current != KEYBOARD_FLOATING:
                self.keyboard_placement_before_floating = current
            self.set_keyboard_placement(KEYBOARD_FLOATING, is_announced=True)
        elif current == KEYBOARD_FLOATING:
            previous = self.keyboard_placement_before_floating
            self.set_keyboard_placement(previous if previous != KEYBOARD_FLOATING else KEYBOARD_HIDDEN,
                                        is_announced=True)

    def _arrange_fullscreen_stage(self) -> None:
        """Where the stage goes: in full screen with a viewer open and the overlay on, over the bottom of the video;
        otherwise in the work area (in full screen, only if the keyboard goes below)."""
        frame = self.stage.video_frame
        is_overlay = self.is_overlay_shown()
        self.stage.set_fullscreen(self.is_fullscreen, self.fullscreen_keyboard_placement(), is_overlay)
        if is_overlay and frame.overlay_stage is None:
            self.stage.setParent(frame)
            frame.overlay_stage = self.stage
        elif not is_overlay and frame.overlay_stage is not None:
            frame.overlay_stage = None
            self.work_area.insertWidget(1, self.stage)
            self.work_area.setStretchFactor(1, 1)
        if self.is_fullscreen:
            is_below = not is_overlay and self.is_viewer_open() and self.stage.has_shown_viewer()
            self.stage.setVisible(is_overlay or is_below)
        self._sync_fullscreen_bar()
        frame.place_overlays()

    def is_overlay_shown(self) -> bool:
        return self.is_fullscreen and self.is_viewer_overlay_on and self.is_viewer_open()

    def fullscreen_keyboard_placement(self) -> str:
        """The placement of the keyboard in full screen: the setting, except that the floating keyboard starts off
        over a viewer that already draws a keyboard (2 keyboards, one hiding the other) until the person asks for it."""
        placement = self.settings.fullscreen_keyboard
        if (placement == KEYBOARD_FLOATING and not self.is_floating_keyboard_requested and self.is_overlay_shown()
                and self.stage.draws_keyboard()):
            return KEYBOARD_HIDDEN
        return placement

    def _sync_fullscreen_bar(self) -> None:
        slots = self.stage.slots
        placement = self.fullscreen_keyboard_placement()
        if self.is_fullscreen and self.stage.fullscreen_keyboard != placement:
            # Another viewer or piano part over the video: the floating keyboard follows whether it draws a keyboard.
            self.stage.set_fullscreen(True, placement, self.stage.is_viewer_overlay)
        self.transport.set_keyboard_placement(placement)
        read_as_button = self.stage.panes[slots[0].viewer].bar.read_as_button if slots else None
        self.fullscreen_bar.set_state(
            self.is_overlay_shown(),
            read_as_button is not None and not read_as_button.isHidden(),
            placement == KEYBOARD_FLOATING)
        if self.is_fullscreen:
            self.stage.video_frame.place_overlays()

    def toast_area(self, window: QWidget) -> QRect:
        """Where the notices go, in `window` coordinates: the video panel, the stage and the multitrack (or its
        strip), which only have the content of the video, the viewers or the lanes at the bottom right. The transport
        and the sidebar stay out (Optimize and its state are at the bottom of the Tracks panel); in full screen, the
        transport floating over the video."""
        area = QRect()
        for widget in (self.stage.video_frame, self.multitrack.view, self.stage):
            if widget.isVisible():
                area = area.united(QRect(widget.mapTo(window, QPoint(0, 0)), widget.size()))
        if area.isNull():
            area = QRect(self.stage.mapTo(window, QPoint(0, 0)), self.stage.size())
        if self.is_fullscreen:
            area.setBottom(self.fullscreen_controls.mapTo(window, QPoint(0, 0)).y() - 1)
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
            self.fullscreen_controls.show()
            self.overlay_effect.setEnabled(True)
            self.overlay_animation.stop()
            self.overlay_animation.setStartValue(self.overlay_effect.opacity())
            self.overlay_animation.setEndValue(1.0)
            self.overlay_animation.start()

    def _hide_overlay(self) -> None:
        if not self.is_fullscreen or not self.controller.clock.is_playing or self.fullscreen_controls.underMouse():
            return
        self.video.setCursor(Qt.CursorShape.BlankCursor)
        self.overlay_effect.setEnabled(True)
        self.overlay_animation.stop()
        self.overlay_animation.setStartValue(self.overlay_effect.opacity())
        self.overlay_animation.setEndValue(0.0)
        self.overlay_animation.start()

    def _on_overlay_faded(self) -> None:
        """Invisible, the bar hides (it stops repainting every frame); opaque, the opacity effect is not needed and
        would paint it twice."""
        if self.overlay_animation.endValue() == 0.0:
            if self.is_fullscreen:
                self.fullscreen_controls.hide()
        else:
            self.overlay_effect.setEnabled(False)

    def _on_sidebar_collapsed(self, is_collapsed: bool) -> None:
        self.settings.is_sidebar_collapsed = is_collapsed
        self.state_changed.emit()

    def _on_sidebar_page(self, page: str) -> None:
        if not self._is_sidebar_adjusting:
            self.settings.sidebar_page = page

    def _on_tracks_availability_changed(self, is_available: bool) -> None:
        """The work now has (or no longer has) several tracks. With Tracks available and no section chosen by hand,
        Tracks stays open (the default one); what the app moves by itself does not count as the person's choice."""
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
        """With more than 1 instrument the work is shown in the multitrack and the stage appears when a part opens;
        with 1 (or without a mixer) the stage is shown alone.

        The requested part (`requested_part_track`, the one view.json keeps) is kept even while its lanes are not
        there yet, because the mixer arrives after the work opens; the part open right now is
        `stage_slots.open_part_track`, which this method sets from the requested one."""
        section = self.multitrack
        is_multitrack = section.is_multitrack()
        is_open = is_multitrack and self._is_part_track(self.requested_part_track)
        self.stage_slots.open_part_track = self.requested_part_track if is_open else ""
        self.stage_slots.refresh_bars()
        view = section.view
        was_stage_hidden = self.stage.isHidden()
        was_capped = self.video_splitter.maximumHeight() < QWIDGET_MAX_SIZE
        view.set_strip(is_open, self.requested_part_track if is_open else "")
        self.stage.set_awaiting_render_context(self._is_awaiting_render_context())
        self.stage.set_video_collapsed(not self.has_video)
        # The strip is as tall as its lanes unless the video sits beside it: then the row's height is the person's.
        is_video_beside = is_open and not self.stage.video_frame.isHidden() and not self.is_fullscreen
        is_strip_capped = is_open and not is_video_beside and not self.is_fullscreen
        if is_open:
            view.setMinimumHeight(view.strip_minimum_height())
            view.setMaximumHeight(QWIDGET_MAX_SIZE if is_video_beside else view.strip_height())
        else:
            view.setMinimumHeight(0)
            view.setMaximumHeight(QWIDGET_MAX_SIZE)
        self.video_splitter.setMaximumHeight(view.strip_height() if is_strip_capped else QWIDGET_MAX_SIZE)
        self.work_area.setStretchFactor(0, 0 if is_strip_capped else 1)
        self._apply_work_widgets_visibility()
        self._divide_work_area(is_capped=is_strip_capped, was_capped=was_capped,
                               was_stage_hidden=was_stage_hidden)
        # Only the lanes of a single track take its M, S and volume off its row: a group (Vocals, a family, the drums
        # with their pieces) keeps them in the Tracks panel, where its children fold (TracksPanel.is_mixed_in_lane).
        self.mix.panel.set_lane_tracks(frozenset(lane.track for lane in section.lanes) if is_multitrack
                                       else frozenset())
        self._apply_mixer_layout()
        self._arrange_fullscreen_stage()
        self._repaint_visuals()

    def _divide_work_area(self, is_capped: bool, was_capped: bool, was_stage_hidden: bool) -> None:
        """Gives the top row and the viewers their heights when the stage appears or the row stops or starts being as
        tall as the strip (a splitter does not give back the space a capped widget could not take)."""
        if self.stage.isHidden() or self.is_fullscreen:
            return
        if is_capped:
            total = sum(self.work_area.sizes())
            cap = self.video_splitter.maximumHeight()
            if total > cap:
                self.work_area.setSizes([cap, total - cap])
        elif was_capped or was_stage_hidden:
            self.stage.apply_sizes(self.settings.splitter_sizes(self.stage.roll_mode))

    def _apply_work_widgets_visibility(self) -> None:
        """The multitrack, the stage and the top row. The row stays (with the video alone) in full screen and while
        the maximized mixer waits for the video's render context; the multitrack and the stage do not."""
        is_video_only = self.is_fullscreen or self._is_mixer_covering()
        self.multitrack.view.setVisible(self.multitrack.is_multitrack() and not is_video_only)
        is_stage_open = not self.multitrack.is_multitrack() or self.is_part_open()
        self.stage.setVisible(is_stage_open and not self._is_mixer_covering())
        self.video_splitter.fit_sizes()

    def _is_mixer_covering(self) -> bool:
        """The maximized mixer takes the whole work area (out of full screen)."""
        return self.is_mixer_shown() and self.view_settings.is_mixer_maximized

    def is_mixer_shown(self) -> bool:
        """The mixer is shown with the multitrack and out of full screen."""
        return (self.view_settings.is_mixer_open and self.multitrack.is_multitrack() and not self.is_fullscreen)

    def _apply_mixer_layout(self) -> None:
        dock = self.multitrack.dock
        is_shown = self.is_mixer_shown()
        is_maximized = is_shown and self.view_settings.is_mixer_maximized
        dock.setVisible(is_shown)
        # The maximized mixer takes the place of the video too (unless mpv still waits for its render context).
        self.work_area.setVisible(not is_maximized or self._is_awaiting_render_context())
        if not self.is_fullscreen:
            self._apply_work_widgets_visibility()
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
        """Dragging the splitter saves the height of the mixer (with a delay, like the other splitters)."""
        if self.multitrack.dock.isVisible() and not self.view_settings.is_mixer_maximized:
            self.view_settings.mixer_height = self.multitrack.dock.height()
            self.split_save_timer.start()

    def open_part(self, track: str) -> None:
        """Opens a part of the multitrack (double click, Open or a click on the strip): its viewer below and the
        strip above with the part highlighted."""
        if not self.multitrack.is_multitrack() or not self._is_part_track(track):
            return
        if track == self.requested_part_track and self.stage.isVisible():
            return
        if not self.stage_slots.open_part(track):
            return
        self.requested_part_track = track
        self.view_settings.is_mixer_maximized = False
        self._apply_work_layout()
        self._save_view_settings()
        self.state_changed.emit()

    def _open_part_read_as(self, track: str) -> None:
        """A lane read as another instrument opens again, now in the viewer of that instrument."""
        self.requested_part_track = ""
        self.open_part(track)

    def open_selected_part(self) -> None:
        """Opens the part of the chosen lane of the multitrack (a click on its header or its row)."""
        track = self.multitrack.view.canvas.selected_track
        if track:
            self.open_part(track)

    def _reveal_stage_of_multitrack(self) -> None:
        """A viewer the person chose (shortcut, palette, Viewer menu or Tracks panel) while the multitrack shows all
        the parts would change a hidden stage: the part it shows opens, so the choice is seen."""
        slots = self.stage.slots
        if (self.stage_slots.is_automatic_change or not self.multitrack.is_multitrack()
                or self.stage_slots.open_part_track or not slots):
            return
        part = self.stage_slots.part_of(slots[0].viewer)
        if part is None or not self._is_part_track(part.track):
            return
        self.requested_part_track = part.track
        self.stage_slots.open_part_track = part.track
        self.view_settings.is_mixer_maximized = False
        self.stage_slots.set_slots([StageSlot(slots[0].viewer, slots[0].part or part.track), *slots[1:]])
        self._apply_work_layout()

    def _is_part_track(self, track: str) -> bool:
        """A part of the work opens even without a lane (Others with recovered instruments): the strip highlights its
        lane if it has one."""
        return track in self.multitrack.contents or self.stage_slots.find_part(track) is not None

    def show_all_parts(self) -> None:
        """Back to every part (Escape, the breadcrumb or the X of the part)."""
        if not self.requested_part_track:
            return
        self.requested_part_track = ""
        self.stage_slots.close_part()
        self._apply_work_layout()
        self._save_view_settings()
        self.state_changed.emit()

    def is_part_open(self) -> bool:
        """A part of the multitrack is open right now (not only requested)."""
        return bool(self.stage_slots.open_part_track)

    def _sync_open_part(self) -> None:
        """If the part of the top viewer changed through the Part menu (Ctrl+8), the strip highlights the new one;
        without a part (the mix) there is nothing to highlight and every part comes back (a part without a lane does
        stay open)."""
        if not self.is_part_open() or not self.stage.slots:
            return
        part = self.stage_slots.part_of(self.stage.slots[0].viewer)
        if part is None:
            self.show_all_parts()
        elif part.track != self.requested_part_track:
            self.requested_part_track = part.track
            self._apply_work_layout()
