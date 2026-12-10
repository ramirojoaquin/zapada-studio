"""Paletas de datos: la de siempre no cambia, la de daltónicos se distingue con protanopía, deuteranopía y
tritanopía (simulación de Machado y otros, 2009, severidad 1.0) y `apply_palette` cambia los colores del tema en
el mismo objeto, para que lo que ya los guardó los siga."""
from itertools import combinations

import numpy as np
import pytest
from PySide6.QtGui import QColor

from zapada.app.ui import color_palettes, theme

# Machado, Oliveira y Fernandes (2009), severidad 1.0, sobre RGB lineal.
SIMULATIONS = {
    "normal": np.eye(3),
    "protanopia": np.array([[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216],
                            [-0.003882, -0.048116, 1.051998]]),
    "deuteranopia": np.array([[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413],
                              [-0.011820, 0.042940, 0.968881]]),
    "tritanopia": np.array([[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602],
                            [0.004733, 0.691367, 0.303900]]),
}
SRGB_TO_XYZ = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750],
                        [0.0193339, 0.1191920, 0.9503041]])
WHITE_D65 = np.array([0.95047, 1.0, 1.08883])
MINIMUM_DELTA_E = 12.0  # CIE76: una diferencia clara a simple vista, entre colores que se ven juntos
MINIMUM_CONTRAST = 3.0  # WCAG para elementos gráficos
BACKGROUNDS = ("#1a1613", "#14100d")
LIGHT_BACKGROUNDS = ("#f9f3ef", "#fef9f5", "#ffffff")  # papel, superficie y superficie elevada del tema claro


def linear_rgb(hex_color: str) -> np.ndarray:
    channels = np.array([int(hex_color[index:index + 2], 16) for index in (1, 3, 5)]) / 255
    return np.where(channels <= 0.04045, channels / 12.92, ((channels + 0.055) / 1.055) ** 2.4)


def lab(linear: np.ndarray) -> np.ndarray:
    xyz = SRGB_TO_XYZ @ np.clip(linear, 0, 1) / WHITE_D65
    f = np.where(xyz > 216 / 24389, np.cbrt(xyz), (24389 / 27 * xyz + 16) / 116)
    return np.array([116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])])


def delta_e(first: str, second: str, matrix: np.ndarray) -> float:
    return float(np.linalg.norm(lab(matrix @ linear_rgb(first)) - lab(matrix @ linear_rgb(second))))


def contrast(first: str, second: str) -> float:
    lighter, darker = sorted((linear_rgb(first) @ [0.2126, 0.7152, 0.0722],
                              linear_rgb(second) @ [0.2126, 0.7152, 0.0722]), reverse=True)
    return float((lighter + 0.05) / (darker + 0.05))


def coexisting_groups(palette: color_palettes.DataPalette) -> dict[str, dict[str, str]]:
    """Los colores de datos que se ven a la vez: manos y aciertos, pistas de arriba, piezas de la batería y familias."""
    tracks, families = palette.tracks, palette.families
    return {
        "manos y aciertos": {"derecha": palette.right_hand, "izquierda": palette.left_hand,
                             "comparar": palette.compare, "acierto": palette.success, "error": palette.danger},
        "pistas": {name: tracks[name] for name in ("vocals", "backing_vocals", "drums", "bass", "guitar", "piano",
                                                   "other")},
        "batería": {name: tracks[name] for name in ("kick", "snare", "toms", "hi_hat", "ride", "crash")},
        "familias": dict(families),
    }


GROUPS = [(f"{palette_name}/{theme_name}", group_name, colors)
          for palette_name in (color_palettes.COLORBLIND,)
          for theme_name, palettes in (("oscuro", color_palettes.PALETTES), ("claro", color_palettes.LIGHT_PALETTES))
          for group_name, colors in coexisting_groups(palettes[palette_name]).items()]


@pytest.fixture(autouse=True)
def restore_standard_palette():
    yield
    theme.apply_palette(color_palettes.STANDARD)


@pytest.mark.parametrize("simulation", SIMULATIONS)
@pytest.mark.parametrize(("palette_name", "group_name", "colors"), GROUPS)
def test_los_colores_que_se_ven_juntos_se_distinguen_en_cada_tipo_de_vision(palette_name, group_name, colors,
                                                                            simulation):
    matrix = SIMULATIONS[simulation]
    for (first_name, first), (second_name, second) in combinations(colors.items(), 2):
        difference = delta_e(first, second, matrix)
        assert difference >= MINIMUM_DELTA_E, (
            f"{palette_name}/{group_name}: {first_name} {first} y {second_name} {second} se confunden con "
            f"{simulation} (delta E {difference:.1f})")


@pytest.mark.parametrize("background", BACKGROUNDS)
def test_cada_color_de_datos_de_daltonismo_contrasta_con_el_fondo(background):
    palette = color_palettes.COLORBLIND_PALETTE
    colors = {"derecha": palette.right_hand, "izquierda": palette.left_hand, "comparar": palette.compare,
              "acierto": palette.success, "error": palette.danger, **palette.tracks, **palette.families}
    for name, color in colors.items():
        assert contrast(color, background) >= MINIMUM_CONTRAST, f"{name} {color} contrasta poco con {background}"


