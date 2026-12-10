"""Tokens de diseño (colores, espaciado, radios, tipografía, tiempos) y la hoja de estilo completa de la app.

Dos temas, oscuro (superficies tostadas casi negras en capas) y claro (el papel cálido de la marca), con un único
acento ámbar (mano derecha) y celeste para la mano izquierda. Toda la interfaz toma los valores de acá: no hay colores
sueltos en los widgets. Cada color es un objeto propio que `apply_theme` cambia en el lugar, así lo que ya lo
referencia (vistas, pintores, constantes de los visores que son alias de estos) lo toma sin reiniciar.
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app.ui import color_palettes
from zapada.app.ui.theme_images import write_indicator_marks, write_spin_arrows

DARK = "dark"
LIGHT = "light"
SYSTEM = "system"
THEMES = (DARK, LIGHT)
THEME_CHOICES = (SYSTEM, DARK, LIGHT)

# Cada token: (oscuro, claro), como "#rrggbb" o (r, g, b, a). Los del oscuro son los de siempre; los del claro siguen
# los tokens semánticos de la marca (assets/brand/tokens/tokens.json, `semantic.light`): papel graphite 100, tinta
# graphite 950, enlaces y acento como texto en amber 700 y estructura en sky 700.
INK = (27, 23, 21)  # la tinta del claro, para líneas y sombras translúcidas
THEME_TOKENS: dict[str, tuple[str | tuple[int, ...], str | tuple[int, ...]]] = {
    # Superficies, de la más profunda a la más elevada.
    "BACKGROUND": ("#14100d", "#f9f3ef"),
    "SURFACE": ("#1a1613", "#fef9f5"),
    "SURFACE_RAISED": ("#211d1a", "#ffffff"),
    "SURFACE_HOVER": ("#292421", "#eee8e4"),
    "SURFACE_PRESSED": ("#302c28", "#e4ded9"),
    "OVERLAY": ((20, 16, 13, 214), (249, 243, 239, 224)),
    "BORDER": ("#2a2522", "#e2ddd9"),
    "BORDER_STRONG": ("#3e3936", "#c8c3bf"),
    # Texto (contraste AA sobre BACKGROUND y SURFACE en los dos temas).
    "TEXT": ("#eee8e4", "#1b1715"),
    "TEXT_MUTED": ("#afaaa5", "#56524e"),
    "TEXT_FAINT": ("#847f7b", "#6d6864"),
    "TEXT_DISABLED": ((175, 170, 165, 90), (86, 82, 78, 90)),  # lo apagado de verdad: el gris a ~35 % de opacidad
    # Acento y estados. El ámbar de relleno es el mismo en los dos temas (con texto oscuro encima); como texto,
    # borde de foco o ícono marcado, en claro va el amber 700 (ACCENT_TEXT), que contrasta 4,5:1 con el papel.
    "ACCENT": ("#fa9b1d", "#fa9b1d"),
    "ACCENT_HOVER": ("#ffb15f", "#ffb15f"),
    "ACCENT_PRESSED": ("#de8705", "#de8705"),
    "ACCENT_SOFT": ((250, 155, 29, 36), (250, 155, 29, 46)),
    "ACCENT_TEXT": ("#fa9b1d", "#a16002"),
    "ON_ACCENT": ("#1d1105", "#1d1105"),
    "SKY": ("#56b4e9", "#0277a9"),
    "PLAYHEAD": ("#fcf9f7", "#1b1715"),
    "DOWNBEAT_COLOR": ((175, 149, 223, 190), (112, 84, 170, 170)),
    "LOOP_FILL": ((250, 155, 29, 46), (250, 155, 29, 60)),
    # Piano roll y teclado.
    "ROLL_WHITE_ROW": ("#191411", "#fcf7f3"),
    "ROLL_BLACK_ROW": ("#14100d", "#f3ede8"),
    "ROLL_OCTAVE_LINE": ("#2a2522", "#e2ddd9"),
    "ROLL_GRID": ((255, 255, 255, 18), (*INK, 20)),
    "KEY_WHITE": ("#eee7e0", "#fffdfb"),
    "KEY_WHITE_SHADE": ("#d3cdc6", "#e2ddd9"),
    "KEY_BLACK": ("#1b1714", "#2a2522"),
    "KEY_BLACK_TOP": ("#433e3b", "#4d4743"),
    "KEY_EDGE": ("#0a0807", "#141110"),
    "KEY_FALLBOARD": ("#000000", "#d9d2cc"),
    "KEY_FALLBOARD_EDGE": ("#0a0807", "#bdb6af"),
    "KEY_LABEL": ("#847f7b", "#6d6864"),
    "KEY_GUIDE": ((255, 255, 255, 26), (*INK, 22)),
    "KEY_MEASURE_LINE": ((255, 255, 255, 44), (*INK, 44)),
    "LANE_BLACK": ((0, 0, 0, 70), (*INK, 14)),
    "HANDLE_OUTLINE": ((0, 0, 0, 160), (249, 243, 239, 200)),
    "HANDLE_GRIP": ("#14161c", "#f9f3ef"),
    # Líneas y sombras de los visores, de la más tenue a la más marcada.
    "GRID_FAINT": ((255, 255, 255, 8), (*INK, 10)),
    "GRID_SOFT": ((255, 255, 255, 22), (*INK, 24)),
    "GRID_LINE": ((255, 255, 255, 34), (*INK, 40)),
    "GRID_STRONG": ((255, 255, 255, 60), (*INK, 64)),
    "PAST_SHADE": ((20, 16, 13, 140), (249, 243, 239, 150)),
    "OUT_OF_RANGE_SHADE": ((0, 0, 0, 90), (*INK, 26)),
    "KEY_SEPARATOR": ((0, 0, 0, 40), (*INK, 30)),
    "PITCH_CURVE": ((232, 234, 239, 200), (*INK, 190)),
    # Cuerdas y tablatura.
    "STRING_LINE": ((154, 161, 174, 190), (110, 104, 98, 200)),
    "FRET": ("#443f3b", "#bdb6af"),
    "FRETLESS_LINE": ((61, 67, 80, 90), (110, 104, 98, 70)),
    "FRETBOARD": ("#1b1714", "#efe6dc"),
    "INLAY": ("#302c28", "#d6cdc4"),
    "TAB_LINE": ("#524c48", "#b9b2ab"),
    # Batería dibujada.
    "DRUM_SHELL": ("#2b2623", "#d9d1ca"),
    "DRUM_HEAD": ("#443e3a", "#efe9e3"),
    "DRUM_CYMBAL": ("#5b5340", "#d8c58f"),
    "DRUM_STAND": ("#524c48", "#a59d96"),
    # Vista multipista: carriles, regla, acordes y secciones.
    "LANE_BACKGROUND": ("#17130f", "#fcf7f3"),
    "LANE_BACKGROUND_ODD": ("#18140f", "#f9f3ee"),
    "LANE_SELECTED": ("#1e1a17", "#f3ece6"),
    "LANE_MINE": ("#16150f", "#fdf3e6"),
    "LANE_OPEN_FILL": ((250, 155, 29, 26), (250, 155, 29, 40)),
    "LANE_MEASURE_LINE": ((175, 149, 223, 46), (112, 84, 170, 46)),
    "LANE_LOOP_FILL": ((250, 155, 29, 14), (250, 155, 29, 22)),
    "LOOP_EDGE": ((250, 155, 29, 140), (161, 96, 2, 170)),
    "DRUM_LABEL_BACKGROUND": ((20, 23, 28, 217), (254, 249, 245, 224)),
    "BADGE_FILL": ((250, 155, 29, 41), (250, 155, 29, 60)),
    "NOTE_GLOW": ("#ffffff", "#1b1715"),  # lo que suena se aclara en oscuro y se oscurece en claro
    "ANNOTATION": ((96, 165, 250, 255), (2, 119, 169, 255)),
    "ANNOTATION_FILL": ((96, 165, 250, 64), (2, 119, 169, 48)),
    "CHORD_CELL": ((255, 255, 255, 11), (*INK, 10)),
    "CHORD_CELL_ODD": ((255, 255, 255, 6), (*INK, 5)),
    "CHORD_CELL_CURRENT": ((250, 155, 29, 31), (250, 155, 29, 46)),
    "SECTION_1": ((96, 165, 250, 52), (96, 165, 250, 70)),
    "SECTION_2": ((52, 211, 153, 52), (52, 211, 153, 70)),
    "SECTION_3": ((244, 114, 182, 52), (244, 114, 182, 70)),
    "SECTION_4": ((175, 149, 223, 52), (175, 149, 223, 70)),
    "SECTION_5": ((251, 191, 36, 52), (251, 191, 36, 70)),
    "SECTION_6": ((236, 93, 75, 52), (236, 93, 75, 70)),
}


def _color(value: str | tuple[int, ...]) -> QColor:
    return QColor(value) if isinstance(value, str) else QColor(*value)


_tokens: dict[str, QColor] = {name: _color(dark) for name, (dark, _light) in THEME_TOKENS.items()}

BACKGROUND = _tokens["BACKGROUND"]
SURFACE = _tokens["SURFACE"]
SURFACE_RAISED = _tokens["SURFACE_RAISED"]
SURFACE_HOVER = _tokens["SURFACE_HOVER"]
SURFACE_PRESSED = _tokens["SURFACE_PRESSED"]
OVERLAY = _tokens["OVERLAY"]
BORDER = _tokens["BORDER"]
BORDER_STRONG = _tokens["BORDER_STRONG"]
TEXT = _tokens["TEXT"]
TEXT_MUTED = _tokens["TEXT_MUTED"]
TEXT_FAINT = _tokens["TEXT_FAINT"]
TEXT_DISABLED = _tokens["TEXT_DISABLED"]
ACCENT = _tokens["ACCENT"]
ACCENT_HOVER = _tokens["ACCENT_HOVER"]
ACCENT_PRESSED = _tokens["ACCENT_PRESSED"]
ACCENT_SOFT = _tokens["ACCENT_SOFT"]
ACCENT_TEXT = _tokens["ACCENT_TEXT"]
ON_ACCENT = _tokens["ON_ACCENT"]
SKY = _tokens["SKY"]
PLAYHEAD = _tokens["PLAYHEAD"]
DOWNBEAT_COLOR = _tokens["DOWNBEAT_COLOR"]
LOOP_FILL = _tokens["LOOP_FILL"]
ROLL_WHITE_ROW = _tokens["ROLL_WHITE_ROW"]
ROLL_BLACK_ROW = _tokens["ROLL_BLACK_ROW"]
ROLL_OCTAVE_LINE = _tokens["ROLL_OCTAVE_LINE"]
ROLL_GRID = _tokens["ROLL_GRID"]
KEY_WHITE = _tokens["KEY_WHITE"]
KEY_WHITE_SHADE = _tokens["KEY_WHITE_SHADE"]
KEY_BLACK = _tokens["KEY_BLACK"]
KEY_BLACK_TOP = _tokens["KEY_BLACK_TOP"]
KEY_EDGE = _tokens["KEY_EDGE"]
KEY_FALLBOARD = _tokens["KEY_FALLBOARD"]
KEY_FALLBOARD_EDGE = _tokens["KEY_FALLBOARD_EDGE"]
KEY_LABEL = _tokens["KEY_LABEL"]
KEY_GUIDE = _tokens["KEY_GUIDE"]
KEY_MEASURE_LINE = _tokens["KEY_MEASURE_LINE"]
LANE_BLACK = _tokens["LANE_BLACK"]
HANDLE_OUTLINE = _tokens["HANDLE_OUTLINE"]
HANDLE_GRIP = _tokens["HANDLE_GRIP"]
GRID_FAINT = _tokens["GRID_FAINT"]
GRID_SOFT = _tokens["GRID_SOFT"]
GRID_LINE = _tokens["GRID_LINE"]
GRID_STRONG = _tokens["GRID_STRONG"]
PAST_SHADE = _tokens["PAST_SHADE"]
OUT_OF_RANGE_SHADE = _tokens["OUT_OF_RANGE_SHADE"]
KEY_SEPARATOR = _tokens["KEY_SEPARATOR"]
PITCH_CURVE = _tokens["PITCH_CURVE"]
STRING_LINE = _tokens["STRING_LINE"]
FRET = _tokens["FRET"]
FRETLESS_LINE = _tokens["FRETLESS_LINE"]
FRETBOARD = _tokens["FRETBOARD"]
INLAY = _tokens["INLAY"]
TAB_LINE = _tokens["TAB_LINE"]
DRUM_SHELL = _tokens["DRUM_SHELL"]
DRUM_HEAD = _tokens["DRUM_HEAD"]
DRUM_CYMBAL = _tokens["DRUM_CYMBAL"]
DRUM_STAND = _tokens["DRUM_STAND"]
LANE_BACKGROUND = _tokens["LANE_BACKGROUND"]
LANE_BACKGROUND_ODD = _tokens["LANE_BACKGROUND_ODD"]
LANE_SELECTED = _tokens["LANE_SELECTED"]
LANE_MINE = _tokens["LANE_MINE"]
LANE_OPEN_FILL = _tokens["LANE_OPEN_FILL"]
LANE_MEASURE_LINE = _tokens["LANE_MEASURE_LINE"]
LANE_LOOP_FILL = _tokens["LANE_LOOP_FILL"]
LOOP_EDGE = _tokens["LOOP_EDGE"]
DRUM_LABEL_BACKGROUND = _tokens["DRUM_LABEL_BACKGROUND"]
BADGE_FILL = _tokens["BADGE_FILL"]
NOTE_GLOW = _tokens["NOTE_GLOW"]
ANNOTATION = _tokens["ANNOTATION"]
ANNOTATION_FILL = _tokens["ANNOTATION_FILL"]
CHORD_CELL = _tokens["CHORD_CELL"]
CHORD_CELL_ODD = _tokens["CHORD_CELL_ODD"]
CHORD_CELL_CURRENT = _tokens["CHORD_CELL_CURRENT"]
SECTION_COLORS = tuple(_tokens[f"SECTION_{index}"] for index in range(1, 7))

# Iguales en los dos temas: el velo negro sobre las tapas de la biblioteca y los mensajes sobre el video, y la tinta
# de los textos que van sobre un color de datos (los puntos de las cuerdas).
SCRIM = QColor(0, 0, 0, 170)
SCRIM_SOFT = QColor(0, 0, 0, 150)
ON_DATA = QColor("#10130c")

# Colores de datos (manos, fuentes, comparar, pistas, familias, aciertos y errores): objetos propios que
# `apply_palette` y `apply_theme` cambian en el lugar con la paleta de datos elegida y su variante del tema.
DANGER = QColor("#ec5d4b")
SUCCESS = QColor("#67d283")
VIOLET = QColor("#af95df")
ACCENT_WARM = ACCENT
RIGHT_HAND = QColor(ACCENT)
LEFT_HAND = QColor("#56b4e9")
RIGHT_HAND_SOUNDING = QColor("#ffbf7f")
LEFT_HAND_SOUNDING = QColor("#7bcdfe")
SOURCE_COLORS = {
    "audio": RIGHT_HAND,
    "notation": RIGHT_HAND,
    "omr": RIGHT_HAND,
    "midi": RIGHT_HAND,
}
COMPARE_SECOND_COLOR = QColor("#56b4e9")

# Pistas del mezclador: un color por pista, el mismo en el panel Pistas, Yo toco y el encabezado. Las piezas de la
# batería van en violetas y los coros en el rosa claro de la voz.
TRACK_COLORS = {
    "vocals": QColor("#e170a0"), "lead_vocals": QColor("#e170a0"), "backing_vocals": QColor("#f09ebe"),
    "drums": QColor("#7679de"), "kick": QColor("#6061c3"), "snare": QColor("#7679de"), "toms": QColor("#6b6dd0"),
    "hi_hat": QColor("#bcc1eb"), "ride": QColor("#a2a8e7"), "crash": QColor("#cfd2ed"),
    "bass": QColor("#52d0b3"), "guitar": QColor("#c5df66"), "piano": QColor("#f1eae3"), "other": QColor("#7e726a"),
}
# Familias del catálogo de instrumentos en Yo toco.
FAMILY_COLORS = {
    "keyboard": QColor("#f1eae3"), "fretted": QColor("#c5df66"), "bowed": QColor("#ed756e"),
    "woodwind": QColor("#f49752"), "brass": QColor("#f4d660"), "harmonica": QColor("#8ec5ec"),
    "percussion": QColor("#7679de"), "voice": QColor("#e170a0"), "generic": QColor("#7e726a"),
}
TRACK_METER_HEIGHT = 3

# Espaciado (grilla de 4 y 8 px), radios y tamaños.
SPACE_1 = 4
SPACE_2 = 8
SPACE_3 = 12
SPACE_4 = 16
SPACE_5 = 24
SPACE_6 = 32
RADIUS = 8
RADIUS_SMALL = 6
ICON_SIZE = 18
ICON_BUTTON_SIZE = 34
HEADER_HEIGHT = 52
RAIL_WIDTH = 52
SIDEBAR_WIDTH = 340

# Tipografía.
FONT_FAMILY = "Inter"
DISPLAY_FONT_FAMILY = "Inter Display"  # la variante de Inter para tamaños grandes (símbolo del acorde, datos)
FONT_SIZE = 13
FONT_SIZE_SMALL = 12
FONT_SIZE_CAPTION = 11
FONT_SIZE_TITLE = 15
FONT_SIZE_DISPLAY = 22

# Movimiento (milisegundos).
DURATION_FAST = 120
DURATION_BASE = 180
DURATION_SLOW = 240
OVERLAY_HIDE_DELAY_MS = 2500


def rgba(color: QColor) -> str:
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {color.alpha()})"


def mix_colors(color: QColor, base: QColor, amount: float) -> QColor:
    """`color` puesto con opacidad `amount` sobre `base`, como color opaco."""
    return QColor(*(round(top * amount + bottom * (1 - amount))
                    for top, bottom in zip(color.getRgb()[:3], base.getRgb()[:3], strict=False)))


# Notas que solo sostiene el pedal derecho: la cabeza lleva el color de la mano al 40 % sobre la superficie y el
# nombre de la nota al 70 % (más apagado que una nota tocada, pero legible).
RIGHT_HAND_HELD = mix_colors(RIGHT_HAND, SURFACE, 0.4)
LEFT_HAND_HELD = mix_colors(LEFT_HAND, SURFACE, 0.4)
RIGHT_HAND_HELD_TEXT = mix_colors(RIGHT_HAND, SURFACE, 0.7)
LEFT_HAND_HELD_TEXT = mix_colors(LEFT_HAND, SURFACE, 0.7)
TEXT_HELD = mix_colors(TEXT, SURFACE, 0.7)


def _refresh_held_colors() -> None:
    """Los tonos apagados se rehacen con los colores vigentes (en el mismo objeto)."""
    for held, top, amount in ((RIGHT_HAND_HELD, RIGHT_HAND, 0.4), (LEFT_HAND_HELD, LEFT_HAND, 0.4),
                              (RIGHT_HAND_HELD_TEXT, RIGHT_HAND, 0.7), (LEFT_HAND_HELD_TEXT, LEFT_HAND, 0.7),
                              (TEXT_HELD, TEXT, 0.7)):
        held.setRgb(mix_colors(top, SURFACE, amount).rgb())


class _PaletteNotifier(QObject):
    """Avisa a las vistas que guardaron un color (íconos, estilos, caches) que la paleta de datos o el tema
    cambiaron."""

    changed = Signal()


palette_notifier = _PaletteNotifier()
_active_palette = color_palettes.STANDARD
_active_theme = DARK
_theme_choice = DARK
_is_following_system = False
_revision = 0


def revision() -> int:
    """Sube con cada cambio de tema o de paleta: las cachés de dibujo que pintan con tokens la suman a su clave."""
    return _revision


def active_palette() -> str:
    return _active_palette


def active_theme() -> str:
    """El tema que se ve (DARK o LIGHT), ya resuelto si se eligió seguir al sistema."""
    return _active_theme


def theme_choice() -> str:
    """Lo elegido en Ajustes (THEME_CHOICES)."""
    return _theme_choice


def is_light() -> bool:
    return _active_theme == LIGHT


def _set_data_colors(name: str) -> None:
    palettes = color_palettes.LIGHT_PALETTES if is_light() else color_palettes.PALETTES
    palette = palettes[name]
    targets = [(RIGHT_HAND, palette.right_hand), (LEFT_HAND, palette.left_hand),
               (RIGHT_HAND_SOUNDING, palette.right_hand_sounding), (LEFT_HAND_SOUNDING, palette.left_hand_sounding),
               (COMPARE_SECOND_COLOR, palette.compare_second), (VIOLET, palette.compare),
               (SUCCESS, palette.success), (DANGER, palette.danger)]
    targets.extend((TRACK_COLORS[track], value) for track, value in palette.tracks.items())
    targets.extend((FAMILY_COLORS[family], value) for family, value in palette.families.items())
    for color, value in targets:
        color.setRgb(QColor(value).rgb())
    _refresh_held_colors()
    global _revision
    _revision += 1


def apply_palette(name: str) -> None:
    """Pone la paleta de datos `name` (color_palettes.PALETTE_NAMES), en su variante del tema vigente, en los colores
    del tema y avisa del cambio."""
    global _active_palette
    _set_data_colors(name)
    _active_palette = name
    palette_notifier.changed.emit()


def system_theme() -> str:
    """El tema del sistema (`QStyleHints.colorScheme`); si el sistema no dice, oscuro, el de siempre."""
    scheme = QGuiApplication.styleHints().colorScheme()
    return LIGHT if scheme == Qt.ColorScheme.Light else DARK


def resolve_theme(choice: str) -> str:
    return system_theme() if choice == SYSTEM else choice


def apply_theme(choice: str, application: QApplication | None = None) -> None:
    """Pone el tema `choice` (THEME_CHOICES) en vivo: cambia cada token en el mismo objeto, la variante de la paleta
    de datos, la paleta de Qt y la hoja de estilo, repinta todo y avisa por `palette_notifier`. Con SYSTEM sigue los
    cambios del sistema mientras siga elegido."""
    global _active_theme, _theme_choice, _is_following_system
    application = application or QApplication.instance()
    if choice not in THEME_CHOICES:
        raise ValueError(f"Tema desconocido: {choice}")
    _theme_choice = choice
    _active_theme = resolve_theme(choice)
    if not _is_following_system:
        QGuiApplication.styleHints().colorSchemeChanged.connect(_follow_system_scheme)
        _is_following_system = True
    index = THEMES.index(_active_theme)
    for name, values in THEME_TOKENS.items():
        _tokens[name].setRgba(_color(values[index]).rgba())
    _set_data_colors(_active_palette)
    _apply_to_application(application)
    palette_notifier.changed.emit()
    for widget in application.allWidgets():
        widget.update()


def _follow_system_scheme(_scheme: Qt.ColorScheme) -> None:
    if _theme_choice == SYSTEM and resolve_theme(SYSTEM) != _active_theme:
        apply_theme(SYSTEM)


def value_color(is_default: bool) -> QColor:
    """Un valor de control: apagado en su valor por omisión y en el acento (como texto) cuando se cambió."""
    return TEXT_MUTED if is_default else ACCENT_TEXT


def with_alpha(color: QColor, alpha: int) -> QColor:
    result = QColor(color)
    result.setAlpha(alpha)
    return result


def ui_font(pixel_size: int = FONT_SIZE, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont(FONT_FAMILY)
    font.setPixelSize(pixel_size)
    font.setWeight(weight)
    return font


def display_font(pixel_size: int, weight: QFont.Weight = QFont.Weight.Medium) -> QFont:
    """Inter Display para textos grandes, con cifras tabulares."""
    font = QFont(DISPLAY_FONT_FAMILY)
    font.setPixelSize(pixel_size)
    font.setWeight(weight)
    font.setFeature(QFont.Tag("tnum"), 1)
    return font


def tabular_font(pixel_size: int = FONT_SIZE, weight: QFont.Weight = QFont.Weight.Medium) -> QFont:
    """Inter con cifras tabulares: los tiempos y números no bailan al cambiar."""
    font = ui_font(pixel_size, weight)
    font.setFeature(QFont.Tag("tnum"), 1)
    return font


class _StyleBinding(QObject):
    """La hoja de estilo propia de un widget armada con los tokens: se rehace con cada cambio de tema o paleta. Es
    hija del widget, así la conexión se corta sola cuando el widget se destruye."""

    def __init__(self, widget: QWidget, build: Callable[[], str]) -> None:
        super().__init__(widget)
        self.widget = widget
        self.build = build
        palette_notifier.changed.connect(self.apply)
        self.apply()

    def apply(self) -> None:
        self.widget.setStyleSheet(self.build())


def bind_style_sheet(widget: QWidget, build: Callable[[], str]) -> None:
    """Pone en `widget` la hoja que arma `build` y la vuelve a armar cuando cambian el tema o la paleta (reemplaza la
    atadura anterior del mismo widget)."""
    previous = widget.findChild(_StyleBinding, options=Qt.FindChildOption.FindDirectChildrenOnly)
    if previous is not None:
        palette_notifier.changed.disconnect(previous.apply)
        previous.setParent(None)
        previous.deleteLater()
    _StyleBinding(widget, build)


def style_label(label, font: QFont, color: QColor | Callable[[], QColor], extra_rules: str = "") -> None:
    """Fuente y color de un QLabel que no usa la letra de la hoja de estilos: la regla general `*` le ganaría a
    setFont, así que la familia, el tamaño y el peso van también en su propia hoja (el espaciado y las cifras
    tabulares quedan del QFont). El color es un token (o una función que lo calcula con los tokens): la hoja se rehace
    cuando cambia el tema."""
    label.setFont(font)

    def build() -> str:
        current = color() if callable(color) else color
        return (f'font-family: "{font.family()}"; font-size: {font.pixelSize()}px; '
                f"font-weight: {font.weight().value}; color: {current.name()}; {extra_rules}")

    bind_style_sheet(label, build)


def build_style_sheet() -> str:
    arrows = write_spin_arrows(TEXT_MUTED)
    marks = write_indicator_marks(TEXT)
    faint_marks = write_indicator_marks(TEXT_FAINT)
    tokens = {
        "bg": BACKGROUND.name(), "surface": SURFACE.name(), "raised": SURFACE_RAISED.name(),
        "hover": SURFACE_HOVER.name(), "pressed": SURFACE_PRESSED.name(), "border": BORDER.name(),
        "border_strong": BORDER_STRONG.name(), "text": TEXT.name(), "muted": TEXT_MUTED.name(),
        "faint": TEXT_FAINT.name(), "disabled": rgba(TEXT_DISABLED), "accent": ACCENT.name(), "accent_hover": ACCENT_HOVER.name(),
        "accent_pressed": ACCENT_PRESSED.name(), "accent_text": ACCENT_TEXT.name(), "accent_soft": rgba(ACCENT_SOFT), "on_accent": ON_ACCENT.name(),
        "danger": DANGER.name(), "danger_hover": (DANGER.darker(115) if is_light() else DANGER.lighter(115)).name(), "danger_line": rgba(with_alpha(DANGER, 110)), "danger_soft": rgba(with_alpha(DANGER, 22)),
        "accent_line": rgba(with_alpha(ACCENT_TEXT, 120)), "accent_faint": rgba(with_alpha(ACCENT, 16)),
        "success": SUCCESS.name(), "success_soft": rgba(with_alpha(SUCCESS, 28)), "overlay": rgba(OVERLAY),
        "radius": RADIUS, "radius_small": RADIUS_SMALL,
        "font": FONT_FAMILY, "size": FONT_SIZE, "small": FONT_SIZE_SMALL, "caption": FONT_SIZE_CAPTION,
        "title": FONT_SIZE_TITLE, "display": FONT_SIZE_DISPLAY,
        "spin_up": arrows["up"], "spin_down": arrows["down"],
        "check": marks["check"], "dot": marks["dot"],
        "check_disabled": faint_marks["check"], "dot_disabled": faint_marks["dot"],
    }
    return STYLE_TEMPLATE.format(**tokens)


STYLE_TEMPLATE = """
* {{ font-family: "{font}"; font-size: {size}px; }}
QWidget {{ background: transparent; color: {text}; }}
QMainWindow, QDialog, QStackedWidget#Pages {{ background: {bg}; }}
QDialog {{ background: {surface}; }}
QToolTip {{
    background: {hover}; color: {text}; border: 1px solid {border_strong}; border-radius: {radius_small}px;
    padding: 5px 8px; font-size: {small}px;
}}

