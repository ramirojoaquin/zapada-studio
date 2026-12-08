"""Diálogo "About Zapada Studio": autoría, versión, licencia, garantía, donaciones y los créditos de terceros (OSS-08 a OSS-10)."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from html import escape
from importlib import metadata
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from zapada.app.dialogs.credits import SECTIONS, Credit, credits_in
from zapada.app.shortcuts import SHORTCUTS_BY_ID, translated
from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_call, bind_text

AUTHOR = "Ramiro Gómez Massetti"
PROJECT_ROOT = Path(__file__).resolve().parents[4]
ICON_PATH = PROJECT_ROOT / "assets" / "zapada.svg"
ICON_SIZE = 72
SPONSORS_URL = "https://github.com/sponsors/ramirojoaquin"
LICENSE_URL = "https://www.gnu.org/licenses/gpl-3.0.html"
# Alto mínimo de la lista de créditos: si la pantalla es baja, se achica la lista y no se pisa con el resto.
CREDITS_MINIMUM_HEIGHT = 160


def read_version() -> str:
    """Versión del paquete instalado; si la app corre desde el código fuente, la de pyproject.toml."""
    try:
        return metadata.version("zapada-studio")
    except metadata.PackageNotFoundError:
        with (PROJECT_ROOT / "pyproject.toml").open("rb") as pyproject:
            return tomllib.load(pyproject)["project"]["version"]


def translate_credit(text: str) -> str:
    return QCoreApplication.translate("Credits", text)


def link_html(url: str, text: str) -> str:
    return f'<a href="{escape(url)}">{escape(text)}</a>'


def make_link_label(html: str, tooltip: str = "") -> QLabel:
    """Etiqueta con enlaces que abren el navegador del sistema al hacer clic, en el color de acento."""
    label = QLabel(html)
    label.setOpenExternalLinks(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
    label.setToolTip(tooltip)
    palette = label.palette()
    palette.setColor(QPalette.ColorRole.Link, QColor(theme.ACCENT))
    label.setPalette(palette)
    return label


@dataclass
class CreditRow:
    """Las etiquetas de un crédito en el diálogo: nombre (con enlace si tiene), licencia y para qué se usa."""

    credit: Credit
    name_label: QLabel
    license_label: QLabel
    note_label: QLabel


class AboutDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AboutDialog")
        bind_call(self, lambda: self.setWindowTitle(translated(SHORTCUTS_BY_ID["show_about"].label)))
        self.setMinimumWidth(640)

        self.icon_label = QLabel()
        self.icon_label.setPixmap(QIcon(str(ICON_PATH)).pixmap(QSize(ICON_SIZE, ICON_SIZE)))
        self.icon_label.setFixedSize(ICON_SIZE, ICON_SIZE)
        name_label = QLabel("Zapada Studio")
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

        self.license_label = make_link_label("", LICENSE_URL)
        self.license_label.setWordWrap(True)
        bind_text(self.license_label, lambda: self.tr(
            "Zapada Studio is free software under the %1, version 3 or (at your option) any later version.").replace(
            "%1", link_html(LICENSE_URL, self.tr("GNU General Public License"))))
        self.warranty_label = QLabel()
        self.warranty_label.setObjectName("Muted")
        self.warranty_label.setWordWrap(True)
        bind_text(self.warranty_label, lambda: self.tr(
            "It comes with absolutely no warranty, to the extent permitted by law (GPL section 15). It is a personal "
            "project: there is no obligation to provide support, fixes or updates."))
        self.donate_label = make_link_label("", SPONSORS_URL)
        bind_text(self.donate_label, lambda: link_html(SPONSORS_URL, self.tr("Support Zapada Studio on GitHub Sponsors")))
        self.donate_note_label = QLabel()
        self.donate_note_label.setObjectName("Caption")
        self.donate_note_label.setWordWrap(True)
        bind_text(self.donate_note_label, lambda: self.tr(
            "Donations are voluntary and do not buy support. They help keep the project going."))

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background: {theme.BORDER.name()}; border: none;")
        credits_heading = QLabel()
        credits_heading.setObjectName("Muted")
        bind_text(credits_heading, lambda: self.tr("Built with open source software, models and data"))
        self.unconfirmed_hint_label = QLabel()
        self.unconfirmed_hint_label.setObjectName("Caption")
        self.unconfirmed_hint_label.setWordWrap(True)
        bind_text(self.unconfirmed_hint_label, lambda: self.tr(
            "Each license was checked against its official source. \"Unconfirmed\" marks what could not be checked."))

        self.credit_rows: list[CreditRow] = []
        self.section_labels: list[QLabel] = []
        self.credits_scroll = QScrollArea()
        self.credits_scroll.setObjectName("AboutCredits")
        self.credits_scroll.setWidgetResizable(True)
        self.credits_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.credits_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.credits_scroll.setMinimumHeight(CREDITS_MINIMUM_HEIGHT)
        self.credits_scroll.setStyleSheet(
            "QScrollArea#AboutCredits, QWidget#AboutCreditRows { background: transparent; border: none; }")
        self.credits_scroll.setWidget(self._build_credit_rows())

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addLayout(header)
        layout.addWidget(self.license_label)
        layout.addWidget(self.warranty_label)
        layout.addWidget(self.donate_label)
        layout.addWidget(self.donate_note_label)
        layout.addWidget(divider)
        layout.addWidget(credits_heading)
        layout.addWidget(self.unconfirmed_hint_label)
        layout.addWidget(self.credits_scroll, 1)
        layout.addWidget(buttons)

    @property
    def link_labels(self) -> list[QLabel]:
        """Los nombres de los créditos que llevan enlace."""
        return [row.name_label for row in self.credit_rows if row.credit.url]

    def _build_credit_rows(self) -> QWidget:
        rows = QWidget()
        rows.setObjectName("AboutCreditRows")
        grid = QGridLayout(rows)
        grid.setContentsMargins(0, 0, theme.SPACE_3, 0)
        grid.setHorizontalSpacing(theme.SPACE_4)
        grid.setVerticalSpacing(theme.SPACE_1)
        grid.setColumnStretch(2, 1)
        row_index = 0
        for section in SECTIONS:
            section_label = QLabel()
            section_label.setObjectName("Muted")
            bind_text(section_label, lambda section=section: translate_credit(section))
            if row_index:
                grid.setRowMinimumHeight(row_index, theme.SPACE_3)
                row_index += 1
            grid.addWidget(section_label, row_index, 0, 1, 3)
            self.section_labels.append(section_label)
            row_index += 1
            for credit in credits_in(section):
                row = self._make_credit_row(credit)
                grid.addWidget(row.name_label, row_index, 0)
                grid.addWidget(row.license_label, row_index, 1)
                grid.addWidget(row.note_label, row_index, 2)
                self.credit_rows.append(row)
                row_index += 1
        grid.setRowStretch(row_index, 1)
        return rows

    def _make_credit_row(self, credit: Credit) -> CreditRow:
        if credit.url:
            name_label = make_link_label(link_html(credit.url, credit.name), credit.url)
        else:
            name_label = QLabel(credit.name)
        license_label = QLabel()
        license_label.setObjectName("Caption")
        bind_text(license_label, lambda: self._license_text(credit))
        note_label = QLabel()
        note_label.setObjectName("Caption")
        note_label.setWordWrap(True)
        bind_text(note_label, lambda: translate_credit(credit.note) if credit.note else "")
        return CreditRow(credit, name_label, license_label, note_label)

    def _license_text(self, credit: Credit) -> str:
        license_text = translate_credit(credit.license)
        if credit.is_verified:
            return license_text
        return self.tr("%1 (unconfirmed)").replace("%1", license_text)

