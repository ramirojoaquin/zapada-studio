"""The track family tree with checkboxes the MIDI and score exports share. The tracks are the mixer's tree
(zapada.audio.track_tree): a family (Vocals, Drums, Other) opens with its caret to its children, and its checkbox checks
or unchecks all of them (it shows a dash while only some are checked). A track without notes cannot be checked."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.expand_caret import CARET_SIZE, ExpandCaret
from zapada.app.ui.live_text import bind_text, translate
from zapada.app.ui.track_visuals import track_label
from zapada.audio.track_tree import TrackNode, walk
from zapada.works.midi_export import MidiTracks


class FamilyCheckBox(QCheckBox):
    """A checkbox that can show a dash (some of its children checked) and, when clicked, goes to all or none."""

    def nextCheckState(self) -> None:
        self.setCheckState(Qt.CheckState.Unchecked if self.checkState() == Qt.CheckState.Checked
                           else Qt.CheckState.Checked)


class TrackChecklist(QWidget):
    """The tree of `tracks`; those with notes start checked. `changed` goes out when a check does."""

    changed = Signal()

    def __init__(self, tracks: MidiTracks, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tracks = tracks
        self.track_checks: dict[str, QCheckBox] = {}
        self.track_rows: dict[str, QWidget] = {}
        self.track_carets: dict[str, ExpandCaret] = {}
        self._is_chosen = dict.fromkeys(tracks.with_notes, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_1)
        has_families = any(node.children for node in tracks.tree)
        for node in walk(tracks.tree):
            layout.addWidget(self._track_row(node, has_families))
        self._refresh_checks()
        self._refresh_track_rows()

    def _track_row(self, node: TrackNode, has_families: bool) -> QWidget:
        """A track: its caret if it is a family, and its check; one without notes (and no child with them) is off."""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(theme.SPACE_5 * node.depth(), 0, 0, 0)
        layout.setSpacing(theme.SPACE_1)
        if node.children:
            caret = ExpandCaret(lambda: translate("TrackChecklist", "Show or hide its parts"))
            caret.toggled.connect(lambda _is_open: self._refresh_track_rows())
            self.track_carets[node.id] = caret
            layout.addWidget(caret)
        elif has_families:
            layout.addSpacing(CARET_SIZE + theme.SPACE_1)
        check = FamilyCheckBox() if node.children else QCheckBox()
        if node.children:
            check.setTristate(True)
        bind_text(check, lambda node=node: track_label(node))
        check.setEnabled(any(track in self.tracks.with_notes for track in node.ids()))
        check.clicked.connect(lambda _checked=False, node=node: self._on_clicked(node))
        self.track_checks[node.id] = check
        layout.addWidget(check, 1)
        self.track_rows[node.id] = row
        return row

    def _on_clicked(self, node: TrackNode) -> None:
        """A family check carries all its tracks with it; then the checks show what each track and family is."""
        check = self.track_checks[node.id]
        if node.children:
            is_checked = check.checkState() == Qt.CheckState.Checked
            for track in node.ids():
                if track in self.tracks.with_notes:
                    self._is_chosen[track] = is_checked
        elif node.id in self.tracks.with_notes:
            self._is_chosen[node.id] = check.isChecked()
        self._refresh_checks()
        self.changed.emit()

    def _refresh_checks(self) -> None:
        """A track shows if it is chosen; a family is checked when all the tracks with notes under it are, and shows
        a dash when only some are."""
        for node in walk(self.tracks.tree):
            check = self.track_checks[node.id]
            if not node.children:
                check.setChecked(self._is_chosen.get(node.id, False))
                continue
            states = [self._is_chosen[track] for track in node.ids() if track in self.tracks.with_notes]
            if states and all(states):
                check.setCheckState(Qt.CheckState.Checked)
            elif any(states):
                check.setCheckState(Qt.CheckState.PartiallyChecked)
            else:
                check.setCheckState(Qt.CheckState.Unchecked)

    def _refresh_track_rows(self) -> None:
        """Each child shows while all its families are open."""
        open_ids = {track for track, caret in self.track_carets.items() if caret.isChecked()}
        for node in walk(self.tracks.tree):
            self.track_rows[node.id].setHidden(not open_ids.issuperset(node.ancestors))

    def selected_tracks(self) -> tuple[str, ...]:
        """The checked tracks with notes, in the tree's order."""
        return tuple(node.id for node in walk(self.tracks.tree)
                     if self._is_chosen.get(node.id, False))
