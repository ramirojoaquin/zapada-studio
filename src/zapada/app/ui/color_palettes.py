"""Paletas de los colores de datos (manos, pistas, familias de instrumentos, comparar y aciertos del modo espera).

`STANDARD` es la de siempre y va por omisión. `COLORBLIND` usa los colores de Okabe e Ito (2008), pensados para que se
distingan con protanopía, deuteranopía y tritanopía: naranja E69F00, celeste 56B4E9, verde azulado 009E73, amarillo
F0E442, azul 0072B2, bermellón D55E00 y púrpura rojizo CC79A7. Lo que no cabe en esos siete (la pista Otras, lo genérico
y los coros) va en grises y rosas claros, separados por luminosidad. Son solo datos: `theme.apply_palette` los pone en
los colores del tema, sin reiniciar.
"""
from __future__ import annotations

import colorsys
from dataclasses import dataclass
from types import MappingProxyType

STANDARD = "standard"
COLORBLIND = "colorblind"
PALETTE_NAMES = (STANDARD, COLORBLIND)


@dataclass(frozen=True)
class DataPalette:
    right_hand: str
    left_hand: str
    right_hand_sounding: str
    left_hand_sounding: str
    compare_second: str
    compare: str  # el violeta de la capa de Comparar y del cierre en las digitaciones
    success: str  # aciertos del modo espera y agujeros abiertos
    danger: str  # errores del modo espera y agujeros sin cubrir
    tracks: MappingProxyType
    families: MappingProxyType


STANDARD_PALETTE = DataPalette(
    right_hand="#fa9b1d", left_hand="#56b4e9", right_hand_sounding="#ffbf7f",
    left_hand_sounding="#7bcdfe",
    compare_second="#56b4e9", compare="#af95df", success="#67d283", danger="#ec5d4b",
    tracks=MappingProxyType({
        "vocals": "#e170a0", "lead_vocals": "#e170a0", "backing_vocals": "#f09ebe", "drums": "#7679de",
        "kick": "#6061c3", "snare": "#7679de", "toms": "#6b6dd0", "hi_hat": "#bcc1eb", "ride": "#a2a8e7",
        "crash": "#cfd2ed", "bass": "#52d0b3", "guitar": "#c5df66", "piano": "#f1eae3", "other": "#7e726a",
    }),
    families=MappingProxyType({
        "keyboard": "#f1eae3", "fretted": "#c5df66", "bowed": "#ed756e", "woodwind": "#f49752", "brass": "#f4d660",
        "harmonica": "#8ec5ec", "percussion": "#7679de", "voice": "#e170a0", "generic": "#7e726a",
    }),
)

COLORBLIND_PALETTE = DataPalette(
    right_hand="#E69F00", left_hand="#56B4E9", right_hand_sounding="#F6C45A", left_hand_sounding="#A5D6F3",
    compare_second="#CC79A7", compare="#CC79A7", success="#009E73", danger="#D55E00",
    tracks=MappingProxyType({
        "vocals": "#CC79A7", "lead_vocals": "#CC79A7", "backing_vocals": "#F7A8CF",
        "drums": "#0072B2", "kick": "#0072B2", "snare": "#D55E00", "toms": "#E69F00",
        "hi_hat": "#F0E442", "ride": "#56B4E9", "crash": "#e8eaef",
        "bass": "#009E73", "guitar": "#F0E442", "piano": "#e8eaef", "other": "#5d6571",
    }),
    families=MappingProxyType({
        "keyboard": "#e8eaef", "fretted": "#009E73", "bowed": "#D55E00", "woodwind": "#E69F00", "brass": "#F0E442",
        "harmonica": "#56B4E9", "percussion": "#0072B2", "voice": "#CC79A7", "generic": "#5d6571",
    }),
)

PALETTES = MappingProxyType({STANDARD: STANDARD_PALETTE, COLORBLIND: COLORBLIND_PALETTE})


# Tema claro. Los colores de datos conservan su tono y bajan la luminosidad hasta contrastar con el papel de la marca
# (graphite 100): las manos, comparar, las pistas y las familias son elementos gráficos (3:1 de WCAG); aciertos, errores
# y las notas que suenan también se leen como texto (4,5:1), y lo que suena queda más oscuro que la nota en reposo.
# Las pistas y familias de la paleta estándar se distinguen en oscuro por su luminosidad (las piezas de la batería, los
# coros): en claro se reparten en la franja de luminosidad que llega a 3:1 en el mismo orden, para no confundirse.
LIGHT_BACKGROUND = "#f9f3ef"
GRAPHIC_CONTRAST = 3.0
TEXT_CONTRAST = 4.5
DARKEST_LUMINANCE = 0.04  # la pista más oscura en claro (casi tinta, sin llegar al negro)
SOUNDING_CONTRAST_GAIN = 1.4  # lo que suena contrasta al menos 1,4 veces más que la nota en reposo
SEARCH_STEPS = 24

# Okabe-Ito en claro: el amarillo, el gris y el rosa no llegan a 3:1 sobre papel, y oscurecerlos sin más junta el
# naranja, el bermellón y el amarillo para la protanopia. Estos valores salen de una búsqueda que corre luminosidad,
# saturación y hasta 20° de tono de cada color para que todo par que se ve junto tenga delta E de 12 o más en cada
# tipo de visión (la misma prueba que en oscuro) con 3:1 sobre el papel. Clave: el color de la paleta oscura.
COLORBLIND_LIGHT_COLORS = MappingProxyType({
    "#0072b2": "#0067b2", "#009e73": "#007f5d", "#56b4e9": "#1c94d8", "#5d6571": "#5c6070", "#cc79a7": "#d16881",
    "#d55e00": "#8f3400", "#e69f00": "#926600", "#e8eaef": "#848da6", "#f0e442": "#998f0c", "#f7a8cf": "#e44e99",
})