/* Superficies de la vista */
#HeaderBar {{ background: {bg}; border-bottom: 1px solid {border}; }}
#TransportBar {{ background: {surface}; border-top: 1px solid {border}; }}
#TransportBar[overlay="true"] {{ background: {overlay}; border: 1px solid {border_strong}; border-radius: 12px; }}
#VideoCornerButton {{ background: {overlay}; border: 1px solid {border_strong}; border-radius: 10px; }}
#VideoCornerButton:hover {{ background: {raised}; }}
#SpeedValue {{ padding: 2px 4px; border-radius: {radius_small}px; }}
#Sidebar {{ background: {surface}; border-left: 1px solid {border}; }}
#ActivityRail {{ background: {bg}; border-left: 1px solid {border}; }}
#SidebarContent {{ background: {surface}; }}
#SelectionBar {{ background: {raised}; border: 1px solid {border}; border-radius: {radius}px; }}
#RollToolbar {{ background: {surface}; border-top: 1px solid {border}; border-bottom: 1px solid {border}; }}
#ViewerBar {{ background: {bg}; border-top: 1px solid {border}; }}
QLabel#ViewerNotice {{ color: {accent_text}; font-size: {caption}px; }}
#NotesStatistics {{ background: {surface}; border-top: 1px solid {border}; }}
#StatisticsSeparator {{ background: {border_strong}; border: none; }}
QLabel#StatisticsMessage {{ color: {muted}; font-size: {caption}px; }}
QLabel#StatisticsMessage[tone="danger"] {{ color: {danger}; }}
#Card, QFrame#Card {{ background: {surface}; border: 1px solid {border}; border-radius: {radius}px; }}
#Popover {{ background: {raised}; border: 1px solid {border_strong}; border-radius: 10px; }}
#Palette {{ background: {raised}; border: 1px solid {border_strong}; border-radius: 12px; }}
#Toast {{ background: {hover}; border: 1px solid {border_strong}; border-radius: 10px; }}
#EmptyState {{ background: transparent; }}

