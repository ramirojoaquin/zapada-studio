"""The key of the Chords lane is named in the current language and rebuilt when it changes."""
import pytest

from zapada.app.i18n import install_language
from zapada.app.mixer.multitrack_view import MultitrackView
from zapada.audio.playback_clock import PlaybackClock
from zapada.score.harmony import find_key
from zapada.works.multitrack import ChordSpan


@pytest.fixture(autouse=True)
def restore_language(qapp):
    yield
    install_language("en")


def test_the_key_of_the_chords_lane_follows_the_language(qtbot):
    view = MultitrackView(PlaybackClock(60.0))
    qtbot.addWidget(view)
    view.set_chords([ChordSpan(0.0, 2.0, "Am")], find_key("A major"))
    assert view.corner_chords.detail_label.text() == "A major"
    install_language("es")
    assert view.corner_chords.detail_label.text() == "La mayor"
    install_language("en")
    assert view.corner_chords.detail_label.text() == "A major"


def test_without_a_key_the_label_stays_empty(qtbot):
    view = MultitrackView(PlaybackClock(60.0))
    qtbot.addWidget(view)
    view.set_chords([ChordSpan(0.0, 2.0, "Am")], find_key("A major"))
    view.set_chords([ChordSpan(0.0, 2.0, "Am")], None)
    install_language("es")
    assert view.corner_chords.detail_label.text() == ""
