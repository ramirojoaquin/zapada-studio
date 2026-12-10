"""El panel Pistas queda abierto por omisión (obra nueva y primera vez); lo que la persona cierra o cambia a mano se
respeta al reabrir. Clics reales en el riel de la barra lateral, con la ventana y la obra sintética de banda de test_stage_e2e."""
from __future__ import annotations

from test_stage_e2e import click, english, make_band_work, open_work, process_pool, window  # noqa: F401


def rail_button(window, key: str):
    return window.work_view.sidebar._buttons[key]


def test_pistas_abre_por_omision_en_una_obra_nueva(qtbot, window, tmp_path):
    make_band_work(tmp_path / "obra")
    open_work(qtbot, window, tmp_path / "obra")
    sidebar = window.work_view.sidebar
    assert sidebar.current_page() == "tracks"
    assert not sidebar.is_collapsed()
    assert sidebar.content.isVisible()
    assert window.work_view.mix.panel.isVisible()


def test_lo_que_la_persona_elige_o_cierra_a_mano_se_respeta_al_reabrir(qtbot, window, tmp_path):
    make_band_work(tmp_path / "obra")
    open_work(qtbot, window, tmp_path / "obra")
    sidebar = window.work_view.sidebar
    click(rail_button(window, "markers"))
    assert sidebar.current_page() == "markers"
    open_work(qtbot, window, tmp_path / "obra")
    assert sidebar.current_page() == "markers"
    click(rail_button(window, "markers"))
    assert sidebar.is_collapsed()
    open_work(qtbot, window, tmp_path / "obra")
    assert sidebar.is_collapsed()
    click(rail_button(window, "tracks"))
    assert sidebar.current_page() == "tracks" and not sidebar.is_collapsed()