/* Texto */
QLabel#Title {{ font-size: {title}px; font-weight: 600; }}
QLabel#Display {{ font-size: {display}px; font-weight: 650; }}
QLabel#SectionTitle {{ font-size: {small}px; font-weight: 600; color: {muted}; }}
QLabel#PanelTitle {{ font-size: {title}px; font-weight: 600; }}
QLabel#Muted, QLabel#muted {{ color: {muted}; }}
QLabel#Caption {{ color: {muted}; font-size: {caption}px; }}
QLabel#Time {{ color: {text}; }}
QLabel#Error {{ color: {danger}; }}
QLabel#Kbd {{
    color: {muted}; background: {bg}; border: 1px solid {border_strong}; border-radius: 4px;
    padding: 1px 6px; font-size: {caption}px;
}}

/* Botones de texto */
QPushButton {{
    background: {raised}; border: 1px solid {border_strong}; border-radius: {radius}px;
    padding: 7px 14px; color: {text}; font-weight: 500;
}}
QPushButton:hover {{ background: {hover}; }}
QPushButton:pressed {{ background: {pressed}; }}
QPushButton:focus {{ border: 1px solid {accent_text}; }}
QPushButton:disabled {{ color: {faint}; background: {surface}; border-color: {border}; }}
QPushButton[variant="primary"] {{
    background: {accent}; color: {on_accent}; border: 1px solid {accent}; font-weight: 600;
}}
QPushButton[variant="primary"]:hover {{ background: {accent_hover}; border-color: {accent_hover}; }}
QPushButton[variant="primary"]:pressed {{ background: {accent_pressed}; }}
QPushButton[variant="primary"]:focus {{ border: 2px solid {text}; }}
QPushButton[variant="primary"]:disabled {{ background: {surface}; color: {faint}; border-color: {border}; font-weight: 400; }}
QPushButton[variant="ghost"] {{ background: transparent; border: 1px solid transparent; color: {muted}; }}
QPushButton[variant="ghost"]:hover {{ background: {hover}; color: {text}; }}
QPushButton[variant="danger"]:hover {{ color: {danger}; border-color: {danger}; }}
QPushButton[variant="danger-solid"] {{ background: {danger}; color: {on_accent}; border: 1px solid {danger}; font-weight: 600; }}
QPushButton[variant="danger-solid"]:hover {{ background: {danger_hover}; border-color: {danger_hover}; }}
QPushButton[variant="danger-solid"]:focus {{ border: 2px solid {text}; }}