def relative_luminance(hex_color: str) -> float:
    channels = [int(hex_color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(first: str, second: str) -> float:
    lighter, darker = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def _hls(hex_color: str) -> tuple[float, float, float]:
    return colorsys.rgb_to_hls(*(int(hex_color[index:index + 2], 16) / 255 for index in (1, 3, 5)))


def _with_lightness(hex_color: str, lightness: float) -> str:
    hue, _lightness, saturation = _hls(hex_color)
    return "#" + "".join(f"{round(channel * 255):02x}" for channel in colorsys.hls_to_rgb(hue, lightness, saturation))


def with_luminance(hex_color: str, luminance: float) -> str:
    """El mismo tono y saturación con la luminancia relativa `luminance` (o la más cercana por debajo)."""
    low, high = 0.0, 1.0
    for _step in range(SEARCH_STEPS):
        middle = (low + high) / 2
        if relative_luminance(_with_lightness(hex_color, middle)) > luminance:
            high = middle
        else:
            low = middle
    return _with_lightness(hex_color, low)


def contrast_luminance(background: str, minimum: float) -> float:
    """La luminancia más alta de un color oscuro que contrasta `minimum` con `background`."""
    return (relative_luminance(background) + 0.05) / minimum - 0.05


def darken_to_contrast(hex_color: str, background: str, minimum: float) -> str:
    """El color tal cual si ya contrasta `minimum` con `background`; si no, oscurecido lo justo."""
    if contrast_ratio(hex_color, background) >= minimum:
        return hex_color.lower()
    return with_luminance(hex_color, contrast_luminance(background, minimum))


def sounding_color(hex_color: str, background: str) -> str:
    """La nota que suena en claro: más oscura que en reposo y legible como texto."""
    minimum = max(TEXT_CONTRAST, contrast_ratio(hex_color, background) * SOUNDING_CONTRAST_GAIN)
    return darken_to_contrast(hex_color, background, minimum)


def spread_luminance(colors: dict[str, str], background: str) -> dict[str, str]:
    """Los colores repartidos en la franja de luminancia que contrasta 3:1 con `background`, en el mismo orden de
    luminosidad que tenían (el más claro queda en el borde de 3:1 y el más oscuro, casi tinta)."""
    luminances = {name: relative_luminance(value) for name, value in colors.items()}
    darkest, lightest = min(luminances.values()), max(luminances.values())
    ceiling = contrast_luminance(background, GRAPHIC_CONTRAST)
    span = lightest - darkest or 1.0
    return {name: with_luminance(value, DARKEST_LUMINANCE
                                 + (ceiling - DARKEST_LUMINANCE) * (luminances[name] - darkest) / span)
            for name, value in colors.items()}


def light_variant(palette: DataPalette, background: str = LIGHT_BACKGROUND) -> DataPalette:
    """La paleta para el tema claro, derivada de la de siempre (ver arriba)."""
    def graphic(value: str) -> str:
        return darken_to_contrast(value, background, GRAPHIC_CONTRAST)

    def text(value: str) -> str:
        return darken_to_contrast(value, background, TEXT_CONTRAST)

    together = {f"track:{name}": value for name, value in palette.tracks.items()}
    together.update({f"family:{name}": value for name, value in palette.families.items()})
    spread = spread_luminance(together, background)
    return DataPalette(
        right_hand=graphic(palette.right_hand), left_hand=graphic(palette.left_hand),
        right_hand_sounding=sounding_color(graphic(palette.right_hand), background),
        left_hand_sounding=sounding_color(graphic(palette.left_hand), background),
        compare_second=graphic(palette.compare_second), compare=graphic(palette.compare),
        success=text(palette.success), danger=text(palette.danger),
        tracks=MappingProxyType({name: spread[f"track:{name}"] for name in palette.tracks}),
        families=MappingProxyType({name: spread[f"family:{name}"] for name in palette.families}),
    )


def tuned_variant(palette: DataPalette, colors: MappingProxyType, background: str = LIGHT_BACKGROUND) -> DataPalette:
    """La paleta con cada color cambiado por su par de `colors` (lo que suena, como en `sounding_color`)."""
    def tuned(value: str) -> str:
        return colors[value.lower()]

    return DataPalette(
        right_hand=tuned(palette.right_hand), left_hand=tuned(palette.left_hand),
        right_hand_sounding=sounding_color(tuned(palette.right_hand), background),
        left_hand_sounding=sounding_color(tuned(palette.left_hand), background),
        compare_second=tuned(palette.compare_second), compare=tuned(palette.compare),
        success=tuned(palette.success), danger=tuned(palette.danger),
        tracks=MappingProxyType({name: tuned(value) for name, value in palette.tracks.items()}),
        families=MappingProxyType({name: tuned(value) for name, value in palette.families.items()}),
    )


LIGHT_PALETTES = MappingProxyType({
    STANDARD: light_variant(STANDARD_PALETTE),
    COLORBLIND: tuned_variant(COLORBLIND_PALETTE, COLORBLIND_LIGHT_COLORS),
})
