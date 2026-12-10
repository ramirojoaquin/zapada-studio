"""VIS-24: cada instrumento del catálogo abre un visor de su familia sin error. Para cada ficha se arma su visor nativo
(`viewer_catalog.native_viewer`) fuera de pantalla con el constructor de la exportación (`video_frames`) y una parte
de esa ficha con notas, y se dibuja 1 cuadro: la batería con sus golpes, las voces con su curva y su letra, y el resto
con una línea de bajo."""
from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtWidgets import QApplication
from video_work import make_video_work

from zapada.app.export.video_export import ExportRequest, build_plan
from zapada.app.viewers.video_frames import OFFSCREEN_VIEWERS, WorkNotes, image_bytes
from zapada.app.viewers.viewer_catalog import is_pitched_instrument, native_viewer, viewer_block_reason
from zapada.app.viewers.viewer_engine import render_frame
from zapada.instruments.catalog import load_catalog

WIDTH, HEIGHT = 640, 360


@pytest.fixture(scope="module", autouse=True)
def application():
    # QApplication: el pentagrama fuera de pantalla es una vista de widgets.
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def notes(tmp_path_factory):
    root = tmp_path_factory.mktemp("vis24")
    work = make_video_work(root / "obra", 3.0, with_song=True)
    plan = build_plan(ExportRequest(work.root, root / "videos" / "obra.mp4", viewers=[("piano", "")])).frames
    return WorkNotes(replace(plan, width=WIDTH, height=HEIGHT))


def source_track(instrument) -> str:
    """La pista de la obra de prueba cuyas notas lee la ficha: golpes, voz o una línea con altura."""
    if not is_pitched_instrument(instrument.id):
        return "drums"
    return "vocals" if instrument.family == "voice" else "bass"


def test_cada_instrumento_del_catalogo_abre_su_visor_nativo_y_dibuja_un_cuadro(notes):
    instruments = load_catalog().instruments
    drawn = {}
    for instrument in instruments:
        viewer = native_viewer(instrument.id)
        assert not viewer_block_reason(viewer, instrument.id), instrument.id
        part = replace(notes.part(source_track(instrument)), instrument=instrument.id)
        image = render_frame(OFFSCREEN_VIEWERS[viewer](notes, part), WIDTH, HEIGHT, 1.0)
        pixels = image_bytes(image).reshape(HEIGHT, WIDTH, 4)
        assert not (pixels == pixels[0, 0]).all(axis=2).all(), instrument.id
        drawn[instrument.id] = viewer
    assert len(drawn) == len(instruments) == 75
    # La batería en su visor, las voces y el coro en el de voz, las láminas en el teclado y la otra percusión sin
    # altura en el rollo (sus notas no son las piezas del kit).
    assert drawn["drum-kit"] == "drum-kit"
    assert {drawn[name] for name in ("soprano", "tenor", "bass", "choir")} == {"voice"}
    assert {drawn[name] for name in ("marimba", "xylophone", "vibraphone", "glockenspiel", "timpani")} == {"piano"}
    assert {drawn[name] for name in ("congas", "cajon", "bombo-leguero")} == {"roll"}