/* Botones de icono */
QToolButton {{
    background: transparent; border: 1px solid transparent; border-radius: {radius}px; padding: 5px; color: {muted};
}}
QToolButton:hover {{ background: {hover}; color: {text}; }}
QToolButton:pressed {{ background: {pressed}; }}
QToolButton:checked {{ background: {accent_soft}; color: {accent_text}; }}
QToolButton:focus {{ border: 1px solid {accent_text}; }}
QToolButton:disabled {{ color: {faint}; }}
QToolButton[chip="true"] {{
    background: {raised}; border: 1px solid {border_strong}; color: {text}; padding: 5px 10px; font-weight: 500;
}}
QToolButton[chip="true"]:hover {{ background: {hover}; }}
QToolButton[chip="true"]:checked {{ background: {accent_soft}; border-color: {accent_text}; color: {accent_text}; }}
QToolButton#RecordTake:checked {{ background: {danger_soft}; border-color: {danger}; color: {danger}; }}
QToolButton[chip="true"][blocked="true"] {{ background: transparent; border-color: {border}; color: {faint}; }}
QToolButton[chip="true"][blocked="true"]:hover {{ background: {hover}; color: {muted}; }}

/* Chip partido: el chip y su flecha en una sola forma */
#SplitChip {{ background: {raised}; border: 1px solid {border_strong}; border-radius: {radius}px; }}
#SplitChip[on="true"] {{ background: {accent_soft}; border-color: {accent_text}; }}
#SplitChip QToolButton, #SplitChip QToolButton[chip="true"], #SplitChip QToolButton[chip="true"]:checked {{
    background: transparent; border: none; border-radius: 0; color: {text};
}}
#SplitChip[on="true"] QToolButton[chip="true"]:checked {{ color: {accent_text}; }}
#SplitChip QToolButton:hover {{ background: {hover}; }}
#SplitChip QToolButton#MetronomeOptions {{ border-left: 1px solid {border_strong}; padding: 0; }}
#SplitChip[on="true"] QToolButton#MetronomeOptions {{ border-left-color: {accent_line}; }}
QToolButton#RestorePartButton {{
    background: {bg}; border: none; border-radius: 0; color: {muted}; padding: 2px 10px; font-size: {caption}px;
}}
QToolButton#RestorePartButton:hover {{ background: {hover}; color: {text}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QToolButton#CrumbLink {{ background: transparent; border: 1px solid transparent; color: {muted}; padding: 4px 8px; }}
QToolButton#CrumbLink:hover {{ background: {hover}; color: {text}; }}
#ActivityRail QToolButton {{ border-radius: {radius}px; padding: 8px; }}
#ActivityRail QToolButton:checked {{ background: {accent_soft}; }}

