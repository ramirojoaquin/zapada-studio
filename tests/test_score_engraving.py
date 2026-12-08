"""Grabado de la partitura con Verovio: páginas, tira continua, posición de las notas y transposición."""
from pathlib import Path

import pytest

from zapada.app.viewers.score.score_engraving import LAYOUT_PAGES, LAYOUT_STRIP, EngravingError, engrave

FIXTURE = Path(__file__).parent / "fixtures" / "two-hands.musicxml"
INK = "#e5e7eb"


def test_las_paginas_traen_notas_compases_y_el_mapa_de_tiempos():
    engraved = engrave(FIXTURE, LAYOUT_PAGES, 0, INK)
    page = engraved.pages[0]
    assert page.notes and page.measure_ids and page.system_ids
    assert b"currentColor" not in page.svg and INK.encode() in page.svg
    assert b'class="definition-scale"' not in page.svg
    assert {glyph.staff for glyph in page.notes.values()} == {0, 1}
    timed = {note_id for entry in engraved.timemap for note_id in entry.get("on", ())}
    assert timed == set(page.notes)


def test_la_tira_es_una_sola_pagina_ancha():
    strip = engrave(FIXTURE, LAYOUT_STRIP, 0, INK)
    assert len(strip.pages) == 1
    assert strip.pages[0].width > strip.pages[0].height


def test_transponer_cambia_el_dibujo_y_conserva_los_tiempos():
    original = engrave(FIXTURE, LAYOUT_PAGES, 0, INK)
    raised = engrave(FIXTURE, LAYOUT_PAGES, 2, INK)
    assert raised.transpose == 2
    assert raised.pages[0].svg != original.pages[0].svg
    assert [entry["qstamp"] for entry in raised.timemap] == [entry["qstamp"] for entry in original.timemap]


def test_un_archivo_ilegible_da_un_error_con_codigo(tmp_path):
    broken = tmp_path / "roto.musicxml"
    broken.write_text("no es musicxml")
    with pytest.raises(EngravingError) as error:
        engrave(broken, LAYOUT_PAGES, 0, INK)
    assert error.value.info.code == "score-render-failed"
    assert error.value.info.params["name"] == "roto.musicxml"


def test_se_puede_grabar_desde_un_hilo_de_fondo():
    import threading
    result = []
    thread = threading.Thread(target=lambda: result.append(engrave(FIXTURE, LAYOUT_PAGES, 0, INK)))
    thread.start()
    thread.join()
    assert result and result[0].pages[0].notes
