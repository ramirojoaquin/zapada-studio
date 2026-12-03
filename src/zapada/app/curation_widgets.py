"""Lo que suma la curación de Otros al panel Pistas, debajo de las filas: las preguntas de las unidades dudosas
(MEGA-10) y, plegadas al final, las descartadas con su motivo y el botón para recuperarlas (MEGA-13, MEGA-14).

Las preguntas, los candidatos, los nombres y los motivos son datos de la curación (curation.json, en castellano, como
los nombres del catálogo de instrumentos); los textos propios de la interfaz pasan por tr()."""
from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from zapada.app import theme
from zapada.app.controls import ElidedLabel, IconButton
from zapada.app.data_names import candidate_name, discarded_name, unit_name, unit_question
from zapada.app.icons import icon
from zapada.app.live_text import bind_call, bind_text
from zapada.app.panels import make_button
from zapada.curated_tracks import REMOVED_KIND, CuratedTracks, CuratedUnit, DiscardedHead

# Tipos de descarte de la curación (docs/formats.md) y el que deja el usuario al sacar una unidad.
DISCARD_KINDS = {
    "empty": QT_TRANSLATE_NOOP("Curation", "Almost silent"),
    "leak": QT_TRANSLATE_NOOP("Curation", "Leak from another"),
    "redundant": QT_TRANSLATE_NOOP("Curation", "Same as another"),
    "minor": QT_TRANSLATE_NOOP("Curation", "Too little"),
    REMOVED_KIND: QT_TRANSLATE_NOOP("Curation", "You removed it"),
}


def discard_kind_label(kind: str) -> str:
    return QCoreApplication.translate("Curation", DISCARD_KINDS.get(kind, kind))


class QuestionCard(QFrame):
    """Una unidad dudosa: su nombre, la pregunta de la curación y un botón por candidato."""

    answered = Signal(str, str)

    def __init__(self, unit: CuratedUnit, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.unit = unit
        self.setObjectName("QuestionCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.title_label = QLabel()
        bind_text(self.title_label, lambda: unit_name(unit))
        self.title_label.setObjectName("TrackName")
        self.question_label = QLabel()
        bind_text(self.question_label, lambda: unit_question(unit))
        self.question_label.setObjectName("TrackDetail")
        self.question_label.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, theme.SPACE_2, theme.SPACE_2, theme.SPACE_2)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.title_label)
        layout.addWidget(self.question_label)
        self.buttons: dict[str, QPushButton] = {}
        for candidate in unit.candidates:
            button = make_button(lambda name=candidate: candidate_name(name),
                                 lambda name=candidate: self.tr("It is {name}").format(name=candidate_name(name)))
            button.setProperty("size", "small")
            button.clicked.connect(lambda _checked=False, name=candidate: self.answered.emit(self.unit.key, name))
            layout.addWidget(button)
            self.buttons[candidate] = button


class DiscardedRow(QFrame):
    """Una descartada: nombre, tipo y motivo (el motivo entero en el tooltip) y Recuperar si guardó audio."""

    recover_requested = Signal(str)

    def __init__(self, head: DiscardedHead, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.head = head
        self.setObjectName("DiscardedRow")
        self.name_label = ElidedLabel(discarded_name(head))
        self.name_label.setObjectName("TrackName")
        self.detail_label = ElidedLabel()
        self.detail_label.setObjectName("TrackDetail")
        self.recover_button = make_button(lambda: self.tr("Recover"), self._recover_tooltip)
        self.recover_button.setProperty("size", "small")
        self.recover_button.setEnabled(head.is_recoverable)
        self.recover_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(0)
        texts.addWidget(self.name_label)
        texts.addWidget(self.detail_label)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, 2, theme.SPACE_1, 2)
        layout.setSpacing(theme.SPACE_1)
        layout.addLayout(texts, 1)
        layout.addWidget(self.recover_button)
        self.recover_button.clicked.connect(lambda: self.recover_requested.emit(self.head.key))
        bind_call(self, self._retranslate)

    def _detail(self) -> str:
        """El tipo traducido y su nivel; el motivo de la curación (en el idioma en que la escribió) va al tooltip."""
        if self.head.kind == REMOVED_KIND:
            return self.tr("You removed it: it sounds inside Other")
        return self.tr("{kind}, {level} dB").format(kind=discard_kind_label(self.head.kind),
                                                    level=f"{self.head.level_db:.1f}")

    def _recover_tooltip(self) -> str:
        if self.head.is_recoverable:
            return self.tr("Bring it back as a track of its own inside Other")
        return self.tr("Its audio was not kept (more than 30 dB below Other): it cannot be recovered")

    def _retranslate(self) -> None:
        detail = self._detail()
        name = discarded_name(self.head)
        tooltip = "\n".join(text for text in (name, detail, self.head.reason) if text)
        self.name_label.setText(name)
        self.detail_label.setText(detail)
        self.name_label.setToolTip(tooltip)
        self.detail_label.setToolTip(tooltip)