/* Control segmentado */
#Segmented {{ background: {bg}; border: 1px solid {border_strong}; border-radius: {radius}px; }}
#Segmented QToolButton {{
    border: none; border-radius: {radius_small}px; padding: 4px 10px; color: {muted}; font-weight: 500;
    font-size: {small}px;
}}
#Segmented QToolButton:hover {{ color: {text}; background: transparent; }}
#Segmented QToolButton:checked {{ background: {hover}; color: {text}; }}
#Segmented QToolButton:disabled, #Segmented QToolButton:disabled:hover {{ color: {disabled}; background: transparent; }}

#Segmented[size="large"] {{ border: 1px solid {border}; }}
#Segmented[size="large"] QToolButton {{ min-height: 26px; max-height: 26px; padding: 0 12px; font-size: {size}px; }}

/* Vista Notes del visor de partitura: el acorde anotado y la tonalidad */
#ScoreView[layout="notes"], #NotesView {{ background: {surface}; }}
QPushButton#UseSuggestedKey {{
    padding: 0 12px; border-radius: {radius_small}px; font-size: {size}px; font-weight: 500;
}}
QPushButton#UseSuggestedKey:focus {{ border: 1px solid {accent_text}; }}
QPushButton#KeySelect {{
    background: {raised}; border: 1px solid {border_strong}; border-radius: {radius_small}px; padding: 0;
}}
QPushButton#KeySelect:hover {{ background: {hover}; }}
QPushButton#KeySelect:focus {{ border: 1px solid {accent_text}; }}
#KeyPopup {{ background: {hover}; border: 1px solid {border_strong}; border-radius: {radius}px; }}
#KeyPopup QPushButton#KeyOption {{
    background: transparent; border: 1px solid transparent; border-radius: {radius_small}px; padding: 0 8px;
    text-align: left; font-weight: 400; color: {text};
}}
#KeyPopup QPushButton#KeyOption:hover, #KeyPopup QPushButton#KeyOption[selected="true"] {{ background: {pressed}; }}
#KeyPopup QPushButton#KeyOption:focus {{ border: 1px solid {accent_text}; }}
#KeyPopup QPushButton#KeyPopupUse {{
    background: transparent; border: 1px solid {border_strong}; border-radius: {radius_small}px; padding: 0 12px;
    color: {text}; font-weight: 500;
}}
#KeyPopup QPushButton#KeyPopupUse:hover {{ background: {pressed}; }}
#KeyPopup QPushButton#KeyPopupUse:focus {{ border: 1px solid {accent_text}; }}
QLabel#SuggestedTag {{
    color: {muted}; border: 1px solid {border_strong}; border-radius: 4px; padding: 0 4px; font-size: {caption}px;
}}

