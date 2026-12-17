"""The names that come from the data (catalog, curation heads, tunings, doubts) all have their English name and their
finished Spanish translation, which is the name saved in the data."""
from __future__ import annotations

import pytest

from zapada.app.i18n import install_language
from zapada.app.ui import data_names
from zapada.audio.track_tree import NameKind, NodeName
from zapada.instruments.catalog import load_catalog
from zapada.separation.curated_tracks import CuratedUnit
from zapada.separation.curation import AMBIGUOUS, TAXONOMY, DoubtQuestion


@pytest.fixture(autouse=True)
def language(qapp):
    install_language("en")
    yield
    install_language("en")


def translate(source: str) -> str:
    return data_names.QCoreApplication.translate(data_names.CONTEXT, source)


def test_each_catalog_profile_has_an_english_name_and_its_translation_is_the_stored_name():
    instruments = load_catalog().instruments
    assert instruments
    ids = {item.id for item in instruments}
    missing = sorted(ids - set(data_names.INSTRUMENT_NAMES))
    assert not missing, f"entries without an English name in data_names.INSTRUMENT_NAMES: {missing}"
    assert not set(data_names.INSTRUMENT_NAMES) - ids, "ids that are no longer in the catalog"
    for item in instruments:
        assert data_names.instrument_name(item.id, item.name) == data_names.INSTRUMENT_NAMES[item.id]
    install_language("es")
    names = {item.id: data_names.instrument_name(item.id, item.name) for item in instruments}
    assert names["organ"] == "Órgano" and names["cello"] == "Violonchelo" and names["guitar"] == "Guitarra"
    assert all(names.values())


def test_each_curation_head_has_an_english_name_and_its_translation_is_the_stored_name():
    assert set(data_names.HEAD_NAMES) == set(TAXONOMY)
    assert all(data_names.head_name(head).isascii() for head in TAXONOMY)
    assert data_names.head_name("wind") == "Winds" and data_names.head_name("brass") == "Brass"
    install_language("es")
    assert data_names.head_name("wind") == "Vientos" and data_names.head_name("brass") == "Metales"
    assert all(data_names.head_name(head) for head in TAXONOMY)


def test_the_bass_voice_and_the_bass_head_are_not_confused():
    """Both are called "Bajo" in Spanish: they are looked up by id, not by name."""
    install_language("es")
    assert data_names.instrument_name("bass") == "Bajo" and data_names.head_name("bass") == "Bajo"
    install_language("en")
    assert data_names.instrument_name("bass") == "Bass voice" and data_names.head_name("bass") == "Bass"


def test_each_tuning_has_an_english_name_and_a_translation():
    stored = {tuning.name for item in load_catalog().instruments for tuning in item.tunings}
    assert stored <= set(data_names.TUNING_NAMES), stored - set(data_names.TUNING_NAMES)
    assert data_names.tuning_name("Standard") == "Standard"
    install_language("es")
    assert data_names.tuning_name("Standard") == "Estándar" and data_names.tuning_name("Drop D") == "Drop D"


def test_each_doubt_and_each_candidate_have_an_english_name_and_a_translation():
    assert set(data_names.DOUBT_NAMES) == set(AMBIGUOUS) == set(data_names.DOUBT_QUESTIONS)
    candidates = {name for entry in AMBIGUOUS.values() for name in entry["candidates"]}
    assert all(data_names.candidate_name(name).isascii() for name in candidates)
    assert data_names.candidate_name("4-string bass") == "4-string bass"
    for head, entry in AMBIGUOUS.items():
        assert translate(data_names.DOUBT_NAMES[head]) == entry["name"]
        assert translate(data_names.DOUBT_QUESTIONS[head]) == entry["question"]
    install_language("es")
    assert translate(data_names.DOUBT_NAMES["accordion"]) == "Acordeón o bandoneón (dudoso)"
    assert data_names.candidate_name("4-string bass") == "Bajo de 4"
    assert all(data_names.candidate_name(name) for name in candidates)


def test_the_question_is_built_with_data_in_the_current_language():
    def unit(question):
        return CuratedUnit(key="other/x", name="x", head=question.head, family="generic", file="x.flac", parent="other",
                           level_db=-5.0, is_doubtful=True, question=question)

    ambiguous = unit(DoubtQuestion("ambiguous-head", "bass"))
    mixed = unit(DoubtQuestion("ambiguous-head", "accordion", ("organ", "harpsichord")))
    indistinguishable = unit(DoubtQuestion("indistinguishable-head", "saxophone", ("organ",)))
    stored = unit(DoubtQuestion("text", text="¿Qué es esto?"))
    install_language("en")
    assert data_names.unit_question(ambiguous) == "Is it an electric bass or a double bass?"
    assert data_names.unit_question(mixed).endswith(
        "The same sound was detected by heads of other families: Organ, Harpsichord.")
    assert data_names.unit_question(indistinguishable) == (
        "The model cannot tell saxophone from other instruments. Which one is it? "
        "The same sound was detected by heads of other families: Organ.")
    assert data_names.unit_question(stored) == "¿Qué es esto?"
    unheard = unit(DoubtQuestion("unheard-head", "keys"))
    assert data_names.unit_question(unheard) == (
        "The model does not hear keyboards here, but something else. Which instrument is it?")
    install_language("es")
    assert data_names.unit_question(unheard).startswith("El modelo no oye ")
    install_language("es")
    assert data_names.unit_question(ambiguous) == "¿Es un bajo eléctrico o un contrabajo?"
    assert data_names.unit_question(indistinguishable) == (
        "El modelo no distingue saxo de otros instrumentos. ¿Cuál es? "
        "El mismo sonido lo detectaron cabezas de otras familias: Órgano.")
    assert data_names.unit_question(mixed).endswith("cabezas de otras familias: Órgano, Clave.")


def test_the_candidates_that_are_head_names_are_translated():
    install_language("en")
    assert data_names.candidate_name("Organ") == "Organ"
    install_language("es")
    assert data_names.candidate_name("Organ") == "Órgano"


def test_every_label_and_doubt_of_the_fingering_tables_is_marked_for_translation():
    from zapada.instruments.catalog import DATA_DIRECTORY, load_fingering_table
    tables = [load_fingering_table(path.stem) for path in sorted((DATA_DIRECTORY / "fingerings").glob("*.toml"))]
    texts = {text for table in tables for fingering in table.fingerings
             for text in (fingering.label, fingering.doubt) if text}
    assert texts
    assert texts <= set(data_names.FINGERING_TEXTS), sorted(texts - set(data_names.FINGERING_TEXTS))
    assert all(data_names.fingering_text(text) == text for text in texts)
    install_language("es")
    assert data_names.fingering_text("Forked F") == "Fa de horquilla"


@pytest.mark.parametrize(
    ("language", "expected"),
    [("en", "Claves and Cowbell"), ("de", "Claves und Cowbell"), ("es", "Claves y cencerro")],
)
def test_the_second_name_of_a_percussion_pair_follows_the_capitals_of_the_language(language, expected):
    install_language(language)
    pair = NodeName(
        NameKind.PERCUSSION_PAIR,
        "",
        "",
        parts=(
            NodeName(NameKind.PERCUSSION_LANE, "claves", "Claves"),
            NodeName(NameKind.PERCUSSION_LANE, "cowbell", "Cowbell"),
        ),
    )
    assert data_names.name_text(pair) == expected


def test_an_acronym_keeps_its_capitals_as_the_second_name_of_a_pair():
    install_language("es")
    assert data_names.second_in_pair("TR 808") == "TR 808"
