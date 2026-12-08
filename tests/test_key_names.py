"""Nombres de tonalidades traducidos y su transposición."""
import pytest

from zapada.app.i18n import install_language
from zapada.app.viewers.score.key_names import KEY_LABELS, key_display_name, transpose_key
from zapada.score.harmony import ALL_KEYS, find_key


@pytest.fixture(autouse=True)
def restore_language(qapp):
    yield
    install_language("en")


def test_there_is_one_label_per_key_in_order():
    assert list(KEY_LABELS) == [key.label() for key in ALL_KEYS]


def test_spanish_names_use_latin_notes():
    install_language("es")
    assert key_display_name(find_key("E minor")) == "Mi menor"
    assert key_display_name(find_key("C# minor")) == "Do# menor"
    assert key_display_name(find_key("Bb major")) == "Sib mayor"
    assert key_display_name(find_key("Eb major")) == "Mib mayor"
    assert key_display_name(find_key("Db major")) == "Reb mayor"
    assert all("—" not in key_display_name(key) and "–" not in key_display_name(key) for key in ALL_KEYS)


def test_english_names_are_the_labels():
    install_language("en")
    assert key_display_name(find_key("E minor")) == "E minor"


def test_transpose_key():
    assert transpose_key(find_key("E minor"), 1).label() == "F minor"
    assert transpose_key(find_key("C major"), 6).label() == "F# major"
    assert transpose_key(find_key("C major"), 12).label() == "C major"
    assert transpose_key(None, 3) is None