/* Stepper */
#Stepper {{ background: {raised}; border: 1px solid {border_strong}; border-radius: {radius}px; }}
#Stepper QToolButton {{ border-radius: {radius_small}px; padding: 3px; }}

/* Campos */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {bg}; border: 1px solid {border_strong}; border-radius: {radius}px; padding: 6px 10px;
    selection-background-color: {accent}; selection-color: {on_accent};
}}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: {faint}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border: 1px solid {accent_text};
}}
QLineEdit#Search {{ padding-left: 32px; background: {surface}; }}
QLineEdit#PaletteInput {{
    background: transparent; border: none; border-bottom: 1px solid {border}; border-radius: 0;
    padding: 14px 16px; font-size: 15px;
}}
QComboBox {{ padding-right: 24px; }}
QComboBox QAbstractItemView {{
    background: {raised}; border: 1px solid {border_strong}; border-radius: {radius_small}px; padding: 4px;
    selection-background-color: {hover}; selection-color: {text}; outline: none;
}}
QSpinBox, QDoubleSpinBox {{ padding-right: 28px; }}
QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {faint}; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; width: 22px; border: none; border-left: 1px solid {border_strong};
    background: transparent;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-position: top right; border-top-right-radius: {radius_small}px; margin: 1px 1px 0 0;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-position: bottom right; border-bottom-right-radius: {radius_small}px; margin: 0 1px 1px 0;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::down-button:hover {{ background: {hover}; }}
QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed, QSpinBox::down-button:pressed,
QDoubleSpinBox::down-button:pressed {{ background: {pressed}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({spin_up}); width: 10px; height: 10px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({spin_down}); width: 10px; height: 10px; }}

/* Listas */
QListWidget, QListView, QTreeView {{ background: transparent; border: none; outline: none; }}
QListWidget::item, QListView::item {{ padding: 8px 10px; border-radius: {radius_small}px; color: {text}; }}
QListWidget::item:hover, QListView::item:hover {{ background: {hover}; }}
QListWidget::item:selected, QListView::item:selected {{ background: {accent_soft}; color: {text}; }}
QListView#Grid::item, QListView#Grid::item:hover, QListView#Grid::item:selected {{ background: transparent; padding: 0; }}
QListView#PaletteList::item {{ padding: 0; }}
QTextBrowser {{ background: {surface}; border: none; }}

/* Deslizadores */
QSlider::groove:horizontal {{ height: 4px; background: {pressed}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: {text}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; border: 2px solid {bg};
}}
QSlider::handle:horizontal:hover {{ background: {accent_hover}; }}
QSlider::groove:horizontal:disabled {{ background: {raised}; }}
QSlider::sub-page:horizontal:disabled {{ background: {faint}; }}

/* Barras de desplazamiento finas */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle {{ background: {pressed}; border-radius: 3px; min-height: 28px; min-width: 28px; }}
QScrollBar::handle:hover {{ background: {faint}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    width: 0; height: 0; background: transparent;
}}

