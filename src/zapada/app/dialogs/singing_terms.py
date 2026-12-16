"""The terms of the CHiAKi voice, shown before OpenUtau-Chiaki is downloaded the first time: its terms say that
downloading or using the voice accepts them (docs/licenses.md). Accepting is remembered with the date of the terms,
so newer terms are shown again."""
from __future__ import annotations

import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget

from zapada.app.settings import AppSettings
from zapada.app.ui.live_text import translate
from zapada.errors import CodedError
from zapada.runtime import addons
from zapada.singing.availability import CREDIT

TERMS_URL = "https://chiaki.ch/en/character/chiaki#terms"
BYTES_PER_MEGABYTE = 1_000_000


INSTALL_ADDON_STAGE = "install-addon"


def install_voice_arguments() -> list[str]:
    """The command that installs OpenUtau-Chiaki with the voice, once its terms were accepted."""
    return [INSTALL_ADDON_STAGE, addons.OPENUTAU, addons.ACCEPT_TERMS_ARGUMENT]


def is_voice_install_queued(jobs) -> bool:
    """Some active job of the queue already installs the voice."""
    return any(job.is_active and job.stage == INSTALL_ADDON_STAGE and addons.OPENUTAU in job.arguments for job in jobs)


def is_singing_terms_accepted(settings: AppSettings) -> bool:
    return settings.accepted_singing_terms == addons.TERMS_DATES[addons.OPENUTAU]


def terms_text() -> str:
    """The summary of the terms with the link to the full ones, as rich text."""
    try:
        size = round(addons.package_for(addons.OPENUTAU).file.size / BYTES_PER_MEGABYTE)
    except CodedError:
        size = 0
    points = [
        translate("SingingTerms", "You can use what it sings in your own works, also commercial ones, crediting "
                                  "\"{credit}\".").format(credit=CREDIT),
        translate("SingingTerms", "The voice cannot be shared or sold by itself, and its files cannot be changed or "
                                  "used to train other models."),
        translate("SingingTerms", "The terms are those of its author, chiaki.ch: the Chinese version prevails."),
    ]
    intro = translate("SingingTerms", "Zapada Studio downloads OpenUtau-Chiaki with the CHiAKi voice ({size} MB) "
                                      "from its official page. By downloading or using the voice you accept its "
                                      "terms:").format(size=size)
    link = translate("SingingTerms", "Read the full terms")
    items = "".join(f"<li>{html.escape(point)}</li>" for point in points)
    return f"<p>{html.escape(intro)}</p><ul>{items}</ul><p><a href=\"{TERMS_URL}\">{html.escape(link)}</a></p>"


def confirm_singing_terms(settings: AppSettings, parent: QWidget | None = None) -> bool:
    """True if the person already accepted the current terms or accepts them now (remembered); False if not."""
    if is_singing_terms_accepted(settings):
        return True
    box = QMessageBox(QMessageBox.Icon.Question, translate("SingingTerms", "Synthetic voice"),
                      translate("SingingTerms", "Sing the lyrics with the CHiAKi voice?"),
                      QMessageBox.StandardButton.NoButton, parent)
    box.setObjectName("SingingTermsDialog")
    box.setTextFormat(Qt.TextFormat.RichText)
    box.setInformativeText(terms_text())
    box.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
    accept_button = box.addButton(translate("SingingTerms", "Accept and download"), QMessageBox.ButtonRole.AcceptRole)
    accept_button.setObjectName("SingingTermsAccept")
    accept_button.setProperty("variant", "primary")
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel_button)
    box.setEscapeButton(cancel_button)
    box.exec()
    if box.clickedButton() is not accept_button:
        return False
    settings.accepted_singing_terms = addons.TERMS_DATES[addons.OPENUTAU]
    settings.store.sync()
    return True
