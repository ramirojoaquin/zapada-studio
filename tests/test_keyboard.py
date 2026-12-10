"""KeyboardWidget: teclas encendidas por mano, desvanecimiento, pedal, clics y edición de la alineación."""
import pytest
from gpu_raster import render_scene
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app.viewers.note_index import (
    HAND_LEFT,
    HAND_RIGHT,
    HAND_UNKNOWN,
    HandNoteIndex,
    NoteIndex,
    pitch_class_name,
    pitch_name,
)
from zapada.app.viewers.piano.keyboard import (
    RELEASE_SECONDS,
    KeyboardWidget,
    OverlayKeyboard,
    VisualPalette,
    mask_channel,
    velocity_strength,
)
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.keyboard_geometry import KeyGeometry, ManualAlignment, VideoRect

# Teclado de un video de 1920 px: centro de La0 en 3,4 px y paso de 37,35 px por tecla blanca.
MANUAL = ManualAlignment(-15.275 / 1920, (-15.275 + 52 * 37.35) / 1920)


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def make_notes():
    return [
        {"pitch": 60, "start": 1.0, "end": 2.0, "velocity": 100, "hand": "R"},
        {"pitch": 48, "start": 1.0, "end": 3.0, "velocity": 40, "hand": "L"},
        {"pitch": 61, "start": 1.5, "end": 2.5, "velocity": None, "hand": None},
    ]


def make_keyboard(width=1040, height=100):
    widget = KeyboardWidget()
    widget.resize(width, height)
    widget.set_geometry_mode("full")
    widget.set_notes(HandNoteIndex(make_notes()))
    return widget


def render(widget) -> QImage:
    return render_scene(widget)


def test_hand_note_index_conserva_la_mano_y_filtra_como_note_index():
    index = HandNoteIndex(make_notes())
    visible = index.visible(1.2, 1.3)
    by_pitch = dict(zip(visible.pitches.tolist(), visible.hands.tolist(), strict=True))
    assert by_pitch == {60: HAND_RIGHT, 48: HAND_LEFT}
    reference = NoteIndex(make_notes()).visible(1.2, 1.3)
    assert visible.pitches.tolist() == reference.pitches.tolist()
    assert HandNoteIndex(make_notes()).visible(100, 101).hands.tolist() == []
    assert HandNoteIndex([]).visible(0, 1).hands.tolist() == []
    assert HandNoteIndex([{"pitch": 60, "start": 0, "end": 1, "velocity": 1, "hand": None}]).hands.tolist() == [HAND_UNKNOWN]


def test_teclas_encendidas_con_mano_e_intensidad_por_velocidad():
    widget = make_keyboard()
    widget.set_time(1.6)
    lit = widget._lit_keys(1.6)
    assert set(lit) == {60, 48, 61}
    assert lit[60][0] == HAND_RIGHT and lit[48][0] == HAND_LEFT and lit[61][0] == HAND_UNKNOWN
    assert lit[60][1] > lit[48][1]
    assert lit[60][1] == pytest.approx(velocity_strength(100))


def test_desvanecimiento_al_soltar_y_nada_antes_de_empezar():
    widget = make_keyboard()
    assert widget._lit_keys(0.5) == {}
    half = widget._lit_keys(2.0 + RELEASE_SECONDS / 2)
    assert half[60][1] == pytest.approx(velocity_strength(100) * 0.5)
    assert 60 not in widget._lit_keys(2.0 + RELEASE_SECONDS + 0.01)


def test_el_color_del_render_sigue_la_mano_y_la_paleta():
    widget = make_keyboard()
    widget.set_time(1.2)
    image = render(widget)
    geometry = widget.key_geometry()
    right = image.pixelColor(int(geometry.key(60).center), 90)
    left = image.pixelColor(int(geometry.key(48).center), 90)
    idle = image.pixelColor(int(geometry.key(62).center), 90)
    palette = VisualPalette()
    assert right.red() > right.blue() and left.blue() > left.red()
    assert abs(right.hue() - palette.right_hand.hue()) < 12 and abs(left.hue() - palette.left_hand.hue()) < 12
    assert idle.red() > 180 and idle.saturation() < 30
    custom = VisualPalette(right_hand=QColor("#00ff00"))
    widget.set_palette(custom)
    assert render(widget).pixelColor(int(geometry.key(60).center), 90).green() > 150