/* Splitter, menús, progreso, casillas */
QSplitter::handle {{ background: {bg}; }}
QSplitter::handle:vertical {{ height: 5px; }}
QSplitter::handle:hover {{ background: {accent_soft}; }}
QMenu {{ background: {raised}; border: 1px solid {border_strong}; border-radius: {radius}px; padding: 4px; }}
QMenu::item {{ padding: 7px 14px; border-radius: {radius_small}px; }}
QMenu::item:selected {{ background: {hover}; }}
QMenu::separator {{ height: 1px; background: {border}; margin: 4px 8px; }}
QMenu#ViewerMenu::item:disabled {{ color: {faint}; }}
QProgressBar {{ background: {pressed}; border: none; border-radius: 3px; max-height: 6px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
QCheckBox:focus, QRadioButton:focus {{ color: {accent_text}; }}
/* El indicador lleva su borde en todos los estados (sin tildar se ve sobre el fondo oscuro); tildado conserva la
   tilde o el punto claro de siempre, sin relleno. */
QCheckBox::indicator, QRadioButton::indicator, QListView::indicator {{
    width: 14px; height: 14px; background: {bg}; border: 1px solid {faint};
}}
QCheckBox::indicator, QListView::indicator {{ border-radius: 4px; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator:unchecked, QRadioButton::indicator:unchecked, QListView::indicator:unchecked {{ image: none; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {muted}; }}
QCheckBox::indicator:focus, QRadioButton::indicator:focus {{ border-color: {accent_text}; }}
QCheckBox::indicator:checked, QListView::indicator:checked {{ image: url({check}); }}
QRadioButton::indicator:checked {{ image: url({dot}); }}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{ background: transparent; border-color: {border_strong}; }}
QCheckBox::indicator:checked:disabled {{ image: url({check_disabled}); }}
QRadioButton::indicator:checked:disabled {{ image: url({dot_disabled}); }}
#PanelTitleBar {{ background: {surface}; border-top: 1px solid {border}; }}
QStatusBar {{ background: {bg}; color: {muted}; }}

/* Panel de trabajos: los pasos de la obra */
#JobsPanel {{ background: {bg}; }}
QLabel#JobTitle {{ font-weight: 600; }}
QLabel#StepError {{ color: {danger}; font-size: {small}px; }}
#StepRow {{ border-radius: {radius_small}px; }}
#StepRow[current="true"] {{ background: {accent_faint}; }}
QLabel#StepLabel {{ color: {text}; }}
QLabel#StepLabel[state="running"] {{ font-weight: 600; }}
QLabel#StepLabel[state="pending"], QLabel#StepLabel[state="skipped"], QLabel#StepLabel[state="cancelled"] {{
    color: {faint};
}}
QLabel#StepLabel[state="failed"] {{ color: {danger}; }}
QLabel#StepDetail, QLabel#StepDuration {{ color: {muted}; }}
QPlainTextEdit#JobLog {{
    background: {bg}; border: 1px solid {border}; border-radius: {radius_small}px; padding: 6px 8px;
    font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace; font-size: {caption}px; color: {muted};
}}
QPushButton[size="small"] {{ padding: 4px 10px; font-size: {small}px; border-radius: {radius_small}px; }}
QPushButton#OtherWork {{
    background: {accent_soft}; border: 1px solid {accent_line}; border-radius: {radius_small}px;
    color: {text}; font-size: {small}px; padding: 4px 10px; text-align: left;
}}
QPushButton#OtherWork:hover {{ background: {accent_faint}; }}
#StageRow {{ border: 1px solid transparent; border-radius: {radius}px; }}
#StageRow[tone="running"] {{ background: {surface}; border-color: {accent_line}; }}
#StageRow[tone="queued"] {{ background: {surface}; }}
#StageRow[tone="failed"] {{ background: {danger_soft}; }}
QLabel#StageLabel {{ font-weight: 600; }}
QLabel#StageLabel[tone="missing"] {{ color: {text}; }}
QLabel#StageLabel[tone="not-applicable"] {{ color: {faint}; font-weight: 500; }}
QLabel#StageStatus {{ color: {muted}; font-size: {small}px; }}
#ConfirmStrip {{ background: {accent_soft}; border: 1px solid {accent_line}; border-radius: {radius_small}px; }}
QLabel#ConfirmText {{ font-size: {small}px; }}
/* Diálogo de progreso de una importación */
QScrollArea#TaskScroll, QWidget#TaskRows {{ background: transparent; border: none; }}
QLabel#TaskTitle {{ font-size: {title}px; font-weight: 600; }}
#TaskRow {{ border-radius: {radius_small}px; }}
#TaskRow[state="running"] {{ background: {accent_faint}; }}
#TaskRow[state="failed"] {{ background: {danger_soft}; }}
QLabel#TaskLabel {{ color: {text}; }}
QLabel#TaskLabel[state="running"] {{ font-weight: 600; }}
QLabel#TaskLabel[state="pending"], QLabel#TaskLabel[state="skipped"], QLabel#TaskLabel[state="cancelled"] {{
    color: {faint};
}}
QLabel#TaskLabel[state="failed"] {{ color: {danger}; }}
QLabel#TaskDetail {{ color: {muted}; font-size: {caption}px; }}
QLabel#TaskBadge {{
    color: {muted}; background: {raised}; font-size: {caption}px; font-weight: 600; padding: 2px 8px;
    border-radius: 9px;
}}
QLabel#TaskBadge[state="running"] {{ color: {accent_text}; background: {accent_soft}; }}
QLabel#TaskBadge[state="done"] {{ color: {success}; background: {success_soft}; }}
QLabel#TaskBadge[state="failed"] {{ color: {danger}; background: {danger_soft}; }}
QLabel#TaskBadge[state="pending"], QLabel#TaskBadge[state="skipped"], QLabel#TaskBadge[state="cancelled"] {{
    color: {faint};
}}
QLabel#TaskStatus[tone="danger"] {{ color: {danger}; }}
QLabel#TaskStatus[tone="success"] {{ color: {success}; }}
QFormLayout QLabel {{ color: {muted}; }}

/* Panel Pistas (mezclador) y Yo toco */
#TrackRow {{ border: 1px solid transparent; border-radius: {radius_small}px; }}
#TrackRow:hover {{ background: {raised}; }}
#TrackRow[mine="true"] {{ background: {accent_faint}; border-color: {accent_line}; }}
QLabel#TrackName {{ font-weight: 600; }}
QLabel#TrackName[dimmed="true"] {{ color: {faint}; }}
QLabel#TrackDetail {{ color: {muted}; font-size: {caption}px; }}
QLabel#MineBadge {{
    color: {accent_text}; background: {accent_soft}; font-size: {caption}px; font-weight: 600; padding: 0 6px;
    border-radius: 7px;
}}
QToolButton#MuteButton, QToolButton#SoloButton {{
    background: {bg}; border: 1px solid {border_strong}; border-radius: 5px; padding: 0; color: {muted};
    font-size: {caption}px; font-weight: 700;
}}
QToolButton#MuteButton:hover, QToolButton#SoloButton:hover {{ color: {text}; }}
QToolButton#MuteButton:checked {{ background: {danger_soft}; border-color: {danger}; color: {danger}; }}
QToolButton#SoloButton:checked {{ background: {accent_soft}; border-color: {accent_text}; color: {accent_text}; }}
QToolButton#MuteButton[inherited="true"] {{ border-style: dashed; color: {danger}; }}
QToolButton#ExpandButton, QToolButton#TrackOptions {{ border: none; padding: 0; }}

