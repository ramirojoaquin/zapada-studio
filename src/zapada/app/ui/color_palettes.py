"""Palettes of the data colors (hands, tracks, instrument families, compare).

`STANDARD` is the usual one and is the default. `COLORBLIND` uses the Okabe and Ito (2008) colors, designed to be
distinguishable with protanopia, deuteranopia and tritanopia: orange E69F00, sky blue 56B4E9, bluish green 009E73,
yellow F0E442, blue 0072B2, vermillion D55E00 and reddish purple CC79A7. What does not fit in those seven (the
Other track, the generic ones and the choirs) goes in light grays and pinks, separated by lightness. They are only
data: `theme.apply_palette` puts them into the theme colors, without restarting.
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
    compare: str  # the violet of the Compare layer and of the closing in the fingerings
    success: str  # open holes and in-tune readings
    danger: str  # uncovered holes and out-of-tune readings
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


# Light theme. The data colors keep their hue and lower their lightness until they contrast with the brand paper
# (graphite 100): hands, compare, tracks and families are graphic elements (WCAG 3:1); hits, errors and the sounding
# notes are also read as text (4.5:1), and what sounds ends up darker than the resting note. The tracks and families of
# the standard palette are told apart in dark by their lightness (the drum pieces, the choirs): in light they are spread
# over the lightness band that reaches 3:1 in the same order, so they are not confused.
LIGHT_BACKGROUND = "#f9f3ef"
GRAPHIC_CONTRAST = 3.0
TEXT_CONTRAST = 4.5
DARKEST_LUMINANCE = 0.04  # the darkest track in light (almost ink, without reaching black)
SOUNDING_CONTRAST_GAIN = 1.4  # what sounds contrasts at least 1.4 times more than the resting note
SEARCH_STEPS = 24

# Okabe-Ito in light: yellow, gray and pink do not reach 3:1 on paper, and darkening them as is brings orange,
# vermillion and yellow together for protanopia. These values come from a search that varies lightness, saturation and
# up to 20 degrees of hue of each color so that every pair seen together has a delta E of 12 or more in each type of
# vision (the same test as in dark) with 3:1 on the paper. Key: the color of the dark palette.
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
    """The same hue and saturation with relative luminance `luminance` (or the closest one below)."""
    low, high = 0.0, 1.0
    for _step in range(SEARCH_STEPS):
        middle = (low + high) / 2
        if relative_luminance(_with_lightness(hex_color, middle)) > luminance:
            high = middle
        else:
            low = middle
    return _with_lightness(hex_color, low)


def contrast_luminance(background: str, minimum: float) -> float:
    """The highest luminance of a dark color that contrasts `minimum` with `background`."""
    return (relative_luminance(background) + 0.05) / minimum - 0.05


def darken_to_contrast(hex_color: str, background: str, minimum: float) -> str:
    """The color as is if it already contrasts `minimum` with `background`; otherwise, darkened just enough."""
    if contrast_ratio(hex_color, background) >= minimum:
        return hex_color.lower()
    return with_luminance(hex_color, contrast_luminance(background, minimum))


def sounding_color(hex_color: str, background: str) -> str:
    """The sounding note in light: darker than at rest and legible as text."""
    minimum = max(TEXT_CONTRAST, contrast_ratio(hex_color, background) * SOUNDING_CONTRAST_GAIN)
    return darken_to_contrast(hex_color, background, minimum)


def spread_luminance(colors: dict[str, str], background: str) -> dict[str, str]:
    """The colors spread over the luminance band that contrasts 3:1 with `background`, in the same lightness order
    they had (the lightest ends up at the 3:1 edge and the darkest, almost ink)."""
    luminances = {name: relative_luminance(value) for name, value in colors.items()}
    darkest, lightest = min(luminances.values()), max(luminances.values())
    ceiling = contrast_luminance(background, GRAPHIC_CONTRAST)
    span = lightest - darkest or 1.0
    return {name: with_luminance(value, DARKEST_LUMINANCE
                                 + (ceiling - DARKEST_LUMINANCE) * (luminances[name] - darkest) / span)
            for name, value in colors.items()}


def light_variant(palette: DataPalette, background: str = LIGHT_BACKGROUND) -> DataPalette:
    """The palette for the light theme, derived from the usual one (see above)."""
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


HIGH_CONTRAST_TEXT = 7.0  # WCAG AAA for text
HIGH_CONTRAST_GRAPHIC = 4.5  # the data colors that are graphics, well above the 3:1 of the usual palettes
CONTRAST_MARGIN = 1.02


def reach_contrast(hex_color: str, background: str, minimum: float) -> str:
    """The color as is if it already contrasts `minimum` with `background`; otherwise, with the same hue, lighter on a
    dark background and darker on a light one, just enough."""
    if contrast_ratio(hex_color, background) >= minimum:
        return hex_color.lower()
    background_luminance = relative_luminance(background)
    if background_luminance < 0.18:
        return with_luminance(hex_color, (minimum * CONTRAST_MARGIN) * (background_luminance + 0.05) - 0.05)
    return with_luminance(hex_color, contrast_luminance(background, minimum * CONTRAST_MARGIN))


def high_contrast_variant(palette: DataPalette, background: str) -> DataPalette:
    """The palette for high contrast: the same hues (so it keeps the standard or colorblind choice) moved just
    enough to contrast 4.5:1 with `background` the hands, tracks and families (graphics) and 7:1 the ones read as
    text (hits and errors, and the sounding notes)."""
    def graphic(value: str) -> str:
        return reach_contrast(value, background, HIGH_CONTRAST_GRAPHIC)

    def text(value: str) -> str:
        return reach_contrast(value, background, HIGH_CONTRAST_TEXT)

    return DataPalette(
        right_hand=graphic(palette.right_hand), left_hand=graphic(palette.left_hand),
        right_hand_sounding=text(palette.right_hand_sounding), left_hand_sounding=text(palette.left_hand_sounding),
        compare_second=graphic(palette.compare_second), compare=graphic(palette.compare),
        success=text(palette.success), danger=text(palette.danger),
        tracks=MappingProxyType({name: graphic(value) for name, value in palette.tracks.items()}),
        families=MappingProxyType({name: graphic(value) for name, value in palette.families.items()}),
    )


def tuned_variant(palette: DataPalette, colors: MappingProxyType, background: str = LIGHT_BACKGROUND) -> DataPalette:
    """The palette with each color replaced by its pair in `colors` (what sounds, as in `sounding_color`)."""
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
