"""What a track plays, as a menu on its source button, for the track whose lyrics the synthetic voice can sing (the
lead vocals): its recording, its MIDI or its lyrics sung by the CHiAKi voice, and while that sung track does not exist
yet, the action that makes it. The Tracks panel rows and the mixer strips use it; the other tracks keep the plain
MIDI toggle (docs/app.md, "Sung by the synthetic voice")."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, QPoint, QSize, Qt
from PySide6.QtGui import QAction, QActionGroup, QGuiApplication, QIcon
from PySide6.QtWidgets import QMenu, QToolButton, QWidget

from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import Text, bind_call, resolve_text, translate
from zapada.app.ui.reset_default import set_tooltip_keeping_reset_hint
from zapada.audio.mix_state import TrackSource
from zapada.singing.availability import CREDIT

SUNG_ICON = "ph.microphone-fill"
SUNG_ICON_SIZE = 14
MENU_ICON = "ph.caret-down"
MENU_ICON_SIZE = 8


@dataclass(frozen=True)
class SungOffer:
    """What the synthetic voice can do for a track: its sung lyrics are ready, are being made, can be made, or cannot
    be made yet (`block_reason` says why)."""

    is_ready: bool = False
    is_making: bool = False
    block_reason: Text = ""


@dataclass(frozen=True)
class VoiceChoice:
    """The synthetic voice as an entry of the Change sound menu of a track with lyrics: what it can do (`offer`),
    whether the track plays it now (the same source the source chooser shows) and what choosing it does."""

    offer: SungOffer
    is_current: bool
    on_chosen: Callable[[], None]


def add_voice_entry(menu: QMenu, group: QActionGroup, voice: VoiceChoice) -> QAction:
    """The entry that makes the track sing its lyrics with the synthetic voice, at the top of the Change sound menu.
    Ready, it selects the sung source; otherwise it makes it (off while it is being made or cannot be yet, with the
    reason in its tooltip)."""
    offer = voice.offer
    action = menu.addAction(translate("TracksPanel", "Synthetic voice (sings the lyrics)"), voice.on_chosen)
    action.setObjectName("sound-voice")
    action.setCheckable(True)
    group.addAction(action)
    action.setChecked(voice.is_current)
    reason = resolve_text(offer.block_reason)
    if offer.is_ready:
        action.setToolTip(translate("TrackSource", "The CHiAKi voice sings the lyrics over the notes of the lead "
                                                   "vocals"))
    elif offer.is_making:
        action.setEnabled(False)
        action.setToolTip(translate("TrackSource", "The synthetic voice is singing the lyrics..."))
    elif reason:
        action.setEnabled(False)
        action.setToolTip(reason)
    else:
        action.setToolTip(translate(
            "TrackSource", "The CHiAKi voice sings the lyrics over the notes of the lead vocals, on the processor"))
    return action


def source_texts() -> dict[TrackSource, str]:
    return {TrackSource.ORIGINAL: translate("TrackSource", "Original recording"),
            TrackSource.MIDI: translate("TrackSource", "MIDI with the sound of its instrument"),
            TrackSource.SUNG: translate("TrackSource", "Sung by the synthetic voice")}


def make_source_menu(parent: QWidget, source: TrackSource, offer: SungOffer, on_source: Callable[[str], None],
                     on_make: Callable[[], None]) -> QMenu:
    """The sources of the track, the current one checked; the sung one only once it exists, otherwise the action that
    makes it (off, with the reason in its tooltip, while it cannot be made)."""
    menu = QMenu(parent)
    menu.setObjectName("TrackSourceMenu")
    menu.setToolTipsVisible(True)
    group = QActionGroup(menu)
    group.setExclusive(True)
    texts = source_texts()
    for value in (TrackSource.ORIGINAL, TrackSource.MIDI, *((TrackSource.SUNG,) if offer.is_ready else ())):
        action = menu.addAction(texts[value], lambda value=value: on_source(value.value))
        action.setObjectName(f"source-{value.value}")
        action.setCheckable(True)
        action.setChecked(value == source)
        group.addAction(action)
    if not offer.is_ready:
        if offer.is_making:
            make = menu.addAction(translate("TrackSource", "The synthetic voice is singing the lyrics..."))
            make.setEnabled(False)
        else:
            make = menu.addAction(translate("TrackSource", "Make it sung by the synthetic voice"), on_make)
            reason = resolve_text(offer.block_reason)
            make.setEnabled(not reason)
            make.setToolTip(reason or translate(
                "TrackSource", "The CHiAKi voice sings the lyrics over the notes of the lead vocals, on the processor"))
        make.setObjectName("source-make-sung")
    menu.addSeparator()
    credit = menu.addAction(CREDIT)
    credit.setObjectName("source-credit")
    credit.setEnabled(False)
    return menu


class SourceChooser(QObject):
    """Turns the source button of a track into the menu of its sources while the track has a sung offer (`set_offer`);
    without one the button stays the MIDI toggle. `on_source(value)` and `on_make()` say what the person chose."""

    def __init__(self, button: QToolButton, on_source: Callable[[str], None], on_make: Callable[[], None]) -> None:
        super().__init__(button)
        self.button = button
        self.on_source = on_source
        self.on_make = on_make
        self.offer: SungOffer | None = None
        self.source = TrackSource.ORIGINAL
        self.menu: QMenu | None = None
        button.clicked.connect(self._on_clicked)
        bind_call(self, self._refresh_tooltip)

    @property
    def is_active(self) -> bool:
        return self.offer is not None

    def set_offer(self, offer: SungOffer | None) -> None:
        self.offer = offer
        self.show_source(self.source)

    def show_source(self, source: TrackSource) -> None:
        """The button as the track plays: lit for MIDI and for the sung lyrics, with the voice's icon for the latter."""
        self.source = source if self.is_active or source != TrackSource.SUNG else TrackSource.ORIGINAL
        is_sung = self.is_active and self.source == TrackSource.SUNG
        self.button.blockSignals(True)
        self.button.setChecked(self.source != TrackSource.ORIGINAL)
        self.button.blockSignals(False)
        if is_sung:
            self.button.setIcon(icon(SUNG_ICON))
            self.button.setIconSize(QSize(SUNG_ICON_SIZE, SUNG_ICON_SIZE))
            self.button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        elif self.is_active:
            # The caret after "MIDI" (in the reading direction) says the button opens a menu.
            is_left_to_right = QGuiApplication.layoutDirection() == Qt.LayoutDirection.LeftToRight
            self.button.setLayoutDirection(Qt.LayoutDirection.RightToLeft if is_left_to_right
                                           else Qt.LayoutDirection.LeftToRight)
            self.button.setIcon(icon(MENU_ICON))
            self.button.setIconSize(QSize(MENU_ICON_SIZE, MENU_ICON_SIZE))
            self.button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        else:
            self.button.setIcon(QIcon())
            self.button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._refresh_tooltip()

    def _refresh_tooltip(self) -> None:
        if not self.is_active:
            return
        text = (translate("TrackSource", "Sung by the synthetic voice ({credit}). Click to choose what it plays")
                .format(credit=CREDIT) if self.source == TrackSource.SUNG
                else translate("TrackSource", "Choose what this track plays: its recording, its MIDI or its lyrics "
                                              "sung by the synthetic voice"))
        set_tooltip_keeping_reset_hint(self.button, text)

    def _on_clicked(self) -> None:
        if not self.is_active:
            return
        self.show_source(self.source)
        self.menu = make_source_menu(self.button, self.source, self.offer, self.on_source, self.on_make)
        self.menu.popup(self.button.mapToGlobal(QPoint(0, self.button.height())))
