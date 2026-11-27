"""Geometría de teclas: modo completo, alineado con la calibración del video y alineación manual."""
import pytest

from piano_lab.app.key_geometry import (
    GeometryError, KeyboardCalibration, KeyGeometry, ManualAlignment, VideoRect, build_geometry, fit_video_rect,
    white_key_index,
)
from piano_lab.app.note_index import is_black_key

CALIBRATION = KeyboardCalibration(1920, 1080, 490, 21, 3.4, 37.35)
FULL_VIDEO = VideoRect(0, 0, 1920, 1080)


def test_modo_completo_llena_el_ancho_con_52_blancas():
    geometry = KeyGeometry.full(1040)
    assert geometry.key(21).x == 0 and geometry.key(21).width == pytest.approx(20)
    assert geometry.key(108).right == pytest.approx(1040)
    whites = [geometry.key(p) for p in range(21, 109) if not is_black_key(p)]
    assert len(whites) == 52
    assert all(white.width == pytest.approx(20) for white in whites)
    assert all(a.right == pytest.approx(b.x) for a, b in zip(whites, whites[1:]))


def test_teclas_negras_mas_angostas_y_entre_sus_blancas():
    geometry = KeyGeometry.full(1040)
    do_sostenido = geometry.key(61)
    assert do_sostenido.is_black and do_sostenido.width == pytest.approx(12)
    assert geometry.key(60).right - 12 < do_sostenido.x < geometry.key(60).right
    assert do_sostenido.right > geometry.key(61 + 1).x
    assert not geometry.key(60).is_black


def test_negras_tienen_offsets_distintos_dentro_de_su_grupo():
    geometry = KeyGeometry.full(1040)
    centers = [geometry.key(p).center - geometry.key(p - 1).right for p in (61, 63)]
    assert centers[0] < 0 < centers[1]


def test_alineado_usa_centro_y_paso_de_la_calibracion():
    geometry = KeyGeometry.aligned(1920, CALIBRATION, FULL_VIDEO)
    la1 = geometry.key(33)
    assert la1.center == pytest.approx(3.4 + 7 * 37.35)
    assert la1.width == pytest.approx(37.35)
    assert geometry.key(21).x == 0  # recortada: el centro está en 3,4 px, la mitad izquierda queda fuera
    assert geometry.key(21).width == pytest.approx(3.4 + 37.35 / 2)


def test_alineado_escala_y_centra_el_video_con_bandas():
    rect = fit_video_rect(2000, 800, 1920, 1080)
    assert rect.height == 800 and rect.width == pytest.approx(1422.2, abs=0.1)
    geometry = KeyGeometry.aligned(2000, CALIBRATION, rect)
    zoom = rect.width / 1920
    assert geometry.key(33).center == pytest.approx(rect.x + (3.4 + 7 * 37.35) * zoom)
    assert geometry.key(33).width == pytest.approx(37.35 * zoom)


def test_alineado_recorta_teclas_fuera_del_area_visible():
    rect = VideoRect(0, 0, 1000, 562)
    geometry = KeyGeometry.aligned(900, CALIBRATION, rect)
    assert not geometry.is_visible(108)
    assert geometry.key(108).width == 0
    assert geometry.key(100).right <= 900
    assert all(0 <= key.x <= 900 and key.right <= 900 for key in geometry.keys())


def test_borde_sin_recortar_para_los_tiradores():
    geometry = KeyGeometry.aligned(1920, CALIBRATION, FULL_VIDEO)
    assert geometry.edge_position(21, "left") == pytest.approx(3.4 - 37.35 / 2)
    assert geometry.edge_position(108, "right") == pytest.approx(3.4 + 51.5 * 37.35)


def test_primera_blanca_distinta_de_la0_desplaza_el_origen():
    shifted = KeyboardCalibration(1920, 1080, 490, 23, 3.4 + 37.35, 37.35)
    assert white_key_index(23) == 1
    base = KeyGeometry.aligned(1920, CALIBRATION, FULL_VIDEO)
    other = KeyGeometry.aligned(1920, shifted, FULL_VIDEO)
    assert other.key(60).x == pytest.approx(base.key(60).x)


def test_calibracion_invalida_falla_con_error_claro():
    with pytest.raises(GeometryError):
        KeyboardCalibration(1920, 1080, 490, 22, 3.4, 37.35)  # La sostenido es negra
    with pytest.raises(GeometryError):
        KeyboardCalibration.from_dict({"frame_width": 1920})
    with pytest.raises(GeometryError):
        KeyboardCalibration(1920, 1080, 490, 21, 3.4, 0)


