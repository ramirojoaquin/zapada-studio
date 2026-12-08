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
    right_hand="#f5a524", left_hand="#38bdf8", right_hand_sounding="#ffc766", left_hand_sounding="#7dd3fc",
    compare_second="#38bdf8", compare="#a78bfa", success="#4ade80", danger="#f87171",
    tracks=MappingProxyType({
        "vocals": "#f472b6", "lead_vocals": "#f472b6", "backing_vocals": "#f9a8d4",
        "drums": "#a78bfa", "kick": "#7c3aed", "snare": "#a78bfa", "toms": "#8b5cf6",
        "hi_hat": "#ddd6fe", "ride": "#c4b5fd", "crash": "#ede9fe",
        "bass": "#2dd4bf", "guitar": "#a3e635", "piano": "#e8eaef", "other": "#94a3b8",
    }),
    families=MappingProxyType({
        "keyboard": "#e8eaef", "fretted": "#a3e635", "bowed": "#f87171", "woodwind": "#fb923c", "brass": "#fde047",
        "harmonica": "#93c5fd", "percussion": "#a78bfa", "voice": "#f472b6", "generic": "#94a3b8",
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