@pytest.mark.parametrize("palette_name", color_palettes.PALETTE_NAMES)
@pytest.mark.parametrize("background", LIGHT_BACKGROUNDS)
def test_en_claro_cada_color_de_datos_contrasta_con_el_papel(palette_name, background):
    """En claro todas las paletas llegan a 3:1 (elementos gráficos) y lo que se lee como texto, a 4,5:1."""
    palette = color_palettes.LIGHT_PALETTES[palette_name]
    graphics = {"derecha": palette.right_hand, "izquierda": palette.left_hand, "comparar": palette.compare,
                **palette.tracks, **palette.families}
    texts = {"acierto": palette.success, "error": palette.danger, "derecha sonando": palette.right_hand_sounding,
             "izquierda sonando": palette.left_hand_sounding}
    for name, color in graphics.items():
        assert contrast(color, background) >= MINIMUM_CONTRAST, f"{name} {color} contrasta poco con {background}"
    for name, color in texts.items():
        assert contrast(color, background) >= 4.5, f"{name} {color} no se lee sobre {background}"


@pytest.mark.parametrize("palette_name", color_palettes.PALETTE_NAMES)
def test_en_claro_lo_que_suena_resalta_sobre_la_nota_en_reposo(palette_name):
    palette = color_palettes.LIGHT_PALETTES[palette_name]
    for resting, sounding in ((palette.right_hand, palette.right_hand_sounding),
                              (palette.left_hand, palette.left_hand_sounding)):
        assert contrast(sounding, LIGHT_BACKGROUNDS[0]) > contrast(resting, LIGHT_BACKGROUNDS[0])


def test_en_claro_las_piezas_de_la_bateria_conservan_su_orden_de_luminosidad():
    """La paleta estándar separa bombo, redoblante, toms y platos por luminosidad: en claro el orden se mantiene."""
    dark, light = color_palettes.STANDARD_PALETTE.tracks, color_palettes.LIGHT_PALETTES[color_palettes.STANDARD].tracks
    pieces = ("kick", "snare", "toms", "hi_hat", "ride", "crash")
    order = sorted(pieces, key=lambda name: color_palettes.relative_luminance(dark[name]))
    assert sorted(pieces, key=lambda name: color_palettes.relative_luminance(light[name])) == order


def test_el_test_detecta_colores_que_se_confunden():
    """Rojo y verde puros son el caso clásico: con deuteranopía casi no se separan."""
    assert delta_e("#ff0000", "#00ff00", SIMULATIONS["normal"]) > 100
    assert delta_e("#c8501e", "#6e8c1e", SIMULATIONS["deuteranopia"]) < MINIMUM_DELTA_E


def test_la_paleta_estandar_conserva_los_colores_de_siempre():
    standard = color_palettes.STANDARD_PALETTE
    assert (standard.right_hand, standard.left_hand) == ("#fa9b1d", "#56b4e9")
    assert (standard.success, standard.danger, standard.compare) == ("#67d283", "#ec5d4b", "#af95df")
    assert standard.tracks["bass"] == "#52d0b3"
    assert standard.families["fretted"] == "#c5df66"


def test_ambas_paletas_cubren_las_mismas_pistas_y_familias():
    standard, colorblind = color_palettes.STANDARD_PALETTE, color_palettes.COLORBLIND_PALETTE
    assert set(standard.tracks) == set(colorblind.tracks) == set(theme.TRACK_COLORS)
    assert set(standard.families) == set(colorblind.families) == set(theme.FAMILY_COLORS)


def test_el_tema_arranca_con_la_paleta_estandar():
    assert theme.active_palette() == color_palettes.STANDARD
    assert theme.RIGHT_HAND.name() == "#fa9b1d"
    assert theme.TRACK_COLORS["bass"].name() == "#52d0b3"


def test_apply_palette_cambia_los_colores_en_el_mismo_objeto_y_avisa(qapp):
    right_hand = theme.RIGHT_HAND
    bass = theme.TRACK_COLORS["bass"]
    held = theme.RIGHT_HAND_HELD
    notices: list[int] = []
    theme.palette_notifier.changed.connect(lambda: notices.append(1))
    theme.apply_palette(color_palettes.COLORBLIND)
    assert theme.active_palette() == color_palettes.COLORBLIND
    assert right_hand is theme.RIGHT_HAND and right_hand.name() == "#e69f00"
    assert bass is theme.TRACK_COLORS["bass"] and bass.name() == "#009e73"
    assert held.name() == theme.mix_colors(QColor("#E69F00"), theme.SURFACE, 0.4).name()
    assert notices == [1]


def test_volver_a_estandar_deja_los_colores_como_estaban(qapp):
    before = {name: color.name() for name, color in theme.TRACK_COLORS.items()}
    theme.apply_palette(color_palettes.COLORBLIND)
    theme.apply_palette(color_palettes.STANDARD)
    assert {name: color.name() for name, color in theme.TRACK_COLORS.items()} == before
    assert theme.SUCCESS.name() == "#67d283" and theme.DANGER.name() == "#ec5d4b"
