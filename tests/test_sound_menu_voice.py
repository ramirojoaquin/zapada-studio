"""The synthetic voice entry of the Change sound menu: its state for each thing the voice can do, and that the sound
choices are unchecked while the track sings."""
from __future__ import annotations

import pytest

from zapada.app.mixer.source_chooser import SungOffer, VoiceChoice
from zapada.app.mixer.tracks_panel import make_sound_menu

pytestmark = pytest.mark.usefixtures("english")


def voice_action(qtbot, offer: SungOffer, is_current: bool = False, chosen: list | None = None):
    menu = make_sound_menu(None, [], "", lambda sound: None,
                           VoiceChoice(offer, is_current, lambda: (chosen if chosen is not None else []).append(1)))
    qtbot.addWidget(menu)
    return menu, next(action for action in menu.actions() if action.objectName() == "sound-voice")


def test_without_a_voice_choice_the_menu_has_no_voice_entry(qtbot):
    menu = make_sound_menu(None, [], "", lambda sound: None)
    qtbot.addWidget(menu)
    assert not any(action.objectName() == "sound-voice" for action in menu.actions())


def test_the_voice_entry_is_first_and_enabled_when_ready_or_makeable(qtbot):
    for offer in (SungOffer(is_ready=True), SungOffer()):
        menu, action = voice_action(qtbot, offer)
        assert menu.actions()[0] is action and action.isEnabled() and action.toolTip()


def test_the_voice_entry_is_off_while_making_or_blocked_with_its_reason(qtbot):
    _, making = voice_action(qtbot, SungOffer(is_making=True))
    assert not making.isEnabled() and "singing the lyrics" in making.toolTip()
    _, blocked = voice_action(qtbot, SungOffer(block_reason="Transcribe the lyrics first"))
    assert not blocked.isEnabled() and blocked.toolTip() == "Transcribe the lyrics first"


def test_the_current_voice_unchecks_the_other_sounds(qtbot):
    menu, action = voice_action(qtbot, SungOffer(is_ready=True), is_current=True)
    assert action.isChecked()
    assert not any(other.isChecked() for other in menu.actions() if other is not action)
    menu, action = voice_action(qtbot, SungOffer(is_ready=True), is_current=False)
    assert not action.isChecked() and menu.actions()[2].isChecked()
