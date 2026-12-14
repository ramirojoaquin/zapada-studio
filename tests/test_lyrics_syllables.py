import pytest

from zapada.lyrics.syllables import syllabify_for_language, syllabify_token, syllabify_word


def check(word, expected):
    assert syllabify_word(word) == expected.split("-")


def test_basic_words():
    check("casa", "ca-sa")
    check("canción", "can-ción")
    check("olvida", "ol-vi-da")
    check("corazón", "co-ra-zón")


def test_consonant_clusters():
    check("abrazo", "a-bra-zo")
    check("instante", "ins-tan-te")
    check("obstáculo", "obs-tá-cu-lo")
    check("perro", "pe-rro")
    check("noche", "no-che")
    check("calle", "ca-lle")
    check("atlas", "at-las")
    check("construir", "cons-truir")


def test_diphthongs_stay_together():
    check("tiempo", "tiem-po")
    check("causa", "cau-sa")
    check("ciudad", "ciu-dad")
    check("cuidado", "cui-da-do")
    check("aire", "ai-re")


def test_hiatus_splits_vowels():
    check("poema", "po-e-ma")
    check("día", "dí-a")
    check("país", "pa-ís")
    check("maestro", "ma-es-tro")
    check("rúa", "rú-a")


def test_silent_u_and_final_y():
    check("queja", "que-ja")
    check("guerra", "gue-rra")
    check("pingüino", "pin-güi-no")
    check("hoy", "hoy")
    check("estoy", "es-toy")


def test_single_syllable_and_no_vowel():
    check("sol", "sol")
    check("y", "y")
    assert syllabify_word("xyz") == ["xyz"]


def test_text_is_preserved():
    for word in ["Talamón", "Inscripción", "Abrázame"]:
        assert "".join(syllabify_word(word)) == word


def test_punctuation_goes_to_the_edge_syllables():
    assert syllabify_token("¿Dónde,") == ["¿Dón", "de,"]
    assert syllabify_token("...") == ["..."]


@pytest.mark.parametrize("token", ["Hola", "pingüino,", "¡Oy!"])
def test_other_languages_keep_the_whole_word_as_one_syllable(token):
    assert syllabify_for_language(token, "en") == [token]


def test_spanish_uses_the_rules_for_the_language_code():
    assert syllabify_for_language("casa", "es") == ["ca", "sa"]
