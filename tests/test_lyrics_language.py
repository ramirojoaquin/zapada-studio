import pytest

from zapada.lyrics.language import pick_language


def test_the_language_with_the_highest_sum_wins():
    windows = [{"en": 0.31, "es": 0.20}, {"es": 0.87, "en": 0.05}, {"es": 0.74, "en": 0.10}]
    language, confidence = pick_language(windows)
    assert language == "es"
    assert confidence == round((0.20 + 0.87 + 0.74) / 3, 3)


def test_one_instrumental_window_does_not_decide_alone():
    windows = [{"en": 0.31, "es": 0.30}] + [{"es": 0.7, "en": 0.2}] * 7
    assert pick_language(windows)[0] == "es"


def test_a_single_window_keeps_its_own_probability():
    assert pick_language([{"fr": 0.9, "es": 0.05}]) == ("fr", 0.9)


def test_no_window_is_an_error():
    with pytest.raises(ValueError):
        pick_language([])