/* Vista multipista: cabeceras de los carriles */
#LaneHeader {{ background: {surface}; border-bottom: 1px solid {border}; border-right: 1px solid {border}; }}
#LaneHeader[selected="true"] {{ background: {raised}; }}
#LaneHeader[mine="true"] {{ background: {accent_faint}; }}
#LaneHeader[open="true"] {{ background: {accent_soft}; }}
QLabel#LaneName {{ font-weight: 600; }}
#LaneHeader[strip="true"] QLabel#LaneName {{ font-size: {caption}px; }}
#MultitrackBar {{ background: {surface}; border-bottom: 1px solid {border}; }}
#MultitrackHeaders {{ background: {surface}; }}
QLabel#LaneName[dimmed="true"] {{ color: {faint}; }}
QLabel#LaneInstrument {{ color: {muted}; font-size: {caption}px; }}
QLabel#LaneMine {{ color: {muted}; font-size: {caption}px; }}
QToolButton#LaneOpen {{ padding: 0 6px; font-size: {caption}px; }}
/* Mezclador acoplado */
#MixerDock {{ background: {surface}; }}
#MixerBar {{ background: {surface}; border-bottom: 1px solid {border}; }}
#MixerStrips {{ background: {surface}; }}
#ChannelStrip {{ background: {surface}; border-right: 1px solid {border}; }}
#MasterStrip {{ background: {raised}; border-left: 1px solid {border_strong}; }}
QLabel#StripName {{ font-size: {caption}px; font-weight: 600; }}
QLabel#StripName[dimmed="true"] {{ color: {faint}; }}
QLabel#StripPan {{ color: {muted}; font-size: {caption}px; }}
QToolButton#StripMine {{
    background: {bg}; border: 1px solid {border_strong}; border-radius: 5px; padding: 0 6px; color: {muted};
    font-size: {caption}px; font-weight: 600;
}}
QToolButton#StripEq {{
    background: {bg}; border: 1px solid {border_strong}; border-radius: 5px; padding: 0 6px; color: {muted};
    font-size: {caption}px; font-weight: 600;
}}
QToolButton#StripEq:hover {{ color: {text}; }}
QToolButton#StripEq[active="true"] {{ background: {accent_soft}; border-color: {accent_text}; color: {accent_text}; }}
QToolButton#StripMine:hover {{ color: {text}; }}
QToolButton#StripMine:checked {{ background: {accent_soft}; border-color: {accent_text}; color: {accent_text}; }}
#MultitrackCorner {{ background: {surface}; border-bottom: 1px solid {border}; border-right: 1px solid {border}; }}
QLabel#CornerLabel {{ color: {faint}; font-size: {caption}px; }}
QLabel#CornerTitle {{ color: {muted}; font-size: {caption}px; font-weight: 600; }}
QToolButton#CornerMenuButton {{
    color: {muted}; font-size: {caption}px; font-weight: 600; padding: 1px 4px; border-radius: 4px;
}}
QToolButton#CornerMenuButton:hover {{ background: {hover}; color: {text}; }}
QFrame#QuestionCard {{
    background: {accent_faint}; border: 1px solid {accent_line}; border-radius: {radius_small}px;
}}
QPushButton[size="small"] {{ padding: 3px 10px; font-size: {small}px; }}
QToolButton#DiscardedToggle {{
    border: none; padding: 0 4px; color: {muted}; font-size: {small}px; font-weight: 600; text-align: left;
}}
QToolButton#DiscardedToggle:hover {{ color: {text}; }}
QLabel#MixStatus {{ color: {muted}; font-size: {caption}px; }}
QLabel#MixNotice, QLabel#PartNotice {{
    color: {text}; background: {accent_faint}; border: 1px solid {accent_line}; border-radius: {radius_small}px;
    padding: 6px 8px; font-size: {small}px;
}}
QToolButton#WorkChip {{
    background: {raised}; border: 1px solid {border}; border-radius: 11px; padding: 2px 9px; color: {muted};
    font-size: {small}px; font-weight: 500;
}}
QToolButton#WorkChip:hover {{ background: {hover}; color: {text}; }}
QToolButton#JobIndicator {{
    background: {accent_faint}; border: 1px solid {accent_line}; border-radius: 11px; padding: 2px 9px 5px 9px;
    color: {text}; font-size: {small}px; font-weight: 500;
}}
QToolButton#JobIndicator:hover {{ background: {accent_soft}; }}
QToolButton#JobIndicator[tone="failed"] {{ background: {danger_soft}; border-color: {danger_line}; color: {danger}; }}
QToolButton#JobIndicator[tone="failed"]:hover {{ background: {danger_soft}; border-color: {danger}; }}
QToolButton#PlayAlongButton {{
    background: {raised}; border: 1px solid {border_strong}; border-radius: {radius}px; padding: 3px 8px;
    color: {text}; font-weight: 600;
}}
QToolButton#PlayAlongButton:hover {{ background: {hover}; }}
QToolButton#PlayAlongButton[active="true"] {{ border-color: {accent_text}; }}
QLabel#PlayAlongLabel {{ color: {muted}; font-size: {small}px; font-weight: 600; }}
QLineEdit#PartSearch {{ background: {bg}; }}
QLabel#PartGroup {{ color: {faint}; font-size: {caption}px; font-weight: 600; padding-top: 4px; }}
QPushButton#PartOption {{
    background: transparent; border: 1px solid transparent; border-radius: {radius_small}px; padding: 5px 8px;
    text-align: left; font-weight: 500; color: {text};
}}
QPushButton#PartOption:hover {{ background: {hover}; }}
QPushButton#PartOption:checked {{ background: {accent_soft}; border-color: {accent_line}; }}
QPushButton#PartOption:disabled {{ color: {faint}; }}
QFrame#PartRow {{ border: 1px solid transparent; border-radius: {radius_small}px; }}
QFrame#PartRow:hover {{ background: {hover}; }}
QFrame#PartRow[current="true"] {{ background: {accent_soft}; border-color: {accent_line}; }}
QLabel#PartName {{ font-weight: 500; }}
"""


def _apply_to_application(application: QApplication) -> None:
    """La paleta de Qt, la letra y la hoja de estilo con los tokens vigentes."""
    application.setStyle("Fusion")
    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: BACKGROUND, QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.Base: BACKGROUND, QPalette.ColorRole.AlternateBase: SURFACE,
        QPalette.ColorRole.Text: TEXT, QPalette.ColorRole.Button: SURFACE_RAISED,
        QPalette.ColorRole.ButtonText: TEXT, QPalette.ColorRole.Highlight: ACCENT,
        QPalette.ColorRole.HighlightedText: ON_ACCENT, QPalette.ColorRole.ToolTipBase: SURFACE_HOVER,
        QPalette.ColorRole.ToolTipText: TEXT, QPalette.ColorRole.PlaceholderText: TEXT_FAINT,
        QPalette.ColorRole.Light: BORDER_STRONG, QPalette.ColorRole.Mid: BORDER,
        QPalette.ColorRole.Dark: BACKGROUND, QPalette.ColorRole.Link: ACCENT_TEXT,
    }
    for role, color in roles.items():
        palette.setColor(role, color)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, TEXT_FAINT)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, TEXT_FAINT)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, TEXT_FAINT)
    application.setPalette(palette)
    application.setFont(ui_font())
    application.setStyleSheet(build_style_sheet())


def apply_dark_theme(application: QApplication) -> None:
    """El tema oscuro, el de siempre (lo usan las pruebas y el arranque antes de leer los ajustes)."""
    apply_theme(DARK, application)
