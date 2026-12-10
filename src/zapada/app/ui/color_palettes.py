"""Paletas de los colores de datos (manos, pistas, familias de instrumentos, comparar y aciertos del modo espera).

`STANDARD` es la de siempre y va por omisión. `COLORBLIND` usa los colores de Okabe e Ito (2008), pensados para que se
distingan con protanopía, deuteranopía y tritanopía: naranja E69F00, celeste 56B4E9, verde azulado 009E73, amarillo
F0E442, azul 0072B2, bermellón D55E00 y púrpura rojizo CC79A7. Lo que no cabe en esos siete (la pista Otras, lo genérico
y los coros) va en grises y rosas claros, separados por luminosidad. Son solo datos: `theme.apply_palette` los pone en
los colores del tema, sin reiniciar.
"""
from __future__ import annotations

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
