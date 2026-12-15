"""What the curation adds to the Tracks panel, below the rows: the offers to split a track the separation found several
instruments (a group the user joined) or lines (Trumpet 1, 2) in, the questions (the doubtful units of the background
mix, and whether the drums are a drum kit or percussion) and, folded at the end, the discarded ones (SW tracks and heads
of the background mix) with their reason and the button to recover them, next to the sensitivity of the curation.

The questions, candidates, names and reasons are curation data (curation.json, in English, like the names of the
instrument catalog); the interface's own texts go through tr().
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.controls import ElidedLabel, IconButton, SegmentedControl
from zapada.app.ui.data_names import candidate_name, head_name, unit_name, unit_question
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import Text, bind_call, bind_text, bind_tooltip
from zapada.app.ui.panel_widgets import make_button
from zapada.app.ui.track_visuals import discarded_label, track_label
from zapada.audio.track_tree import TrackNode, holding_track
from zapada.separation.curated_tracks import REMOVED_KIND, CuratedTracks, CuratedUnit, DiscardedHead
from zapada.separation.curation import TAXONOMY
from zapada.separation.stem_curation import DEFAULT_SENSITIVITY, stem_of_key
from zapada.separation.track_naming import family_candidates

# Discard kinds of the curation (docs/formats.md) and the one the user leaves when removing a unit.
DISCARD_KINDS = {
    "empty": QT_TRANSLATE_NOOP("Curation", "Almost silent"),
    "leak": QT_TRANSLATE_NOOP("Curation", "Leak from another"),
    "redundant": QT_TRANSLATE_NOOP("Curation", "Same as another"),
    "minor": QT_TRANSLATE_NOOP("Curation", "Too little"),
    REMOVED_KIND: QT_TRANSLATE_NOOP("Curation", "You removed it"),
}


# Sensitivity of the curation (stem_curation.SENSITIVITIES), from the default thresholds to the most permissive.
SENSITIVITY_LABELS = {
    "normal": QT_TRANSLATE_NOOP("Curation", "Normal"),
    "high": QT_TRANSLATE_NOOP("Curation", "High"),
    "very-high": QT_TRANSLATE_NOOP("Curation", "Very high"),
    "highest": QT_TRANSLATE_NOOP("Curation", "Highest"),
}


def discard_kind_label(kind: str) -> str:
    return QCoreApplication.translate("Curation", DISCARD_KINDS.get(kind, kind))


@dataclass(frozen=True)
class SplitOffer:
    """A track that sounds as one but holds several instruments (a family) or lines of the same instrument (a section),
    with its name and how many there are. Splitting it saves the decision `split` on `key`."""

    key: str
    name: Text
    count: int
    is_lines: bool


class SplitCard(QFrame):
    """The offer to split a track: its name, what the separation found in it and Split into instruments (or lines)."""

    split_requested = Signal(str)

    def __init__(self, offer: SplitOffer, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.offer = offer
        self.setObjectName("QuestionCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.title_label = QLabel()
        bind_text(self.title_label, offer.name)
        self.title_label.setObjectName("TrackName")
        self.detail_label = QLabel()
        bind_text(self.detail_label, self._detail)
        self.detail_label.setObjectName("TrackDetail")
        self.detail_label.setWordWrap(True)
        self.split_button = make_button(self._button_text, self._button_tooltip, "ph.git-fork")
        self.split_button.setProperty("size", "small")
        self.split_button.clicked.connect(lambda: self.split_requested.emit(self.offer.key))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, theme.SPACE_2, theme.SPACE_2, theme.SPACE_2)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.title_label)
        layout.addWidget(self.detail_label)
        layout.addWidget(self.split_button)

    def _detail(self) -> str:
        if self.offer.is_lines:
            return self.tr("The separation found %n lines of this instrument in it. It sounds as one track.", None,
                           self.offer.count)
        return self.tr("The separation found %n instruments in it. It sounds as one track.", None, self.offer.count)

    def _button_text(self) -> str:
        return self.tr("Split into lines") if self.offer.is_lines else self.tr("Split into instruments")

    def _button_tooltip(self) -> str:
        if self.offer.is_lines:
            return self.tr("Each line becomes a track of its own, with its volume and its notes. Its menu joins them "
                           "again.")
        return self.tr("Each instrument becomes a track of its own, with its volume, its lane and its notes (they are "
                       "transcribed now). Its menu joins them again.")


class QuestionCard(QFrame):
    """A doubtful unit: its name, the curation question and one button per candidate."""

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


class SplitQuestionCard(QFrame):
    """The one question per work of the "Ask once" mode: the groups the rule would split into their instruments.
    Yes splits all of them, No keeps them together; either way each stays open to Join and Split."""

    answered = Signal(bool)

    def __init__(self, units: tuple[CuratedUnit, ...], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.units = units
        self.setObjectName("QuestionCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.title_label = QLabel()
        bind_text(self.title_label, lambda: self.tr("Split the groups into their instruments?"))
        self.title_label.setObjectName("TrackName")
        self.question_label = QLabel()
        bind_text(self.question_label, lambda: self.tr("Groups that sound like several instruments: {names}.").format(
            names=", ".join(unit_name(unit) for unit in units)))
        self.question_label.setObjectName("TrackDetail")
        self.question_label.setWordWrap(True)
        self.yes_button = make_button(lambda: self.tr("Yes, split them"), lambda: self.tr(
            "Each instrument becomes a track of its own and is transcribed now. You can join any group later."))
        self.no_button = make_button(lambda: self.tr("No, keep them together"), lambda: self.tr(
            "Each group stays one track. You can split any group later."))
        answers = QHBoxLayout()
        answers.setContentsMargins(0, 0, 0, 0)
        answers.setSpacing(theme.SPACE_1)
        for button in (self.yes_button, self.no_button):
            button.setProperty("size", "small")
            answers.addWidget(button)
        answers.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, theme.SPACE_2, theme.SPACE_2, theme.SPACE_2)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.title_label)
        layout.addWidget(self.question_label)
        layout.addLayout(answers)
        self.yes_button.clicked.connect(lambda: self.answered.emit(True))
        self.no_button.clicked.connect(lambda: self.answered.emit(False))


class SuggestionCard(QFrame):
    """A track that sounds like another instrument than its name says (Winds that sound like a saxophone, a Clarinet
    that sounds like a saxophone): Yes names it so, No keeps its name and Choose another lists the instruments of the
    family that holds both. Nothing is renamed without the answer."""

    answered = Signal(str, str)
    declined = Signal(str)

    def __init__(self, unit: CuratedUnit, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        if unit.suggestion is None:
            raise ValueError(f"{unit.key} has no suggestion")
        self.unit = unit
        self.suggested_head = unit.suggestion.head
        self.setObjectName("QuestionCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.title_label = QLabel()
        bind_text(self.title_label, lambda: unit_name(unit))
        self.title_label.setObjectName("TrackName")
        self.question_label = QLabel()
        bind_text(self.question_label, self._question)
        self.question_label.setObjectName("TrackDetail")
        self.question_label.setWordWrap(True)
        self.yes_button = make_button(lambda: self.tr("Yes"), self._yes_tooltip)
        self.no_button = make_button(lambda: self.tr("No"), self._no_tooltip)
        self.other_button = make_button(lambda: self.tr("Choose another"), self._other_tooltip)
        for button in (self.yes_button, self.no_button, self.other_button):
            button.setProperty("size", "small")
        answers = QHBoxLayout()
        answers.setContentsMargins(0, 0, 0, 0)
        answers.setSpacing(theme.SPACE_1)
        for button in (self.yes_button, self.no_button, self.other_button):
            answers.addWidget(button)
        answers.addStretch(1)
        self.other_widget = QWidget()
        other_layout = QVBoxLayout(self.other_widget)
        other_layout.setContentsMargins(0, 0, 0, 0)
        other_layout.setSpacing(theme.SPACE_1)
        self.other_buttons: dict[str, QPushButton] = {}
        for head in family_candidates(unit.head, unit.suggestion.head):
            button = make_button(lambda head=head: head_name(head),
                                 lambda head=head: self.tr("It is {name}").format(name=head_name(head)))
            button.setProperty("size", "small")
            button.clicked.connect(lambda _checked=False, head=head: self._answer(head))
            other_layout.addWidget(button)
            self.other_buttons[head] = button
        self.other_widget.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, theme.SPACE_2, theme.SPACE_2, theme.SPACE_2)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.title_label)
        layout.addWidget(self.question_label)
        layout.addLayout(answers)
        layout.addWidget(self.other_widget)
        self.yes_button.clicked.connect(lambda: self._answer(self.suggested_head))
        self.no_button.clicked.connect(lambda: self.declined.emit(self.unit.key))
        self.other_button.clicked.connect(lambda: self.other_widget.setVisible(not self.other_widget.isVisible()))

    def _answer(self, head: str) -> None:
        self.answered.emit(self.unit.key, TAXONOMY[head].name)

    def _question(self) -> str:
        return self.tr("It sounds like: {name}. Name this track {name}?").format(name=head_name(self.suggested_head))

    def _yes_tooltip(self) -> str:
        return self.tr("Name the track {name}: it gets its sheet and its viewer").format(
            name=head_name(self.suggested_head))

    def _no_tooltip(self) -> str:
        return self.tr("Keep the current name")

    def _other_tooltip(self) -> str:
        return self.tr("Pick the instrument yourself from the family")


class DiscardedRow(QFrame):
    """A discarded unit: name, kind and reason (the whole reason in the tooltip) and Recover if it kept audio."""

    recover_requested = Signal(str)

    def __init__(self, head: DiscardedHead, holder: TrackNode | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.head = head
        # The track whose sound holds a removed unit (`track_tree.holding_track`); None for the background mix.
        self.holder = holder
        self.setObjectName("DiscardedRow")
        self.name_label = ElidedLabel(discarded_label(head))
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
        """The translated kind and its level; the curation reason (in the language it was written in) goes to the
        tooltip."""
        if self.head.kind == REMOVED_KIND and self.holder is not None:
            return self.tr("You removed it: it sounds in {track}").format(track=track_label(self.holder))
        if self.head.kind == REMOVED_KIND:
            return self.tr("You removed it: it sounds in the background mix")
        return self.tr("{kind}, {level} dB").format(kind=discard_kind_label(self.head.kind),
                                                    level=f"{self.head.level_db:.1f}")

    def _recover_tooltip(self) -> str:
        if stem_of_key(self.head.key) is not None:
            return self.tr("Bring it back as a track of the mixer")
        if self.head.is_recoverable:
            return self.tr("Bring it back as a track of its own")
        return self.tr("Its audio was not kept (more than 30 dB below the background mix): it cannot be recovered")

    def _retranslate(self) -> None:
        detail = self._detail()
        name = discarded_label(self.head)
        tooltip = "\n".join(text for text in (name, detail, self.head.reason) if text)
        self.name_label.setText(name)
        self.detail_label.setText(detail)
        self.name_label.setToolTip(tooltip)
        self.detail_label.setToolTip(tooltip)


class CurationSection(QWidget):
    """Questions, discarded units and sensitivity of the curation. It asks for what the user decides; the panel passes
    it to the player and the section is rebuilt with the new curation (`set_curation`)."""

    answer_requested = Signal(str, str)
    decline_requested = Signal(str)
    split_requested = Signal(str)
    split_question_answered = Signal(bool)
    recover_requested = Signal(str)
    sensitivity_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.cards: dict[str, QuestionCard | SuggestionCard] = {}
        self.split_question_card: SplitQuestionCard | None = None
        self.split_cards: dict[str, SplitCard] = {}
        self.discarded_rows: dict[str, DiscardedRow] = {}
        self.split_widget = QWidget()
        self.split_layout = QVBoxLayout(self.split_widget)
        self.split_layout.setContentsMargins(0, 0, 0, 0)
        self.split_layout.setSpacing(theme.SPACE_1)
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
        self.sensitivity_caption = QLabel()
        self.sensitivity_caption.setObjectName("TrackDetail")
        bind_text(self.sensitivity_caption, lambda: self.tr("Sensitivity"))
        bind_tooltip(self.sensitivity_caption, self._sensitivity_tooltip)
        self.sensitivity_control = SegmentedControl()
        for key, label in SENSITIVITY_LABELS.items():
            self.sensitivity_control.add_option(key, lambda label=label: QCoreApplication.translate("Curation", label),
                                                self._sensitivity_tooltip)
        self.sensitivity_control.set_dropdown(True)
        self.sensitivity_control.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(theme.SPACE_1)
        footer.addWidget(self.discarded_toggle, 1)
        footer.addStretch(0)
        footer.addWidget(self.sensitivity_caption)
        footer.addWidget(self.sensitivity_control)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_2, 0, 0)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.split_widget)
        layout.addWidget(self.questions_title)
        layout.addWidget(self.questions_widget)
        layout.addLayout(footer)
        layout.addWidget(self.discarded_widget)
        self.discarded_toggle.toggled.connect(self._on_discarded_toggled)
        self.sensitivity_control.selected.connect(self.sensitivity_requested)
        bind_call(self, self._retranslate)
        self.set_curation(None)

    def question_keys(self) -> frozenset[str]:
        """What is asked now: the units with a question card, and the split question (by its families)."""
        split = self.split_question_card
        families = frozenset(unit.key for unit in split.units) if split is not None else frozenset()
        return frozenset(self.cards) | families

    def first_question_card(self) -> QWidget | None:
        """The card on top of the questions: the split question, or else the first unit asked."""
        if self.split_question_card is not None:
            return self.split_question_card
        return next(iter(self.cards.values()), None)

    def set_curation(self, curation: CuratedTracks | None, offers: tuple[SplitOffer, ...] = (),
                     tree: tuple[TrackNode, ...] = ()) -> None:
        """The curation of the open work and the tracks that can be split (`offers`, only with a curation, which keeps
        the decision). `tree` names the track a removed unit still sounds in."""
        old_cards = (*self.cards.values(), *self.split_cards.values(), *self.discarded_rows.values())
        for widget in (*old_cards, *([self.split_question_card] if self.split_question_card is not None else [])):
            widget.setParent(None)
            widget.deleteLater()
        self.cards, self.split_cards, self.discarded_rows = {}, {}, {}
        self.split_question_card = None
        for offer in offers if curation is not None else ():
            split_card = SplitCard(offer)
            split_card.split_requested.connect(self.split_requested)
            self.split_layout.addWidget(split_card)
            self.split_cards[offer.key] = split_card
        self.split_widget.setVisible(bool(self.split_cards))
        questions = curation.questions() if curation is not None else ()
        split_question = curation.split_question() if curation is not None else ()
        if split_question:
            self.split_question_card = SplitQuestionCard(split_question)
            self.split_question_card.answered.connect(self.split_question_answered)
            self.questions_layout.addWidget(self.split_question_card)
        for unit in questions:
            if unit.suggestion is not None:
                card = SuggestionCard(unit)
                card.declined.connect(self.decline_requested)
            else:
                card = QuestionCard(unit)
            card.answered.connect(self.answer_requested)
            self.questions_layout.addWidget(card)
            self.cards[unit.key] = card
        discarded = curation.discarded if curation is not None else ()
        for head in sorted(discarded, key=lambda item: (not item.is_recoverable, -item.level_db)):
            row = DiscardedRow(head, holding_track(tree, head))
            row.recover_requested.connect(self.recover_requested)
            self.discarded_layout.addWidget(row)
            self.discarded_rows[head.key] = row
        has_questions = bool(questions) or bool(split_question)
        self.questions_title.setVisible(has_questions)
        self.questions_widget.setVisible(has_questions)
        self.discarded_toggle.setVisible(bool(discarded))
        has_sensitivity = curation is not None
        self.sensitivity_control.set_current(curation.sensitivity if has_sensitivity else DEFAULT_SENSITIVITY)
        self.sensitivity_caption.setVisible(has_sensitivity)
        self.sensitivity_control.setVisible(has_sensitivity)
        self.setVisible(curation is not None)
        self._retranslate()

    def set_sensitivity_busy(self, is_busy: bool) -> None:
        """While the work is curated again at another sensitivity the control waits (a few seconds)."""
        self.sensitivity_control.setEnabled(not is_busy)

    def _sensitivity_tooltip(self) -> str:
        return self.tr("How faint a separated track or instrument can be and still be kept. Higher keeps more (and "
                       "more leaks from other instruments); it sorts the tracks again in seconds, without separating "
                       "again, and keeps what you recovered or removed")

    def _on_discarded_toggled(self, is_open: bool) -> None:
        self.discarded_widget.setVisible(is_open)
        self._refresh_toggle_icon()

    def _refresh_toggle_icon(self) -> None:
        name = "ph.caret-down" if self.discarded_toggle.isChecked() else "ph.caret-right"
        self.discarded_toggle.setIcon(icon(name, theme.TEXT_MUTED, theme.TEXT, theme.TEXT))

    def _discarded_tooltip(self) -> str:
        return self.tr("What the separation found but did not keep as a track (almost silent or a leak), and why")

    def _retranslate(self) -> None:
        count = len(self.cards) + (self.split_question_card is not None)
        self.questions_title.setText(self.tr("QUESTIONS ({count})").format(count=count))
        discarded = len(self.discarded_rows)
        self.discarded_toggle.setText(self.tr("Discarded ({count})").format(count=discarded))
        self._refresh_toggle_icon()