def test_enlazado_al_reloj_usa_su_tiempo():
    clock = PlaybackClock(duration=10)
    clock.jump(1.2)
    widget = make_keyboard()
    widget.bind_clock(clock)
    assert widget.current_time() == 1.2
    assert render(widget).pixelColor(int(widget.key_geometry().key(60).center), 90) != QColor("#f2f0eb")


def test_estilo_overlay_es_translucido_y_el_normal_opaco():
    widget = make_keyboard()
    widget.set_time(0.0)
    assert render(widget).pixelColor(5, 50).alpha() == 255
    widget.set_style("overlay")
    assert widget.clear_color().alpha() == 0
    idle = render(widget).pixelColor(int(widget.key_geometry().key(62).center), 90)
    assert idle.alpha() == 0
    widget.set_time(1.2)
    lit = render(widget).pixelColor(int(widget.key_geometry().key(60).center), 90)
    assert 0 < lit.alpha() < 255
    with pytest.raises(ValueError):
        widget.set_style("otro")


def test_pedal_indicador_solo_con_datos():
    widget = make_keyboard()
    assert not widget.is_pedal_down(1.0)
    widget.set_pedal([{"start": 0.9, "end": 2.1}])
    assert widget.is_pedal_down(1.0) and not widget.is_pedal_down(2.2)
    widget.set_time(1.0)
    assert render(widget).pixelColor(300, 0).green() > 150
    widget.set_time(2.5)
    assert render(widget).pixelColor(300, 0).green() < 100
    widget.set_pedal(None)
    assert not widget.is_pedal_down(1.0)


def test_clic_en_una_tecla_emite_la_altura_y_negras_solo_arriba():
    widget = make_keyboard()
    received = []
    widget.key_clicked.connect(received.append)
    geometry = widget.key_geometry()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(int(geometry.key(60).center), 95))
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(int(geometry.key(61).center), 10))
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(int(geometry.key(61).center), 95))
    assert received[0] == 60 and received[1] == 61 and received[2] in (60, 62)


def test_modo_manual_cambia_las_columnas_y_valida_el_modo():
    widget = make_keyboard(width=1920)
    full_x = widget.key_geometry().key(60).x
    widget.set_manual_alignment(MANUAL)
    widget.set_geometry_mode("manual")
    assert widget.key_geometry().key(60).x != full_x
    assert widget.key_geometry().key(60).center == pytest.approx(3.4 + 23 * 37.35, abs=0.1)
    with pytest.raises(ValueError):
        widget.set_geometry_mode("raro")


def test_arrastrar_un_tirador_emite_la_alineacion_manual():
    widget = make_keyboard(width=1000)
    widget.set_video_rect(VideoRect(0, 0, 1000, 562))
    widget.set_alignment_editing(True)
    changes, commits = [], []
    widget.alignment_changed.connect(changes.append)
    widget.alignment_committed.connect(commits.append)
    right_edge = widget.key_geometry().edge_position(108, "right")
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=QPoint(int(right_edge) - 12, 50))
    QTest.mouseMove(widget, QPoint(int(right_edge) - 112, 50))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=QPoint(int(right_edge) - 112, 50))
    assert changes and isinstance(changes[-1], ManualAlignment)
    assert changes[-1].left_x == pytest.approx(0.0, abs=1e-6)
    assert 0.85 <= changes[-1].right_x <= 0.92
    assert commits and widget.geometry_mode() == "manual"
    assert widget.key_geometry().key(108).right == pytest.approx(changes[-1].right_x * 1000, abs=1.0)


def test_sin_modo_edicion_arrastrar_no_cambia_la_alineacion():
    widget = make_keyboard(width=1000)
    changes = []
    widget.alignment_changed.connect(changes.append)
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=QPoint(995, 50))
    QTest.mouseMove(widget, QPoint(900, 50))
    assert changes == []


