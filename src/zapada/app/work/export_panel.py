"""The Export page of the sidebar: everything that leaves the open work as a file, one full-width button each (video,
audio, MIDI, score, chord sheet and work package). It only emits requests: the work view handles them."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QMenu, QWidget

from zapada.app.ui.panel_widgets import SwitchRow, make_button, make_caption, panel_layout
from zapada.app.work.score_actions import ScoreFormat


class ExportPanel(QWidget):
    export_video_requested = Signal()
    export_audio_requested = Signal()
    export_midi_requested = Signal()
    # The extension of the score format chosen in the menu (a ScoreFormat value).
    export_score_requested = Signal(str)
    chord_sheet_requested = Signal()
    export_package_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.export_video_button = make_button(
            lambda: self.tr("Video..."),
            lambda: self.tr("Makes an MP4 video with the viewers and the current mix, speed and transposition, "
                            "for example a karaoke without your instrument"), "ph.film-strip")
        self.export_audio_button = make_button(
            lambda: self.tr("Audio..."),
            lambda: self.tr("Saves the current mix and/or separated tracks as WAV, FLAC or MP3 files, with the "
                            "current speed and transposition"), "ph.speaker-high")
        self.export_midi_button = make_button(
            lambda: self.tr("MIDI..."),
            lambda: self.tr("One MIDI file with a track per part that has notes, plus the tempo and the markers"),
            "ph.music-notes")
        self.export_score_button = make_button(
            lambda: self.tr("Score"),
            lambda: self.tr("The score of all the parts as a PDF or as MusicXML; it is made first if the work "
                            "has none yet"), "ph.file-text")
        self.score_menu = QMenu(self.export_score_button)
        self.score_menu.setToolTipsVisible(True)
        self.score_actions = {}
        for score_format, label in ((ScoreFormat.PDF, "PDF"), (ScoreFormat.MUSICXML, "MusicXML")):
            action = self.score_menu.addAction(label)
            action.triggered.connect(lambda _checked=False, extension=score_format.value:
                                     self.export_score_requested.emit(extension))
            self.score_actions[score_format] = action
        self.export_score_button.setMenu(self.score_menu)
        self.chord_sheet_button = make_button(
            lambda: self.tr("Chord sheet..."),
            lambda: self.tr("The chords and the lyrics on a page to read, print or export  (Ctrl+Shift+C)"),
            "ph.file-text")
        self.export_package_button = make_button(
            lambda: self.tr("Work package..."),
            lambda: self.tr("A .zapada file with the mixer, loops, markers, annotations, notes, lyrics, chords and "
                            "structure, to open this work in another Zapada Studio"), "ph.package")
        self.include_audio_check = SwitchRow(
            lambda: self.tr("Include the audio"),
            lambda: self.tr("Includes the audio and the stems in the package. Without them the package is small and "
                            "Zapada Studio downloads the audio again from its link when importing"))
        self.include_audio_check.setChecked(True)
        layout = panel_layout(self)
        layout.addWidget(make_caption(lambda: self.tr("EXPORT"), "SectionTitle"))
        for button in (self.export_video_button, self.export_audio_button, self.export_midi_button,
                       self.export_score_button, self.chord_sheet_button, self.export_package_button):
            layout.addWidget(button)
        layout.addWidget(self.include_audio_check)
        layout.addStretch(1)
        self.export_video_button.clicked.connect(self.export_video_requested)
        self.export_audio_button.clicked.connect(self.export_audio_requested)
        self.export_midi_button.clicked.connect(self.export_midi_requested)
        self.chord_sheet_button.clicked.connect(self.chord_sheet_requested)
        self.export_package_button.clicked.connect(self.export_package_requested)

    def is_audio_included(self) -> bool:
        return self.include_audio_check.isChecked()