def test_calibracion_desde_el_json_de_video_notes():
    document = {"frame_width": 1920, "frame_height": 1080, "line_y": 490, "first_white_pitch": 21,
                "first_white_center_x": 3.4, "white_key_step": 37.35}
    assert KeyboardCalibration.from_dict(document) == CALIBRATION


def test_alineacion_manual_por_omision_cubre_a0_a_do8():
    alignment = ManualAlignment(0.1, 0.9)
    geometry = KeyGeometry.manual(1000, alignment, VideoRect(0, 0, 1000, 562))
    assert geometry.key(21).x == pytest.approx(100)
    assert geometry.key(108).right == pytest.approx(900)
    assert geometry.key(21).width == pytest.approx(800 / 52)


def test_alineacion_manual_con_teclas_elegidas():
    # Do4 (60) con borde izquierdo en 0,4 y Do5 (72) con borde derecho en 0,6: 8 blancas ocupan 0,2
    alignment = ManualAlignment(0.4, 0.6, left_pitch=60, right_pitch=72)
    geometry = KeyGeometry.manual(1000, alignment, VideoRect(0, 0, 1000, 562))
    assert geometry.key(60).x == pytest.approx(400)
    assert geometry.key(72).right == pytest.approx(600)
    assert geometry.key(60).width == pytest.approx(25)


def test_alineacion_manual_desde_la_calibracion_reproduce_el_modo_alineado():
    alignment = ManualAlignment.from_calibration(CALIBRATION)
    manual = KeyGeometry.manual(1920, alignment, FULL_VIDEO)
    aligned = KeyGeometry.aligned(1920, CALIBRATION, FULL_VIDEO)
    for pitch in range(21, 109):
        assert manual.key(pitch).x == pytest.approx(aligned.key(pitch).x, abs=1e-6)
        assert manual.key(pitch).width == pytest.approx(aligned.key(pitch).width, abs=1e-6)


def test_alineacion_manual_ida_y_vuelta_y_validacion():
    alignment = ManualAlignment(0.1, 0.9, 60, 72)
    assert ManualAlignment.from_dict(alignment.to_dict()) == alignment
    with pytest.raises(GeometryError):
        ManualAlignment(0.5, 0.4)
    with pytest.raises(GeometryError):
        ManualAlignment(0.1, 0.9, left_pitch=70, right_pitch=60)
    with pytest.raises(GeometryError):
        ManualAlignment.from_dict({"left_x": 0.1})
    assert alignment.with_left(0.2).left_x == 0.2 and alignment.with_right(0.8).right_x == 0.8


def test_pitch_at_prioriza_negras_solo_en_su_zona():
    geometry = KeyGeometry.full(1040)
    black = geometry.key(61)
    assert geometry.pitch_at(black.center, in_black_zone=True) == 61
    assert geometry.pitch_at(black.center, in_black_zone=False) in (60, 62)
    assert geometry.pitch_at(-5) is None
    assert geometry.pitch_at(2000) is None


def test_build_geometry_cae_al_modo_anterior_si_faltan_datos():
    assert build_geometry("aligned", 1920, None, None).mode == "full"
    assert build_geometry("manual", 1920, None, None).mode == "full"
    assert build_geometry("manual", 1920, CALIBRATION, None, FULL_VIDEO).mode == "manual"
    assert build_geometry("aligned", 1920, CALIBRATION, None, FULL_VIDEO).mode == "aligned"
    with pytest.raises(GeometryError):
        build_geometry("otro", 1920, None, None)


def test_fit_video_rect_con_bandas_a_los_lados_y_arriba():
    wide = fit_video_rect(2400, 540, 1920, 1080)
    assert wide.height == 540 and wide.x == pytest.approx((2400 - 960) / 2) and wide.y == 0
    tall = fit_video_rect(960, 800, 1920, 1080)
    assert tall.width == 960 and tall.y == pytest.approx((800 - 540) / 2)


def test_video_notes_escribe_la_calibracion_sin_tocar_las_notas(tmp_path):
    import json

    from piano_lab import video_notes as vn
    from piano_lab.notes_io import write_notes_file

    path = tmp_path / "video.notes.json"
    write_notes_file(path, "video", [{"pitch": 60, "start": 1.0, "end": 1.5}], [])
    before = json.loads(path.read_text(encoding="utf-8"))
    keyboard = vn.build_keyboard_calibration(vn.KeyboardLayout(3.4, 37.35), 1920, 1080)
    vn.attach_keyboard_calibration(path, keyboard)
    after = json.loads(path.read_text(encoding="utf-8"))
    assert after.pop("keyboard") == keyboard
    assert after == before
    assert list(json.loads(path.read_text(encoding="utf-8")))[:3] == ["version", "source", "keyboard"]
    assert KeyboardCalibration.from_dict(keyboard) == CALIBRATION
