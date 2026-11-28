"""Diálogo "About PianoLab": autoría, versión y el software libre en el que se apoya la app."""
from __future__ import annotations

import tomllib
from html import escape
from importlib import metadata
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget,
)

from piano_lab.app import theme
from piano_lab.app.live_text import bind_call, bind_text
from piano_lab.app.shortcuts import SHORTCUTS_BY_ID, translated

AUTHOR = "Ramiro Gómez Massetti"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
ICON_PATH = PROJECT_ROOT / "assets" / "piano-lab.svg"
ICON_SIZE = 72

# (nombre, página oficial, licencia). Licencias verificadas en los metadatos del paquete instalado (PySide6, mpv,
# yt-dlp, NumPy, OpenCV, Transkun) o en el copyright del paquete del sistema o del motor incluido (libmpv, FFmpeg,
# FluidSynth, sfizz, Audiveris) o en la licencia que publica el autor del piano (Salamander Grand Piano).
COMPONENTS: tuple[tuple[str, str, str], ...] = (
    ("Qt / PySide6", "https://www.qt.io/qt-for-python", "LGPL-3.0 / GPL"),
    ("mpv (libmpv)", "https://mpv.io", "GPL-2.0+ / LGPL-2.1+"),
    ("yt-dlp", "https://github.com/yt-dlp/yt-dlp", "Unlicense"),
    ("FFmpeg", "https://ffmpeg.org", "LGPL-2.1+ / GPL-2.0+"),
    ("Transkun", "https://github.com/Yujia-Yan/Skipping-The-Frame-Level", "MIT"),
    ("Audiveris", "https://github.com/Audiveris/audiveris", "AGPL-3.0"),
    ("FluidSynth", "https://www.fluidsynth.org", "LGPL-2.1+"),
    ("sfizz", "https://sfz.tools/sfizz", "BSD-2-Clause"),
    ("Salamander Grand Piano V3 (Alexander Holm)", "https://archive.org/details/SalamanderGrandPianoV3", "CC-BY-3.0"),
    ("OpenCV", "https://opencv.org", "Apache-2.0"),
    ("NumPy", "https://numpy.org", "BSD-3-Clause"),
)


def read_version() -> str:
    """Versión del paquete instalado; si la app corre desde el código fuente, la de pyproject.toml."""
    try:
        return metadata.version("piano-lab")
    except metadata.PackageNotFoundError:
        with (PROJECT_ROOT / "pyproject.toml").open("rb") as pyproject:
            return tomllib.load(pyproject)["project"]["version"]


class AboutDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AboutDialog")
        bind_call(self, lambda: self.setWindowTitle(translated(SHORTCUTS_BY_ID["show_about"].label)))
        self.setMinimumWidth(460)

        self.icon_label = QLabel()
        self.icon_label.setPixmap(QIcon(str(ICON_PATH)).pixmap(QSize(ICON_SIZE, ICON_SIZE)))
        self.icon_label.setFixedSize(ICON_SIZE, ICON_SIZE)
        name_label = QLabel("PianoLab")
        name_label.setObjectName("Title")
        self.version_label = QLabel()
        self.version_label.setObjectName("Muted")
        bind_text(self.version_label, lambda: self.tr("Version %1").replace("%1", read_version()))
        self.author_label = QLabel()
        bind_text(self.author_label, lambda: self.tr("Created by %1").replace("%1", AUTHOR))
        self.copyright_label = QLabel(f"© 2026 {AUTHOR}")
        self.copyright_label.setObjectName("Caption")

        identity = QVBoxLayout()
        identity.setSpacing(theme.SPACE_1)
        identity.addStretch(1)
        for label in (name_label, self.version_label, self.author_label, self.copyright_label):
            identity.addWidget(label)
        identity.addStretch(1)
        header = QHBoxLayout()
        header.setSpacing(theme.SPACE_4)
        header.addWidget(self.icon_label)
        header.addLayout(identity, 1)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background: {theme.BORDER.name()}; border: none;")
        credits_heading = QLabel()
        credits_heading.setObjectName("Muted")
        bind_text(credits_heading, lambda: self.tr("Built with open source software"))

        credits = QGridLayout()
        credits.setHorizontalSpacing(theme.SPACE_5)
        credits.setVerticalSpacing(theme.SPACE_1)
        credits.setColumnStretch(1, 1)
        self.link_labels: list[QLabel] = []
        for row, (name, url, license_name) in enumerate(COMPONENTS):
            link = QLabel(f'<a href="{escape(url)}">{escape(name)}</a>')
            link.setOpenExternalLinks(True)
            link.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
            link.setToolTip(url)
            palette = link.palette()
            palette.setColor(QPalette.ColorRole.Link, QColor(theme.ACCENT))
            link.setPalette(palette)
            self.link_labels.append(link)
            license_label = QLabel(license_name)
            license_label.setObjectName("Caption")
            credits.addWidget(link, row, 0)
            credits.addWidget(license_label, row, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addLayout(header)
        layout.addWidget(divider)
        layout.addWidget(credits_heading)
        layout.addLayout(credits)
        layout.addSpacing(theme.SPACE_2)
        layout.addWidget(buttons)

