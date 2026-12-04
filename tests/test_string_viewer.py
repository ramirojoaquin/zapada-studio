"""Escenas de los visores de cuerdas (F9a) fuera de pantalla: un cuadro dado un tiempo, siempre igual, con la nota
marcada en su cuerda y su traste (guitarra y bajo), en su cuerda y su dedo (violín) y el golpe del rasgueo que suena
(ukelele)."""
import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from zapada.app import theme
from zapada.app.string_notes import build_bowed_notes, build_fretted_notes, build_harmony, build_strums
from zapada.app.string_viewer import (
    BASS_KIND, BOWED_KIND, GUITAR_KIND, UKULELE_KIND, OffscreenStringViewer, StringScene,
)
from zapada.app.tablature import instrument_neck
from zapada.app.viewer_engine import QuadFrame, render_frame
from zapada.instruments.catalog import load_catalog
from zapada.instruments.notes import parse_note

CATALOG = load_catalog()
WIDTH, HEIGHT = 1440, 560


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def is_accent(color: QColor) -> bool:
    return abs(color.hue() - theme.ACCENT.hue()) < 12 and color.saturation() > 120 and color.value() > 150


def fretted_viewer(kind: str, instrument_id: str, pitches: list[int], starts: list[float], duration: float = 0.9):
    instrument = CATALOG.get(instrument_id)
    neck = instrument_neck(instrument)
    starts_array = np.array(starts, dtype=float)
    notes = build_fretted_notes(starts_array, starts_array + duration, np.array(pitches), instrument, 0, neck)
    viewer = OffscreenStringViewer(kind)
    viewer.set_string_scene(StringScene(notes, neck.tuning, 0, neck.frets, not instrument.frets,
                                        strums=build_strums(notes, "suggested")))
    return viewer


def render(viewer, seconds: float) -> QImage:
    return render_frame(QuadFrame(viewer), WIDTH, HEIGHT, seconds, 1.0)


def test_el_cuadro_depende_solo_del_tiempo():
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [45, 52, 57, 60, 64, 48], [0, 0, 0, 0, 0, 1.0])
    frame = QuadFrame(viewer)
    first = render_frame(frame, WIDTH, HEIGHT, 0.5, 1.0)
    assert render_frame(frame, WIDTH, HEIGHT, 0.5, 1.0) == first
    assert render_frame(frame, WIDTH, HEIGHT, 1.5, 1.0) != first


def test_la_guitarra_marca_la_cuerda_y_el_traste_de_lo_que_suena():
    # Re3 en la cuerda de la, traste 5 (VIS-10).
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [parse_note("D3")], [0.5], duration=1.0)
    image = render(viewer, 1.0)
    notes = viewer.scene.notes
    string, fret = int(notes.strings[0]), int(notes.frets[0])
    board = viewer.board(0)
    x, y = board.note_x(fret, False), board.string_ys[string]
    # El centro del punto lleva el dedo escrito: se mira el borde del círculo.
    assert is_accent(image.pixelColor(round(x) - 10, round(y)))
    assert not is_accent(image.pixelColor(round(board.note_x(fret + 3, False)), round(y)))
    assert not is_accent(image.pixelColor(round(x) - 10, round(board.string_ys[(string + 2) % 6])))
    # Antes de que suene, el lugar está libre de color pleno (solo lo que sigue, punteado y tenue).
    before = render(viewer, 0.0)
    assert not is_accent(before.pixelColor(round(x) - 6, round(y)))


def test_el_bajo_dice_cuerda_traste_y_dedo_y_la_funcion_en_el_acorde():
    # Do2 en la cuerda de mi, traste 8, dedo 4 (la mano en la 5.ª): como en el mockup del visor de bajo (VIS-13).
    viewer = fretted_viewer(BASS_KIND, "bass-4-string", [parse_note("C2"), parse_note("D2")], [0.5, 1.5])
    notes = viewer.scene.notes
    # La armonía de la obra es un la menor (la3, do4, mi4); con el do en el bajo se lee C6 (lo mismo que Am/C).
    viewer.scene.harmony = build_harmony(np.zeros(3), np.full(3, 4.0), np.array([57, 60, 64]), 0)
    assert (int(notes.strings[0]), int(notes.frets[0]), int(notes.fingers[0])) in ((0, 8, 4), (1, 3, 3))
    image = render(viewer, 1.0)
    board = viewer.board(0)
    x, y = board.note_x(int(notes.frets[0]), False), board.string_ys[int(notes.strings[0])]
    assert is_accent(image.pixelColor(round(x) - 10, round(y)))
    chord = viewer._context_chord(1.0, notes.sounding(1.0))
    assert chord is not None and chord.symbol in ("C6", "Am/C")
    assert viewer._place_text(0).startswith("String ")


