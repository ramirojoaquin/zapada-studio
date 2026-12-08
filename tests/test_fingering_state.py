"""Dedos (COMP-10) sin ventana: el índice de notas los calcula una vez y los recalcula si cambia la mano; el valor se
guarda en view.json por obra y la barra del visor arranca apagada."""
from __future__ import annotations

import json

import numpy as np
import pytest

from zapada.app.viewers.piano.keyboard import HAND_LEFT, HandNoteIndex
from zapada.app.work.stage_bars import RollToolbar
from zapada.app.work.view_state import (
    DEFAULT_FINGERING_VISIBLE,
    ViewSettings,
    ViewStateError,
    read_view_file,
    write_view_file,
)

SCALE = [{"pitch": pitch, "start": 0.5 * step, "end": 0.5 * step + 0.4, "velocity": 90, "hand": "R"}
         for step, pitch in enumerate([60, 62, 64, 65, 67])]


def test_los_dedos_se_calculan_una_vez_y_se_recalculan_si_cambia_la_mano() -> None:
    index = HandNoteIndex(SCALE)
    first = index.fingers()
    assert first.tolist() == [1, 2, 3, 4, 5]
    assert index.fingers() is first
    index.set_hands(np.array([0, 1, 2, 3, 4]), HAND_LEFT)
    second = index.fingers()
    assert second is not first
    assert second.tolist() != first.tolist() and all(1 <= finger <= 5 for finger in second.tolist())


def test_las_notas_sin_mano_no_llevan_dedo() -> None:
    index = HandNoteIndex([{"pitch": 60, "start": 0.0, "end": 1.0, "velocity": 90, "hand": None}])
    assert index.fingers().tolist() == [0]


def test_view_json_guarda_y_lee_los_dedos(tmp_path) -> None:
    path = tmp_path / "view.json"
    assert DEFAULT_FINGERING_VISIBLE is False
    assert read_view_file(path).is_fingering_visible is False
    write_view_file(path, ViewSettings(is_fingering_visible=True))
    assert json.loads(path.read_text())["roll"]["fingering_visible"] is True
    assert read_view_file(path).is_fingering_visible is True


def test_view_json_rechaza_un_valor_de_dedos_invalido(tmp_path) -> None:
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "roll": {"fingering_visible": "si"}}))
    with pytest.raises(ViewStateError):
        read_view_file(path)


def test_la_barra_arranca_con_los_dedos_apagados(qtbot) -> None:
    toolbar = RollToolbar()
    qtbot.addWidget(toolbar)
    assert toolbar.fingering_check.isChecked() is DEFAULT_FINGERING_VISIBLE
    assert "Right click: reset" in toolbar.fingering_check.toolTip()
