"""Ajustes de vista por obra: valores por omisión, ida y vuelta, escritura atómica y errores explícitos."""
import json

import pytest

from piano_lab.app.key_geometry import ManualAlignment
from piano_lab.app.view_state import (
    ViewSettings, ViewStateError, build_view_document, read_view_file, write_view_file,
)


def test_sin_archivo_son_los_ajustes_por_omision(tmp_path):
    settings = read_view_file(tmp_path / "view.json")
    assert settings == ViewSettings()
    assert settings.roll_mode == "scroll" and settings.keyboard_mode == "full"


def test_ida_y_vuelta_con_alineacion_manual_y_paneles(tmp_path):
    path = tmp_path / "Transcripcion" / "view.json"
    settings = ViewSettings(keyboard_mode="manual", manual_alignment=ManualAlignment(0.01, 0.99, 21, 108),
                            lookahead_seconds=7.5, roll_mode="falling", panels={"spectrogram": True, "inspector": False})
    write_view_file(path, settings)
    assert read_view_file(path) == settings
    assert not list(path.parent.glob("*.tmp"))


def test_el_lookahead_se_limita_de_1_a_12_segundos(tmp_path):
    path = tmp_path / "view.json"
    write_view_file(path, ViewSettings(lookahead_seconds=40))
    assert read_view_file(path).lookahead_seconds == 12
    document = build_view_document(ViewSettings())
    document["roll"]["lookahead_seconds"] = 0.1
    path.write_text(json.dumps(document), encoding="utf-8")
    assert read_view_file(path).lookahead_seconds == 1


def test_archivo_parcial_usa_omisiones_para_lo_que_falta(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "roll": {"mode": "falling"}}), encoding="utf-8")
    settings = read_view_file(path)
    assert settings.roll_mode == "falling" and settings.lookahead_seconds == 4.0 and settings.panels == {}


@pytest.mark.parametrize("content", [
    "no es json",
    json.dumps([1, 2]),
    json.dumps({"version": 2}),
    json.dumps({"version": 1, "keyboard": {"mode": "otro"}}),
    json.dumps({"version": 1, "roll": {"mode": "otro"}}),
    json.dumps({"version": 1, "keyboard": {"mode": "manual", "manual": {"left_x": 0.9, "right_x": 0.1}}}),
    json.dumps({"version": 1, "roll": {"lookahead_seconds": "mucho"}}),
])
def test_archivo_invalido_falla_con_view_state_error(tmp_path, content):
    path = tmp_path / "view.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ViewStateError):
        read_view_file(path)


def test_error_de_escritura_se_informa(tmp_path):
    blocker = tmp_path / "ocupado"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(ViewStateError):
        write_view_file(blocker / "view.json", ViewSettings())


def test_old_score_roll_mode_becomes_scroll_with_staff_visible(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "roll": {"mode": "score"}, "panels": {"video": False}}), encoding="utf-8")
    settings = read_view_file(path)
    assert settings.roll_mode == "scroll"
    assert settings.panels == {"video": False, "score": True}


def test_old_score_mode_keeps_an_explicit_staff_panel(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "roll": {"mode": "score"}, "panels": {"score": False}}), encoding="utf-8")
    assert read_view_file(path).panels == {"score": False}


def test_staff_panel_round_trip(tmp_path):
    path = tmp_path / "view.json"
    write_view_file(path, ViewSettings(panels={"score": True, "roll": False}))
    assert read_view_file(path).panels == {"score": True, "roll": False}


def test_score_layout_and_staff_key_round_trip_and_default(tmp_path):
    assert ViewSettings().score_layout == "notes" and ViewSettings().staff_key == ""
    path = tmp_path / "view.json"
    write_view_file(path, ViewSettings(score_layout="strip", staff_key="F# major"))
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["score_layout"] == "strip" and document["staff_key"] == "F# major"
    settings = read_view_file(path)
    assert settings.score_layout == "strip" and settings.staff_key == "F# major"


@pytest.mark.parametrize("field, value", [("score_layout", "grid"), ("staff_key", "H major"), ("staff_key", 3)])
def test_invalid_score_layout_or_staff_key_is_an_explicit_error(tmp_path, field, value):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, field: value}), encoding="utf-8")
    with pytest.raises(ViewStateError):
        read_view_file(path)