def test_doble_clic_en_un_tirador_vuelve_al_teclado_completo():
    widget = make_keyboard(width=1920)
    widget.set_manual_alignment(ManualAlignment(0.1, 0.8))
    widget.set_geometry_mode("manual")
    widget.set_alignment_editing(True)
    resets = []
    widget.alignment_reset.connect(lambda: resets.append(True))
    left_edge = widget.key_geometry().edge_position(21, "left")
    QTest.mouseDClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(int(left_edge), 50))
    assert resets == [True]
    assert widget.geometry_mode() == "full" and widget.manual_alignment() is None
    assert widget.key_geometry().key(33).center == pytest.approx(KeyGeometry.full(1920).key(33).center)


def test_alineacion_actual_coincide_con_las_referencias_en_modo_manual():
    widget = make_keyboard(width=1920)
    widget.set_manual_alignment(MANUAL)
    widget.set_geometry_mode("manual")
    current = widget.current_alignment()
    assert current.left_x == pytest.approx(MANUAL.left_x) and current.right_x == pytest.approx(MANUAL.right_x)


def test_nombres_de_nota():
    assert pitch_name(60) == "C4" and pitch_name(21) == "A0" and pitch_name(108) == "C8"


def test_segunda_fuente_marca_las_teclas_en_el_color_de_comparacion():
    widget = make_keyboard()
    widget.set_notes(HandNoteIndex(make_notes()), HandNoteIndex([{"pitch": 72, "start": 1.0, "end": 2.0,
                                                                  "velocity": None, "hand": None}]))
    widget.set_time(1.2)
    key = widget.key_geometry().key(72)
    pixel = render(widget).pixelColor(int(key.center), 94)
    compare = VisualPalette().compare
    assert abs(pixel.hue() - compare.hue()) < 12


def test_teclado_sobre_el_video_se_dibuja_en_su_lugar_y_pide_repintar_al_anfitrion():
    host = QWidget()
    host.resize(1040, 300)
    repaints = []
    host.update = lambda: repaints.append(True)
    overlay = OverlayKeyboard(None, host)
    overlay.set_geometry_mode("full")
    overlay.set_notes(HandNoteIndex(make_notes()))
    overlay.set_time(1.2)
    overlay.update()
    assert repaints == []
    overlay.show()
    overlay.setGeometry(0, 180, 1040, 100)
    assert overlay.isVisible() and overlay.width() == 1040 and overlay.height() == 100
    assert repaints
    image = render(overlay)
    assert image.pixelColor(int(overlay.key_geometry().key(62).center), 90).alpha() == 0
    assert image.pixelColor(int(overlay.key_geometry().key(60).center), 90).alpha() > 0


def test_canales_de_mascara_separan_blancas_vecinas_y_negras():
    assert mask_channel(61) == 1
    assert {mask_channel(60), mask_channel(62)} == {0, 2}
    assert mask_channel(64) == mask_channel(60)


def test_tecla_blanca_encendida_no_tine_a_su_vecina():
    widget = make_keyboard()
    widget.set_notes(HandNoteIndex([{"pitch": 64, "start": 0.0, "end": 5.0, "velocity": 127, "hand": "R"}]))
    widget.set_time(1.0)
    image = render(widget)
    geometry = widget.key_geometry()
    neighbor = geometry.key(65)
    assert image.pixelColor(int(neighbor.x + 1), 90) == render_idle(widget).pixelColor(int(neighbor.x + 1), 90)


def render_idle(widget) -> QImage:
    widget.set_time(-10.0)
    return render(widget)


def test_la_version_de_geometria_cambia_solo_si_las_teclas_se_mueven():
    widget = make_keyboard(width=1920)
    version = widget.geometry_version()
    widget.set_geometry_mode("full")
    assert widget.geometry_version() == version
    widget.set_manual_alignment(MANUAL)
    assert widget.geometry_version() == version
    widget.set_geometry_mode("manual")
    moved = widget.geometry_version()
    assert moved != version
    widget.set_geometry_mode("full")
    widget.set_geometry_mode("manual")
    assert widget.geometry_version() == moved
    widget.set_geometry_mode("full")
    assert widget.geometry_version() == moved + 1


def test_note_names_use_sharps_and_c4_is_60():
    assert pitch_name(60) == "C4" and pitch_name(61) == "C#4" and pitch_name(21) == "A0"
    assert pitch_class_name(70) == "A#"
