"""The Change sound menu and the sound chip name each sound with the instrument names of the interface language."""
from PySide6.QtWidgets import QWidget

from zapada.app.i18n import install_language
from zapada.app.mixer.tracks_panel import current_sound_name, make_sound_menu
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.live_text import translate
from zapada.app.ui.track_visuals import family_label
from zapada.audio.instrument_sounds import sound_choices


def test_the_sound_menu_and_the_chip_name_each_sound_in_the_interface_language(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    choices = sound_choices("bass-4-string")
    install_language("es")
    menu = make_sound_menu(parent, choices, "ukulele", lambda _sound: None)
    names = [action.text() for action in menu.actions() if not action.isSeparator() and action.menu() is None]
    own = [instrument_name(choice.id) for choice in choices if choice.is_of_own_family]
    assert names == [translate("TracksPanel", "Its own sound"), *own]
    assert names[0] != "Its own sound"
    assert instrument_name("guitar") in names and "Guitar" not in names
    assert [action.text() for action in menu.actions() if action.isChecked()] == [instrument_name("ukulele")]
    submenus = {action.menu().objectName(): action for action in menu.actions() if action.menu() is not None}
    assert list(submenus) == [f"TrackSoundMenu-{family}" for family in ("keyboard", "bowed", "woodwind", "brass",
                                                                         "harmonica", "percussion", "voice")]
    assert submenus["TrackSoundMenu-keyboard"].text() == family_label("keyboard")
    keyboard = [action.text() for action in submenus["TrackSoundMenu-keyboard"].menu().actions()]
    assert instrument_name("piano") in keyboard
    assert current_sound_name(choices, "") == instrument_name("bass-4-string") != "4-string bass"
    assert current_sound_name(choices, "ukulele") == instrument_name("ukulele")