class CurationSection(QWidget):
    """Preguntas y descartadas de la curación de Otros. Pide lo que el usuario decide; el panel lo pasa al reproductor
    y la sección se rearma con la curación nueva (`set_curation`)."""

    answer_requested = Signal(str, str)
    recover_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.cards: dict[str, QuestionCard] = {}
        self.discarded_rows: dict[str, DiscardedRow] = {}
        self._curation: CuratedTracks | None = None
        self.questions_title = QLabel()
        self.questions_title.setObjectName("SectionTitle")
        self.questions_widget = QWidget()
        self.questions_layout = QVBoxLayout(self.questions_widget)
        self.questions_layout.setContentsMargins(0, 0, 0, 0)
        self.questions_layout.setSpacing(theme.SPACE_1)
        self.discarded_toggle = IconButton("", self._discarded_tooltip, is_checkable=True, size=26)
        self.discarded_toggle.setObjectName("DiscardedToggle")
        self.discarded_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.discarded_toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.discarded_toggle.setMinimumWidth(0)
        self.discarded_toggle.setMaximumWidth(16777215)
        self.discarded_widget = QWidget()
        self.discarded_layout = QVBoxLayout(self.discarded_widget)
        self.discarded_layout.setContentsMargins(0, 0, 0, 0)
        self.discarded_layout.setSpacing(1)
        self.discarded_widget.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_2, 0, 0)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.questions_title)
        layout.addWidget(self.questions_widget)
        layout.addWidget(self.discarded_toggle)
        layout.addWidget(self.discarded_widget)
        self.discarded_toggle.toggled.connect(self._on_discarded_toggled)
        bind_call(self, self._retranslate)
        self.set_curation(None)

    def set_curation(self, curation: CuratedTracks | None) -> None:
        self._curation = curation
        for widget in (*self.cards.values(), *self.discarded_rows.values()):
            widget.setParent(None)
            widget.deleteLater()
        self.cards, self.discarded_rows = {}, {}
        questions = curation.questions() if curation is not None else ()
        for unit in questions:
            card = QuestionCard(unit)
            card.answered.connect(self.answer_requested)
            self.questions_layout.addWidget(card)
            self.cards[unit.key] = card
        discarded = curation.discarded if curation is not None else ()
        for head in sorted(discarded, key=lambda item: (not item.is_recoverable, -item.level_db)):
            row = DiscardedRow(head)
            row.recover_requested.connect(self.recover_requested)
            self.discarded_layout.addWidget(row)
            self.discarded_rows[head.key] = row
        self.questions_title.setVisible(bool(questions))
        self.questions_widget.setVisible(bool(questions))
        self.discarded_toggle.setVisible(bool(discarded))
        self.setVisible(curation is not None)
        self._retranslate()

    def is_discarded_open(self) -> bool:
        return self.discarded_toggle.isChecked()

    def _on_discarded_toggled(self, is_open: bool) -> None:
        self.discarded_widget.setVisible(is_open)
        self._refresh_toggle_icon()

    def _refresh_toggle_icon(self) -> None:
        name = "ph.caret-down" if self.discarded_toggle.isChecked() else "ph.caret-right"
        self.discarded_toggle.setIcon(icon(name, theme.TEXT_MUTED, theme.TEXT, theme.TEXT))

    def _discarded_tooltip(self) -> str:
        return self.tr("What the separation found in Other but did not keep as a track, and why")

    def _retranslate(self) -> None:
        count = len(self.cards)
        self.questions_title.setText(self.tr("QUESTIONS ({count})").format(count=count))
        discarded = len(self.discarded_rows)
        self.discarded_toggle.setText(self.tr("Discarded ({count})").format(count=discarded))
        self._refresh_toggle_icon()
