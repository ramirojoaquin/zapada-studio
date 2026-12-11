"""The menu of a recorded track (right click on its lane, row or strip). It only builds the entries; what each one
does is given by the work view through `RecordedMenuActions`, and the confirmations are asked there."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QMenu, QWidget

from zapada.app.mixer.recorded_lanes import RecordedLaneInfo
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.live_text import translate
from zapada.app.ui.track_visuals import family_label, load_catalog


@dataclass(frozen=True)
class RecordedMenuActions:
    """What the entries of the menu do; each receives the term of the track (and the id of the version or the
    instrument where it applies)."""

    transcribe: Callable[[str], None]
    transcribe_lyrics: Callable[[str], None]
    set_instrument: Callable[[str, str], None]
    choose_take: Callable[[str, str], None]
    delete_take: Callable[[str, str], None]
    show_folder: Callable[[str], None]
    rename: Callable[[str], None]
    remove: Callable[[str], None]


def build_recorded_menu(info: RecordedLaneInfo, actions: RecordedMenuActions, parent: QWidget | None = None) -> QMenu:
    """The menu of the track `info`: transcribe, instrument, versions, folder, rename and remove."""
    menu = QMenu(parent)
    menu.setObjectName("RecordedTrackMenu")
    term = info.term
    transcribe = menu.addAction(translate("Recording", "Transcribe notes"))
    transcribe.setEnabled(info.file is not None)
    transcribe.triggered.connect(lambda: actions.transcribe(term))
    if info.is_voice:
        lyrics = menu.addAction(translate("Recording", "Transcribe lyrics"))
        lyrics.setEnabled(info.file is not None)
        lyrics.triggered.connect(lambda: actions.transcribe_lyrics(term))
    _add_instrument_menu(menu, info, actions)
    menu.addSeparator()
    _add_versions(menu, info, actions)
    menu.addSeparator()
    show_folder = menu.addAction(translate("Recording", "Show in folder"))
    show_folder.setEnabled(info.file is not None)
    show_folder.triggered.connect(lambda: actions.show_folder(term))
    if info.file is not None:
        location = menu.addAction(info.file.name)
        location.setEnabled(False)
    menu.addSeparator()
    rename = menu.addAction(translate("Recording", "Rename..."))
    rename.triggered.connect(lambda: actions.rename(term))
    remove = menu.addAction(translate("Recording", "Remove track..."))
    remove.triggered.connect(lambda: actions.remove(term))
    menu.aboutToHide.connect(menu.deleteLater)
    return menu


def _add_instrument_menu(menu: QMenu, info: RecordedLaneInfo, actions: RecordedMenuActions) -> None:
    submenu = menu.addMenu(translate("Recording", "Instrument"))
    group = QActionGroup(submenu)
    none = submenu.addAction(translate("Recording", "Not set"))
    _make_choice(none, group, not info.instrument, lambda: actions.set_instrument(info.term, ""))
    families: dict[str, QMenu] = {}
    entries = sorted((family_label(entry.family), instrument_name(entry.id, entry.name), entry.id)
                     for entry in load_catalog())
    for family, name, instrument_id in entries:
        if family not in families:
            families[family] = submenu.addMenu(family)
        choice = families[family].addAction(name)
        _make_choice(choice, group, instrument_id == info.instrument,
                     lambda instrument_id=instrument_id: actions.set_instrument(info.term, instrument_id))


def _make_choice(action: QAction, group: QActionGroup, is_current: bool, on_choice: Callable[[], None]) -> None:
    action.setCheckable(True)
    action.setChecked(is_current)
    group.addAction(action)
    action.triggered.connect(lambda _checked=False: on_choice())


def _add_versions(menu: QMenu, info: RecordedLaneInfo, actions: RecordedMenuActions) -> None:
    versions = menu.addMenu(translate("Recording", "Versions"))
    versions.setEnabled(bool(info.versions))
    group = QActionGroup(versions)
    for version in info.versions:
        choice = versions.addAction(version.name)
        _make_choice(choice, group, version.take_id == info.active_take,
                     lambda take_id=version.take_id: actions.choose_take(info.term, take_id))
    deletion = menu.addMenu(translate("Recording", "Delete version"))
    deletion.setEnabled(bool(info.versions))
    for version in info.versions:
        entry = deletion.addAction(version.name)
        entry.triggered.connect(lambda _checked=False, take_id=version.take_id: actions.delete_take(info.term, take_id))
