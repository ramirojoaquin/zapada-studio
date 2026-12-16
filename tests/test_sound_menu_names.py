"""The Change sound menu and the sound chip name each sound with the instrument names of the interface language."""
from PySide6.QtWidgets import QWidget

from zapada.app.i18n import install_language
from zapada.app.mixer.tracks_panel import current_sound_name, make_sound_menu
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.live_text import translate
from zapada.audio.instrument_sounds import sound_choices


def test_the_sound_menu_and_the_chip_name_each_sound_in_the_interface_language(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    choices = sound_choices("bass-4-string")
    install_language("es")
    menu = make_sound_menu(parent, choices, "ukulele", lambda _sound: None)
    names = [action.text() for action in menu.actions() if not action.isSeparator()]
    assert names == [translate("TracksPanel", "Its own sound"), *(instrument_name(choice.id) for choice in choices)]
    assert names[0] != "Its own sound"
    assert instrument_name("guitar") in names and "Guitar" not in names
    assert [action.text() for action in menu.actions() if action.isChecked()] == [instrument_name("ukulele")]
    assert current_sound_name(choices, "") == instrument_name("bass-4-string") != "4-string bass"
    assert current_sound_name(choices, "ukulele") == instrument_name("ukulele")
