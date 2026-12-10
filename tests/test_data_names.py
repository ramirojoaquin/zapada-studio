"""Los nombres que vienen de los datos (catálogo, cabezas de la curación, afinaciones, dudas) tienen todos su nombre en
inglés y su traducción terminada al español, que es el nombre guardado en los datos."""
from __future__ import annotations

import pytest

from zapada.app.i18n import install_language
from zapada.app.ui import data_names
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


def test_cada_ficha_del_catalogo_tiene_nombre_en_ingles_y_su_traduccion_es_el_nombre_guardado():
    instruments = load_catalog().instruments
    assert instruments
    ids = {item.id for item in instruments}
    missing = sorted(ids - set(data_names.INSTRUMENT_NAMES))
    assert not missing, f"fichas sin nombre en inglés en data_names.INSTRUMENT_NAMES: {missing}"
    assert not set(data_names.INSTRUMENT_NAMES) - ids, "ids que ya no están en el catálogo"
    for item in instruments:
        assert data_names.instrument_name(item.id, item.name) == data_names.INSTRUMENT_NAMES[item.id]
    install_language("es")
    names = [data_names.instrument_name(item.id, item.name) for item in instruments]
    assert names == [item.name for item in instruments]


def test_cada_cabeza_de_la_curacion_tiene_nombre_en_ingles_y_su_traduccion_es_el_nombre_guardado():
    assert set(data_names.HEAD_NAMES) == set(TAXONOMY)
    assert all(data_names.head_name(head).isascii() for head in TAXONOMY)
    assert data_names.head_name("wind") == "Winds" and data_names.head_name("brass") == "Brass"
    install_language("es")
    names = {head: data_names.head_name(head) for head in TAXONOMY}
    assert names == {head: entry.name for head, entry in TAXONOMY.items()}


def test_la_voz_bajo_y_la_cabeza_bajo_no_se_confunden():
    """Las dos se llaman "Bajo" en español: se buscan por id, no por nombre."""
    install_language("es")
    assert data_names.instrument_name("bass", "Bajo") == "Bajo" and data_names.head_name("bass") == "Bajo"
    install_language("en")
    assert data_names.instrument_name("bass", "Bajo") != "Bajo" and data_names.head_name("bass") != "Bajo"


def test_cada_afinacion_tiene_nombre_en_ingles_y_traduccion():
    stored = {tuning.name for item in load_catalog().instruments for tuning in item.tunings}
    assert stored <= set(data_names.TUNING_NAMES), stored - set(data_names.TUNING_NAMES)
    assert data_names.tuning_name("Estándar") == "Standard"
    install_language("es")
    assert all(data_names.tuning_name(name) == name for name in stored)


def test_cada_duda_y_cada_candidato_tienen_nombre_en_ingles_y_traduccion():
    assert set(data_names.DOUBT_NAMES) == set(AMBIGUOUS) == set(data_names.DOUBT_QUESTIONS)
    candidates = {name for entry in AMBIGUOUS.values() for name in entry["candidates"]}
    assert all(data_names.candidate_name(name).isascii() for name in candidates)
    assert data_names.candidate_name("Bajo de 4") != "Bajo de 4"
    install_language("es")
    for head, entry in AMBIGUOUS.items():
        assert translate(data_names.DOUBT_NAMES[head]) == entry["name"]
        assert translate(data_names.DOUBT_QUESTIONS[head]) == entry["question"]
    assert all(data_names.candidate_name(name) == name for name in candidates)


def test_la_pregunta_se_arma_con_datos_en_el_idioma_vigente():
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
    install_language("es")
    assert data_names.unit_question(ambiguous) == AMBIGUOUS["bass"]["question"]
    assert data_names.unit_question(indistinguishable) == (
        "El modelo no distingue saxo de otros instrumentos. ¿Cuál es? "
        "El mismo sonido lo detectaron cabezas de otras familias: Órgano.")
    assert data_names.unit_question(mixed).endswith("cabezas de otras familias: Órgano, Clave.")


def test_los_candidatos_que_son_nombres_de_cabezas_se_traducen():
    install_language("en")
    assert data_names.candidate_name("Órgano") == "Organ"
    install_language("es")
    assert data_names.candidate_name("Órgano") == "Órgano"