def test_el_violin_marca_la_cuerda_y_el_dedo():
    violin = CATALOG.get("violin")
    notes = build_bowed_notes(np.array([0.5]), np.array([1.5]), np.array([parse_note("B4")]), violin, 0)
    viewer = OffscreenStringViewer(BOWED_KIND)
    viewer.set_string_scene(StringScene(notes, violin.strings, 0, 0, True))
    assert (int(notes.strings[0]), int(notes.fingers[0]), int(notes.hand_positions[0])) == (2, 1, 1)
    image = render(viewer, 1.0)
    board = viewer.board(0)
    x, y = board.note_x(int(notes.frets[0]), True), board.string_ys[2]
    assert is_accent(image.pixelColor(round(x) - 10, round(y)))
    assert viewer._place_text(0) == "String A, finger 1"


def test_el_ukelele_enciende_el_golpe_que_suena():
    chord = [60, 64, 67, 69]
    slots = [0, 2, 3, 5, 6, 7]
    starts = [slot * 0.25 for slot in slots for _ in chord]
    viewer = fretted_viewer(UKULELE_KIND, "ukulele", chord * len(slots), starts, duration=0.2)
    strums = viewer.scene.strums
    assert len(strums) == 6
    moment = float(strums.times[2]) + 0.05
    image = render(viewer, moment)
    lane = viewer.lane_rect()
    start = moment - viewer.window_seconds * 0.22
    x = lane.left() + (float(strums.times[2]) - start) * lane.width() / viewer.window_seconds
    middle = lane.top() + 28 + (lane.height() - 28) / 2
    region = [image.pixelColor(round(x) + dx, round(middle) + dy) for dx in range(-8, 9) for dy in range(-14, 15)]
    assert any(is_accent(color) for color in region)


def test_en_compacto_queda_solo_el_diapason():
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [45, 52], [0, 0])
    viewer.set_compact(True)
    render(viewer, 0.5)
    assert viewer.lane_rect() is None and viewer.panel_width() == 0
    viewer.set_compact(False)
    render(viewer, 0.5)
    assert viewer.lane_rect() is not None and viewer.panel_width() > 0


def test_la_ventana_de_trastes_no_deja_afuera_la_cejuela_si_hay_una_cuerda_al_aire():
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [45], [0])
    neck_frets = viewer.scene.neck_frets
    assert viewer.fret_window([0, 3, 15], True) == (0, 15)
    # Con una cuerda al aire y una nota más arriba de los 15 trastes, el mástil se alarga y conserva la cejuela.
    assert viewer.fret_window([0, 17], True) == (0, 18)
    # Sin cuerdas al aire la ventana sube lo justo para mostrar la nota más aguda.
    first, count = viewer.fret_window([12, 19], False)
    assert (first, count) == (neck_frets - 15, 15)
    assert viewer.fret_window([], False) == (0, 15)


def test_el_mastil_siempre_muestra_las_fichas_con_los_nombres_de_las_cuerdas_al_aire():
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [parse_note("C4")], [0.5], duration=1.0)
    viewer.set_note_color(QColor("#c8f06a"))
    image = render(viewer, 0.0)
    board = viewer.board(0)
    background = image.pixelColor(2, 2)
    for string in range(len(viewer.scene.tuning)):
        # El borde de la ficha (a 10 px de su centro) se distingue del fondo y no es color pleno: nada suena aún.
        chip = image.pixelColor(round(board.note_x(0, False)) - 10, round(board.string_ys[string]))
        assert chip != background
        assert not is_accent(chip)


def test_una_cuerda_al_aire_que_suena_llena_su_ficha_y_enciende_la_cuerda():
    viewer = fretted_viewer(GUITAR_KIND, "guitar", [parse_note("D3"), parse_note("G3")], [0.5, 2.0], duration=1.0)
    notes = viewer.scene.notes
    assert [int(finger) for finger in notes.fingers] == [0, 0]
    string = int(notes.strings[0])
    sounding = render(viewer, 1.0)
    board = viewer.board(0)
    x, y = round(board.note_x(0, False)), round(board.string_ys[string])
    assert is_accent(sounding.pixelColor(x - 7, y)) and is_accent(sounding.pixelColor(x + 8, y))
    # Entre la cejuela y la ficha la cuerda lleva el color pleno mientras suena; después vuelve a su gris.
    assert is_accent(sounding.pixelColor(x + 12, y))
    silent = render(viewer, 1.5)
    assert not is_accent(silent.pixelColor(x - 7, y)) and not is_accent(silent.pixelColor(x + 12, y))
