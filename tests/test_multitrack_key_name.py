"""La tonalidad del carril Acordes se nombra en el idioma vigente y se rehace al cambiarlo."""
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


def test_la_tonalidad_del_carril_acordes_sigue_al_idioma(qtbot):
    view = MultitrackView(PlaybackClock(60.0))
    qtbot.addWidget(view)
    view.set_chords([ChordSpan(0.0, 2.0, "Am")], find_key("A major"))
    assert view.corner_chords.detail_label.text() == "A major"
    install_language("es")
    assert view.corner_chords.detail_label.text() == "La mayor"
    install_language("en")
    assert view.corner_chords.detail_label.text() == "A major"


def test_sin_tonalidad_la_etiqueta_queda_vacia(qtbot):
    view = MultitrackView(PlaybackClock(60.0))
    qtbot.addWidget(view)
    view.set_chords([ChordSpan(0.0, 2.0, "Am")], find_key("A major"))
    view.set_chords([ChordSpan(0.0, 2.0, "Am")], None)
    install_language("es")
    assert view.corner_chords.detail_label.text() == ""
