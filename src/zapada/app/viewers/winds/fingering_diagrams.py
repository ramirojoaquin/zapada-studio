"""QPainter drawing of the panel of the fingering viewers (keys, valves, slide, harmonica, bandoneon and accordions):
on the left the big note with its concert or written pitch and what must be played, on the right the diagram of the
instrument with what is pressed lit.

The panel only changes when the note changes, so the scene paints it into an image (once per note and size) and
uploads it to the GPU; what moves on each frame (the notes lane) goes as rectangles of the scene. The same is drawn
offscreen, so the video export comes from this code.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from functools import cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen

from zapada.app.ui import theme
from zapada.app.ui.data_names import fingering_text, instrument_name
from zapada.app.ui.live_text import translate
from zapada.app.viewers.approach_cues import CueSpot, KeySpot, with_rooms
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    BUTTON_ACCORDION_VIEWER,
    HARMONICA_VIEWER,
    PIANO_ACCORDION_VIEWER,
    PITCH_CONCERT,
    SLIDE_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
    BandoneonStep,
    BrassStep,
    ButtonAccordionStep,
    HarmonicaStep,
    PianoAccordionStep,
    WoodwindStep,
)
from zapada.instruments import bandoneon, button_accordion, stradella
from zapada.instruments.bandoneon import DIRECTION_OPEN
from zapada.instruments.brass import BrassFingering
from zapada.instruments.catalog import load_fingering_table
from zapada.instruments.harmonica import HarmonicaOption, harmonica_symbol, key_offset, load_harmonica_layout
from zapada.instruments.keyboard_geometry import LOWEST_PITCH as KEYBOARD_LOWEST_PITCH
from zapada.instruments.keyboard_geometry import UNIT_LAYOUT, is_black_key
from zapada.instruments.model import Instrument
from zapada.instruments.notes import NOTE_NAMES, format_note

PANEL_PADDING = 16
INFO_MIN_WIDTH = 180
INFO_MAX_WIDTH = 300
INFO_WIDTH_FRACTION = 0.3
# Colors of the bellows direction: not those of the hands (amber and light blue), which on the bandoneon already tell
# the keyboards.
OPENING_COLOR = theme.SUCCESS
CLOSING_COLOR = theme.VIOLET
DOUBT_COLOR = theme.ACCENT
UNCOVERED_COLOR = theme.DANGER
BEND_MARK = "'"
# Provisional convention for the chromatic slide button (the one for harmonica signs is still open).
SLIDE_MARK = "<"
# Size in the coordinates of the tables and of the bandoneon layout.
WOODWIND_KEY_RADIUS = 7.0
WOODWIND_BODY_HALF_WIDTH = 16.0
WOODWIND_KEY_GAP = 0.42  # maximum radius as a fraction of the distance between the 2 closest keys
BANDONEON_BUTTON_RADIUS = 11.0


def direction_color(direction: str) -> QColor:
    return OPENING_COLOR if direction == DIRECTION_OPEN else CLOSING_COLOR


def valves_text(fingering: BrassFingering) -> str:
    """Valves as a table writes them: "0" open, "1-3", and "T" in front with the horn trigger ("T" alone is the open
    trigger)."""
    valves = "-".join(str(valve) for valve in fingering.valves)
    if fingering.trigger:
        return f"T {valves}".strip()
    return valves or "0"


def harmonica_text(option: HarmonicaOption) -> str:
    """Blow `4`, draw `-4`; each semitone of bend adds an apostrophe and the chromatic slide a `<`."""
    return harmonica_symbol(option.hole, option.blow) + BEND_MARK * option.bend_semitones + (
        SLIDE_MARK if option.slide else "")


@dataclass(frozen=True)
class PanelContext:
    """What the panel needs besides the step: the viewer, the instrument, Written or Concert pitch, the harmonica key
    and the part color (RGBA, so the context works as the image key)."""

    viewer: str
    instrument: Instrument
    pitch_mode: str
    key_name: str
    note_rgba: int
    system: str = ""
    row_count: int = 0

    @property
    def note_color(self) -> QColor:
        return QColor.fromRgba(self.note_rgba)


@dataclass(frozen=True)
class InfoLines:
    """The text of the left column: title, big note, other pitch, fingering and warnings (from top to bottom)."""

    caption: str
    note: str
    other_pitch: str
    fingering: str
    warnings: tuple[tuple[str, int], ...] = ()


def _font(pixel_size: float, weight: QFont.Weight = QFont.Weight.Normal, is_display: bool = False) -> QFont:
    size = max(8, round(pixel_size))
    return theme.display_font(size, weight) if is_display else theme.ui_font(size, weight)


def info_width(width: float) -> float:
    return min(INFO_MAX_WIDTH, max(INFO_MIN_WIDTH, width * INFO_WIDTH_FRACTION))


def panel_rects(rect: QRectF) -> tuple[QRectF, QRectF] | None:
    """(note column, diagram) inside the panel; None if the panel is too small to draw them."""
    inner = rect.adjusted(PANEL_PADDING, PANEL_PADDING, -PANEL_PADDING, -PANEL_PADDING)
    if inner.width() < 40 or inner.height() < 30:
        return None
    left_width = info_width(inner.width())
    return (QRectF(inner.left(), inner.top(), left_width, inner.height()),
            QRectF(inner.left() + left_width + PANEL_PADDING, inner.top(), inner.width() - left_width - PANEL_PADDING,
                   inner.height()))


def paint_panel(painter: QPainter, rect: QRectF, context: PanelContext, step) -> None:
    """The whole panel for the sounding step (None while nothing sounds): background, note column and diagram. What
    comes next is never drawn here: only its approach cue, over the diagram (`cue_places`)."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.fillRect(rect, theme.BACKGROUND)
    rects = panel_rects(rect)
    if rects is None:
        painter.restore()
        return
    info_rect, diagram_rect = rects
    _paint_info(painter, info_rect, info_lines(context, step))
    if diagram_rect.width() > 20:
        DIAGRAM_PAINTERS[context.viewer](painter, diagram_rect, context, step)
    painter.restore()


def _pitch_lines(context: PanelContext, sounding: int, written: int) -> tuple[str, str]:
    """(big note, other pitch): the written one big and the concert one small, or the other way around with Concert
    pitch. On a non transposing instrument there is a single pitch."""
    if context.instrument.transposition == 0:
        return format_note(sounding), ""
    if context.pitch_mode == PITCH_CONCERT:
        return format_note(sounding), translate("FingeringViewers", "Written {note}").format(
            note=format_note(written))
    return format_note(written), translate("FingeringViewers", "Concert {note}").format(note=format_note(sounding))


def _octave_warning(octaves: int) -> tuple[str, int] | None:
    if not octaves:
        return None
    return (translate("FingeringViewers", "Octave shift {octaves:+d}").format(octaves=octaves),
            theme.TEXT_MUTED.rgba())


# What each kind of step shows in the panel: the note, a second line and the fingering, plus its warnings.
StepLines = tuple[str, str, str, list[tuple[str, int]]]


def _woodwind_lines(context: PanelContext, step: WoodwindStep) -> StepLines:
    note, other = _pitch_lines(context, step.shown, step.written)
    warnings = []
    if step.fingering is None:
        fingering = ""
        warnings.append((translate("FingeringViewers", "Not in the fingering table: no fingering shown"),
                         UNCOVERED_COLOR.rgba()))
    else:
        fingering = fingering_text(step.fingering.label) or translate("FingeringViewers", "Register {register}").format(
            register=step.fingering.register)
        if step.alternates:
            fingering += "  " + translate("FingeringViewers", "(%n alternates)", None, step.alternates)
        if step.fingering.is_doubtful:
            warnings.append((translate("FingeringViewers", "In doubt: {reason}").format(
                reason=fingering_text(step.fingering.doubt)), DOUBT_COLOR.rgba()))
    return note, other, fingering, warnings


def _brass_lines(context: PanelContext, step: BrassStep) -> StepLines:
    note, other = _pitch_lines(context, step.shown, step.written)
    warnings = []
    if step.fingering is None:
        warnings.append((translate("FingeringViewers", "No valve or slide gives this note"), UNCOVERED_COLOR.rgba()))
    return note, other, _brass_fingering_text(context, step), warnings


def _harmonica_lines(context: PanelContext, step: HarmonicaStep) -> StepLines:
    other = translate("FingeringViewers", "Harmonica in {key}").format(key=context.key_name)
    if step.option is None:
        return format_note(step.shown), other, "", [
            (translate("FingeringViewers", "No hole gives this note in this key"), UNCOVERED_COLOR.rgba())]
    return format_note(step.shown), other, _harmonica_fingering_text(step.option), []


def _accordion_lines(context: PanelContext, step: ButtonAccordionStep) -> StepLines:
    other = translate("FingeringViewers", "System {system}, %n rows", None, context.row_count).format(
        system=context.system)
    return top_notes_text(step.notes), other, _accordion_fingering_text(step), []


def _bandoneon_lines(_context: PanelContext, step: BandoneonStep) -> StepLines:
    fingering = (translate("FingeringViewers", "Opening the bellows") if step.direction == DIRECTION_OPEN
                 else translate("FingeringViewers", "Closing the bellows"))
    return top_notes_text(step.notes), "", fingering, []


def _piano_accordion_lines(_context: PanelContext, step: PianoAccordionStep) -> StepLines:
    keys = [note for note in step.notes if not note.is_left]
    buttons = [note.button for note in step.notes if note.is_left]
    note = top_notes_text(keys) if keys else "  ".join(stradella_label(button) for button in buttons[:3])
    other = translate("FingeringViewers", "Left hand {buttons}").format(
        buttons="  ".join(stradella_label(button) for button in buttons[:3])) if keys and buttons else ""
    fingering = "  ·  ".join(stradella_button_text(button) for button in buttons[:2])
    return note, other, fingering, []


STEP_LINES = {WoodwindStep: _woodwind_lines, BrassStep: _brass_lines, HarmonicaStep: _harmonica_lines,
              ButtonAccordionStep: _accordion_lines, BandoneonStep: _bandoneon_lines,
              PianoAccordionStep: _piano_accordion_lines}


def top_notes_text(notes, count: int = 3) -> str:
    """The highest `count` notes of a chord of buttons, and how many more there are ("C5  A4  F4 +2")."""
    text = "  ".join(format_note(item.shown) for item in sorted(notes, key=lambda item: -item.shown)[:count])
    return text + (f" +{len(notes) - count}" if len(notes) > count else "")


def octave_shift(step) -> int:
    """The octaves a step was moved to fit the instrument; for a chord of buttons, the largest of its notes."""
    if isinstance(step, (ButtonAccordionStep, BandoneonStep, PianoAccordionStep)):
        return max((item.octaves for item in step.notes), key=abs, default=0)
    return step.octaves


def info_lines(context: PanelContext, step) -> InfoLines:
    caption = instrument_name(context.instrument.id, context.instrument.name)
    if step is None:
        return InfoLines(caption, "", "", "")
    note, other, fingering, warnings = STEP_LINES[type(step)](context, step)
    octave_warning = _octave_warning(octave_shift(step))
    if octave_warning is not None:
        warnings.append(octave_warning)
    return InfoLines(caption, note, other, fingering, tuple(warnings))


def _accordion_fingering_text(step: ButtonAccordionStep) -> str:
    """Row and button of each note (up to 3) and, with 5 rows, the button that repeats it."""
    texts = []
    for note in sorted(step.notes, key=lambda item: -item.shown)[:3]:
        text = translate("FingeringViewers", "Row {row}, button {number}").format(row=note.button.row,
                                                                                  number=note.button.number)
        if note.alternatives:
            text += "  " + translate("FingeringViewers", "(also row {row})").format(row=note.alternatives[0].row)
        texts.append(text)
    return "  ·  ".join(texts)


def _brass_fingering_text(context: PanelContext, step: BrassStep) -> str:
    if step.fingering is None:
        return ""
    if context.viewer == SLIDE_VIEWER:
        text = translate("FingeringViewers", "Position {position}").format(position=step.fingering.slide_position)
        others = [str(option.slide_position) for option in step.alternates]
    else:
        valves = "-".join(str(valve) for valve in step.fingering.valves)
        if step.fingering.trigger:
            text = (translate("FingeringViewers", "Trigger, valves {valves}").format(valves=valves) if valves
                    else translate("FingeringViewers", "Trigger, open"))
        else:
            text = (translate("FingeringViewers", "Valves {valves}").format(valves=valves) if valves
                    else translate("FingeringViewers", "Open"))
        others = [valves_text(option) for option in step.alternates]
    if others:
        text += "  " + translate("FingeringViewers", "(also {options})").format(options=", ".join(others[:3]))
    return text


def _harmonica_fingering_text(option: HarmonicaOption) -> str:
    action = (translate("FingeringViewers", "Blow") if option.blow else translate("FingeringViewers", "Draw"))
    text = f"{harmonica_text(option)}  {action}"
    if option.is_bend:
        text += ", " + translate("FingeringViewers", "bend %n semitones", None, option.bend_semitones)
    if option.slide:
        text += ", " + translate("FingeringViewers", "slide in")
    return text


def _paint_info(painter: QPainter, rect: QRectF, lines: InfoLines) -> None:
    """Note column: the title, the big note, the other pitch, the fingering and the warnings."""
    note_size = min(72.0, max(22.0, rect.height() * 0.34))
    if lines.note:
        # A bandoneon chord may not fit: the note shrinks to the width of the column.
        width = QFontMetricsF(_font(note_size, QFont.Weight.DemiBold, True)).horizontalAdvance(lines.note)
        note_size = max(16.0, min(note_size, note_size * rect.width() / max(width, 1.0)))
    y = rect.top()
    caption_font = _font(theme.FONT_SIZE_SMALL, QFont.Weight.Medium)
    y = _draw_line(painter, rect, y, lines.caption, caption_font, theme.TEXT_MUTED)
    y = _draw_line(painter, rect, y + 2, lines.note or "-", _font(note_size, QFont.Weight.DemiBold, True),
                   theme.TEXT if lines.note else theme.TEXT_FAINT)
    if lines.other_pitch:
        y = _draw_line(painter, rect, y, lines.other_pitch, _font(theme.FONT_SIZE, QFont.Weight.Medium),
                       theme.TEXT_MUTED)
    if lines.fingering:
        y = _draw_line(painter, rect, y + 4, lines.fingering, _font(theme.FONT_SIZE_TITLE, QFont.Weight.DemiBold),
                       theme.TEXT)
    warning_font = _font(theme.FONT_SIZE_SMALL)
    for text, rgba in lines.warnings:
        if y >= rect.bottom():
            break
        y = _draw_wrapped(painter, rect, y + 4, text, warning_font, QColor.fromRgba(rgba))


def _draw_line(painter: QPainter, rect: QRectF, top: float, text: str, font: QFont, color: QColor) -> float:
    metrics = QFontMetricsF(font)
    painter.setFont(font)
    painter.setPen(color)
    elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, rect.width())
    painter.drawText(QPointF(rect.left(), top + metrics.ascent()), elided)
    return top + metrics.height()


def _draw_wrapped(painter: QPainter, rect: QRectF, top: float, text: str, font: QFont, color: QColor) -> float:
    painter.setFont(font)
    painter.setPen(color)
    area = QRectF(rect.left(), top, rect.width(), max(0.0, rect.bottom() - top))
    flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap)
    used = painter.boundingRect(area, flags, text)
    painter.drawText(area, flags, text)
    return top + min(used.height(), area.height())


def _fit_transform(source: QRectF, target: QRectF) -> tuple[float, float, float]:
    """(scale, dx, dy) that center `source` inside `target` without distorting it."""
    scale = min(target.width() / max(source.width(), 1e-6), target.height() / max(source.height(), 1e-6))
    dx = target.left() + (target.width() - source.width() * scale) / 2 - source.left() * scale
    dy = target.top() + (target.height() - source.height() * scale) / 2 - source.top() * scale
    return scale, dx, dy


def _circle(painter: QPainter, center: QPointF, radius: float, fill: QColor | None, outline: QColor | None,
            width: float = 1.5, style: Qt.PenStyle = Qt.PenStyle.SolidLine) -> None:
    painter.setBrush(fill if fill is not None else Qt.BrushStyle.NoBrush)
    if outline is None:
        painter.setPen(Qt.PenStyle.NoPen)
    else:
        pen = QPen(outline, width)
        pen.setStyle(style)
        painter.setPen(pen)
    painter.drawEllipse(center, radius, radius)


def _centered_text(painter: QPainter, center: QPointF, text: str, font: QFont, color: QColor) -> None:
    metrics = QFontMetricsF(font)
    painter.setFont(font)
    painter.setPen(color)
    painter.drawText(QPointF(center.x() - metrics.horizontalAdvance(text) / 2,
                             center.y() + (metrics.ascent() - metrics.descent()) / 2), text)


# Woodwinds: the fingering table of the instrument, with the body lying down (the mouthpiece on the left).

@cache
def woodwind_key_radii(table_id: str) -> dict[str, float]:
    """Radius of each key in table coordinates: the default one or, if it has a close neighbor (the saxophone palm
    keys), less than half the distance to the closest one, so they do not overlap."""
    keys = load_fingering_table(table_id).keys
    radii = {}
    for key in keys:
        closest = min((math.dist((key.x, key.y), (other.x, other.y)) for other in keys if other is not key),
                      default=0.0)
        radii[key.id] = min(WOODWIND_KEY_RADIUS, closest * WOODWIND_KEY_GAP) if closest > 0 else WOODWIND_KEY_RADIUS
    return radii


def woodwind_geometry(rect: QRectF, table_id: str) -> tuple[QRectF, dict[str, tuple[QPointF, float]]]:
    """(body, center and radius of each key) of the diagram of a table inside `rect`. The length of the instrument
    (and of the table) goes across and the body along the column of the main holes (the median of the x)."""
    keys = load_fingering_table(table_id).keys
    along = [key.y for key in keys]
    across = [key.x for key in keys]
    radii = woodwind_key_radii(table_id)
    margin = WOODWIND_KEY_RADIUS * 2
    source = QRectF(min(along) - margin, min(across) - margin, max(along) - min(along) + 2 * margin,
                    max(across) - min(across) + 2 * margin)
    scale, dx, dy = _fit_transform(source, rect)
    middle = statistics.median(across)
    body = QRectF(QPointF(min(along) * scale + dx, (middle - WOODWIND_BODY_HALF_WIDTH) * scale + dy),
                  QPointF(max(along) * scale + dx, (middle + WOODWIND_BODY_HALF_WIDTH) * scale + dy))
    places = {key.id: (QPointF(key.y * scale + dx, key.x * scale + dy),
                       min(max(4.0, radii[key.id] * scale), rect.height() * 0.09)) for key in keys}
    return body, places


def paint_woodwind(painter: QPainter, rect: QRectF, context: PanelContext, step: WoodwindStep | None) -> None:
    table = load_fingering_table(context.instrument.fingering_table)
    body, places = woodwind_geometry(rect, table.id)
    painter.setPen(QPen(theme.BORDER_STRONG, 1.0))
    painter.setBrush(theme.SURFACE_RAISED)
    painter.drawRoundedRect(body, body.height() / 2, body.height() / 2)
    fingering = step.fingering if step is not None else None
    pressed = fingering.keys if fingering is not None else frozenset()
    half = fingering.half if fingering is not None else frozenset()
    color = context.note_color
    for key_id, (center, radius) in places.items():
        if key_id in pressed and fingering.is_doubtful:
            # In doubt: hatched, not filled, so it is not mistaken for a reviewed fingering.
            _circle(painter, center, radius, theme.SURFACE, DOUBT_COLOR, 2.0)
            painter.setBrush(QBrush(DOUBT_COLOR, Qt.BrushStyle.BDiagPattern))
            painter.drawEllipse(center, radius, radius)
        elif key_id in pressed:
            _circle(painter, center, radius, color, color.lighter(130))
        elif key_id in half:
            _circle(painter, center, radius, theme.SURFACE, color)
            path = QPainterPath()
            path.moveTo(center)
            path.arcTo(QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius), 90, 180)
            path.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawPath(path)
        else:
            _circle(painter, center, radius, theme.SURFACE, theme.TEXT_FAINT,
                    style=Qt.PenStyle.DashLine if key_id in table.register_keys else Qt.PenStyle.SolidLine)
    if step is not None and fingering is None:
        _paint_diagram_notice(painter, rect, "?")


def _paint_diagram_notice(painter: QPainter, rect: QRectF, text: str) -> None:
    """A big mark over the diagram when the note has no fingering: it shows it is missing, not that it is open."""
    font = _font(min(rect.height() * 0.5, 96), QFont.Weight.Bold, True)
    color = QColor(UNCOVERED_COLOR)
    color.setAlpha(180)
    _centered_text(painter, rect.center(), text, font, color)


# Pistones.

@dataclass(frozen=True)
class ValveGeometry:
    """Center of each valve at rest (pressed it goes down `press_offset`), its radius and the trigger of the double
    horn."""

    centers: dict[int, QPointF]
    radius: float
    press_offset: float
    trigger: QRectF | None


def valve_geometry(rect: QRectF, instrument: Instrument) -> ValveGeometry:
    valves = instrument.valves or 3
    has_trigger = instrument.trigger_base is not None
    count = valves + int(has_trigger)
    radius = min(rect.height() * 0.28, rect.width() / (count * 2.8))
    gap = radius * 0.8
    left = rect.center().x() - (count * 2 * radius + (count - 1) * gap) / 2 + radius
    center_y = rect.center().y() - radius * 0.2
    trigger = None
    if has_trigger:
        trigger = QRectF(left - radius * 0.7, center_y - radius * 0.7, radius * 1.4, radius * 1.4)
        left += 2 * radius + gap
    centers = {valve: QPointF(left + (valve - 1) * (2 * radius + gap), center_y) for valve in range(1, valves + 1)}
    return ValveGeometry(centers, radius, radius * 0.25, trigger)


def paint_valves(painter: QPainter, rect: QRectF, context: PanelContext, step: BrassStep | None) -> None:
    geometry = valve_geometry(rect, context.instrument)
    radius = geometry.radius
    fingering = step.fingering if step is not None else None
    pressed = set(fingering.valves) if fingering is not None else set()
    number_font = _font(radius * 0.9, QFont.Weight.Bold, True)
    color = context.note_color
    if geometry.trigger is not None:
        is_on = fingering is not None and fingering.trigger
        painter.setPen(QPen(color if is_on else theme.TEXT_FAINT, 2.0))
        painter.setBrush(color if is_on else theme.SURFACE)
        painter.drawRoundedRect(geometry.trigger, radius * 0.3, radius * 0.3)
        _centered_text(painter, geometry.trigger.center(), "T", number_font,
                       theme.ON_ACCENT if is_on else theme.TEXT_MUTED)
    for valve, center in geometry.centers.items():
        is_down = valve in pressed
        # The pressed valve goes down: its cap is drawn lower and filled.
        bottom = QPointF(center.x(), center.y() + geometry.press_offset)
        cap = bottom if is_down else center
        _circle(painter, bottom, radius, theme.SURFACE_PRESSED, None)
        _circle(painter, cap, radius, color if is_down else theme.SURFACE_RAISED,
                color.lighter(130) if is_down else theme.TEXT_FAINT, 2.0)
        _centered_text(painter, cap, str(valve), number_font, theme.ON_ACCENT if is_down else theme.TEXT_MUTED)
    if step is not None and fingering is None:
        _paint_diagram_notice(painter, rect, "?")


# Trombone slide: 7 positions from the first (close to the mouthpiece) to the seventh.

@dataclass(frozen=True)
class SlideGeometry:
    """The fixed tubes (from `left` to the first position), the x of each position on the rail and its marks below."""

    left: float
    rail_y: float
    tube_gap: float
    positions: dict[int, float]
    marks: dict[int, QPointF]
    radius: float


def slide_geometry(rect: QRectF, instrument: Instrument) -> SlideGeometry:
    count = instrument.slide_positions or 7
    left = rect.left() + rect.width() * 0.08
    right = rect.right() - rect.width() * 0.04
    first_x = left + (right - left) * 0.12
    spacing = (right - first_x) / count
    rail_y = rect.center().y() - rect.height() * 0.1
    tube_gap = min(rect.height() * 0.18, 26.0)
    radius = min(spacing * 0.32, rect.height() * 0.14)
    marks_y = rail_y + tube_gap / 2 + radius + 10
    positions = {position: first_x + spacing * (position - 0.5) for position in range(1, count + 1)}
    marks = {position: QPointF(x, marks_y) for position, x in positions.items()}
    return SlideGeometry(left, rail_y, tube_gap, positions, marks, radius)


def paint_slide(painter: QPainter, rect: QRectF, context: PanelContext, step: BrassStep | None) -> None:
    geometry = slide_geometry(rect, context.instrument)
    fingering = step.fingering if step is not None else None
    current = fingering.slide_position if fingering is not None else None
    alternates = {option.slide_position for option in step.alternates} if step is not None else set()
    color = context.note_color
    rail_y, gap = geometry.rail_y, geometry.tube_gap
    # The fixed tubes and the outer slide stretched to the chosen position (closed without a note).
    painter.setPen(QPen(theme.BORDER_STRONG, 4.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for offset in (-gap / 2, gap / 2):
        painter.drawLine(QPointF(geometry.left, rail_y + offset), QPointF(geometry.positions[1], rail_y + offset))
    reach = geometry.positions[current or 1]
    start = geometry.left + (geometry.positions[1] - geometry.left) * 0.4
    outer = QPainterPath()
    outer.moveTo(QPointF(start, rail_y - gap / 2))
    outer.lineTo(QPointF(reach, rail_y - gap / 2))
    outer.arcTo(QRectF(reach - gap / 2, rail_y - gap / 2, gap, gap), 90, -180)
    outer.lineTo(QPointF(start, rail_y + gap / 2))
    painter.setPen(QPen(color if current else theme.TEXT_FAINT, 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(outer)
    mark_font = _font(theme.FONT_SIZE_TITLE, QFont.Weight.Bold, True)
    for position, center in geometry.marks.items():
        if position == current:
            _circle(painter, center, geometry.radius, color, color.lighter(130))
            _centered_text(painter, center, str(position), mark_font, theme.ON_ACCENT)
        elif position in alternates:
            _circle(painter, center, geometry.radius, None, color, 1.5)
            _centered_text(painter, center, str(position), mark_font, color)
        else:
            _circle(painter, center, geometry.radius, None, theme.TEXT_FAINT, 1.0)
            _centered_text(painter, center, str(position), mark_font, theme.TEXT_FAINT)
    if step is not None and fingering is None:
        _paint_diagram_notice(painter, rect, "?")


# Harmonica: the holes in a row, with blow on top and draw below.

@dataclass(frozen=True)
class HarmonicaGeometry:
    """The comb, the side of each hole and its rectangle, and the slide button of the chromatic."""

    comb: QRectF
    cell: float
    holes: dict[int, QRectF]
    slide_button: QRectF | None


def harmonica_geometry(rect: QRectF, layout_name: str) -> HarmonicaGeometry:
    layout = load_harmonica_layout(layout_name)
    count = len(layout.holes)
    slide_width = rect.width() * 0.1 if layout.kind == "chromatic" else 0.0
    cell = min((rect.width() - slide_width) / count, rect.height() * 0.42)
    comb = QRectF(rect.center().x() - (cell * count + slide_width) / 2, rect.center().y() - cell / 2, cell * count,
                  cell)
    holes = {hole: QRectF(comb.left() + (hole - 1) * cell, comb.top(), cell, cell).adjusted(3, 3, -3, -3)
             for hole, _, _ in layout.holes}
    button = (QRectF(comb.right() + 12, comb.top() + cell * 0.2, slide_width - 12, cell * 0.6)
              if slide_width else None)
    return HarmonicaGeometry(comb, cell, holes, button)


def paint_harmonica(painter: QPainter, rect: QRectF, context: PanelContext, step: HarmonicaStep | None) -> None:
    layout = load_harmonica_layout(context.instrument.layout)
    geometry = harmonica_geometry(rect, context.instrument.layout)
    comb, cell = geometry.comb, geometry.cell
    painter.setPen(QPen(theme.BORDER_STRONG, 1.5))
    painter.setBrush(theme.SURFACE_RAISED)
    painter.drawRoundedRect(comb.adjusted(-6, -6, 6, 6), 8, 8)
    option = step.option if step is not None else None
    alternates = {alternate.hole for alternate in step.alternates} if step is not None else set()
    color = context.note_color
    number_font = _font(min(cell * 0.38, 20), QFont.Weight.DemiBold, True)
    note_font = _font(min(cell * 0.24, 13), QFont.Weight.Medium)
    offset = key_offset(context.key_name)
    for hole, blow_midi, draw_midi in layout.holes:
        cell_rect = geometry.holes[hole]
        is_chosen = option is not None and option.hole == hole
        painter.setPen(QPen(color if is_chosen or hole in alternates else theme.BORDER, 1.5))
        painter.setBrush(color if is_chosen else theme.SURFACE)
        painter.drawRoundedRect(cell_rect, 4, 4)
        _centered_text(painter, cell_rect.center(), str(hole), number_font,
                       theme.ON_ACCENT if is_chosen else theme.TEXT_MUTED)
        # Blow on top and draw below: the note of each direction in the harmonica key.
        blow_color = color if is_chosen and option.blow else theme.TEXT_FAINT
        draw_color = color if is_chosen and not option.blow else theme.TEXT_FAINT
        _centered_text(painter, QPointF(cell_rect.center().x(), comb.top() - 14), format_note(blow_midi + offset)[:-1],
                       note_font, blow_color)
        _centered_text(painter, QPointF(cell_rect.center().x(), comb.bottom() + 16),
                       format_note(draw_midi + offset)[:-1], note_font, draw_color)
    caption_font = _font(theme.FONT_SIZE_CAPTION, QFont.Weight.Medium)
    painter.setFont(caption_font)
    painter.setPen(theme.TEXT_FAINT)
    metrics = QFontMetricsF(caption_font)
    blow_label = translate("FingeringViewers", "Blow")
    draw_label = translate("FingeringViewers", "Draw")
    painter.drawText(QPointF(comb.left() - metrics.horizontalAdvance(blow_label) - 12, comb.top() - 10), blow_label)
    painter.drawText(QPointF(comb.left() - metrics.horizontalAdvance(draw_label) - 12, comb.bottom() + 20), draw_label)
    if geometry.slide_button is not None:
        is_in = option is not None and option.slide
        painter.setPen(QPen(color if is_in else theme.TEXT_FAINT, 1.5))
        painter.setBrush(color if is_in else theme.SURFACE)
        painter.drawRoundedRect(geometry.slide_button, 6, 6)
        _centered_text(painter, geometry.slide_button.center(), translate("FingeringViewers", "Slide"), caption_font,
                       theme.ON_ACCENT if is_in else theme.TEXT_MUTED)
    if option is not None and option.is_bend:
        bend_font = _font(min(cell * 0.5, 28), QFont.Weight.Bold, True)
        center_x = geometry.holes[option.hole].center().x()
        mark = QPointF(center_x, comb.top() - 38 if option.blow else comb.bottom() + 40)
        _centered_text(painter, mark, BEND_MARK * option.bend_semitones, bend_font, color)
    if step is not None and option is None:
        _paint_diagram_notice(painter, rect, "?")


# Bandoneon: the 2 keyboards (left and right) and the bellows in the middle.

@dataclass(frozen=True)
class BandoneonGeometry:
    """Each keyboard (its label and its background), the center and radius of each button by (hand, number) and the
    bellows."""

    boards: dict[str, QRectF]
    backgrounds: dict[str, QRectF]
    buttons: dict[tuple[str, int], tuple[QPointF, float]]
    bellows: QRectF


def bandoneon_geometry(rect: QRectF) -> BandoneonGeometry:
    buttons = bandoneon.load_layout()
    bellows_width = min(rect.width() * 0.12, 90.0)
    board_width = (rect.width() - bellows_width) / 2
    boards = {"left": QRectF(rect.left(), rect.top(), board_width, rect.height()),
              "right": QRectF(rect.right() - board_width, rect.top(), board_width, rect.height())}
    backgrounds, places = {}, {}
    margin = BANDONEON_BUTTON_RADIUS * 1.6
    for hand, board in boards.items():
        hand_buttons = [button for button in buttons if button.hand == hand]
        xs = [button.x for button in hand_buttons]
        ys = [button.y for button in hand_buttons]
        source = QRectF(min(xs) - margin, min(ys) - margin, max(xs) - min(xs) + 2 * margin,
                        max(ys) - min(ys) + 2 * margin)
        scale, dx, dy = _fit_transform(source, board.adjusted(4, 18, -4, -4))
        backgrounds[hand] = QRectF(source.left() * scale + dx, source.top() * scale + dy, source.width() * scale,
                                   source.height() * scale)
        radius = max(4.0, BANDONEON_BUTTON_RADIUS * scale)
        for button in hand_buttons:
            places[(hand, button.number)] = (QPointF(button.x * scale + dx, button.y * scale + dy), radius)
    bellows = QRectF(rect.left() + board_width, rect.top() + 18, bellows_width, rect.height() - 22)
    return BandoneonGeometry(boards, backgrounds, places, bellows)


@dataclass(frozen=True)
class BandoneonLit:
    """What the bandoneon lights: the buttons that sound (place to (direction, note played)) and, for each lit note
    and in its own direction, the places that give the same note: `same` in its direction, `other` in the opposite one
    (place to the direction of the note they are an alternative of)."""

    lit: dict[tuple[str, int], tuple[str, int]]
    same: dict[tuple[str, int], str]
    other: dict[tuple[str, int], str]


def bandoneon_lit(step: BandoneonStep | None) -> BandoneonLit:
    """The lit buttons of a step and their alternatives. The alternatives come only from the notes lit in the step,
    each with the direction of its own note (a bass held from an earlier attack keeps its direction while the melody
    moves the bellows the other way)."""
    lit: dict[tuple[str, int], tuple[str, int]] = {}
    same: dict[tuple[str, int], str] = {}
    other: dict[tuple[str, int], str] = {}
    if step is None:
        return BandoneonLit(lit, same, other)
    for note in step.notes:
        chosen = note.choice.chosen
        lit[(chosen.hand, chosen.number)] = (chosen.direction, note.shown)
    for note in step.notes:
        direction = note.choice.chosen.direction
        for candidate in note.choice.same_direction:
            same.setdefault((candidate.hand, candidate.number), direction)
        for candidate in note.choice.other_direction:
            other.setdefault((candidate.hand, candidate.number), direction)
    for place in lit:
        same.pop(place, None)
        other.pop(place, None)
    return BandoneonLit(lit, same, other)


def paint_bandoneon(painter: QPainter, rect: QRectF, context: PanelContext, step: BandoneonStep | None) -> None:
    geometry = bandoneon_geometry(rect)
    direction = step.direction if step is not None else None
    state = bandoneon_lit(step)
    label_font = _font(theme.FONT_SIZE_CAPTION, QFont.Weight.DemiBold)
    hand_font = _font(theme.FONT_SIZE_CAPTION, QFont.Weight.Medium)
    hand_labels = {"left": translate("FingeringViewers", "Left hand"),
                   "right": translate("FingeringViewers", "Right hand")}
    for hand, board in geometry.boards.items():
        painter.setPen(QPen(theme.BORDER, 1.0))
        painter.setBrush(theme.SURFACE)
        painter.drawRoundedRect(geometry.backgrounds[hand], 10, 10)
        _draw_line(painter, board, board.top(), hand_labels[hand], hand_font, theme.TEXT_MUTED)
    for place, (center, radius) in geometry.buttons.items():
        if place in state.lit:
            button_direction, midi = state.lit[place]
            fill = direction_color(button_direction)
            _circle(painter, center, radius, fill, fill.lighter(130), 2.0)
            _centered_text(painter, center, format_note(midi), _font(radius * 0.62, QFont.Weight.Bold),
                           theme.ON_ACCENT)
        elif place in state.same:
            # Alternative in the direction of its note: a dashed ring.
            _circle(painter, center, radius, None, direction_color(state.same[place]), 1.5, Qt.PenStyle.DashLine)
        elif place in state.other:
            # Alternative in the opposite direction: a dashed ring in that direction, with "↔".
            opposite = _opposite_direction(state.other[place])
            _circle(painter, center, radius, None, direction_color(opposite), 1.5, Qt.PenStyle.DashLine)
            _centered_text(painter, center, "↔", label_font, direction_color(opposite))
        else:
            _circle(painter, center, radius, theme.SURFACE_RAISED, theme.BORDER_STRONG, 1.0)
    _paint_bellows(painter, geometry.bellows, direction)


def _opposite_direction(direction: str) -> str:
    return bandoneon.DIRECTION_CLOSE if direction == DIRECTION_OPEN else DIRECTION_OPEN


def _paint_bellows(painter: QPainter, rect: QRectF, direction: str | None) -> None:
    """The zigzag bellows, wider when opening, with arrows outward (opening) or inward (closing)."""
    color = direction_color(direction) if direction is not None else theme.TEXT_FAINT
    folds = 6
    is_open = direction == DIRECTION_OPEN
    half_width = rect.width() * (0.32 if is_open else 0.18)
    top, bottom = rect.top() + rect.height() * 0.12, rect.bottom() - rect.height() * 0.28
    path = QPainterPath()
    center_x = rect.center().x()
    for fold in range(folds + 1):
        y = top + (bottom - top) * fold / folds
        x = center_x + (half_width if fold % 2 else -half_width)
        if fold == 0:
            path.moveTo(QPointF(x, y))
        else:
            path.lineTo(QPointF(x, y))
    painter.setPen(QPen(color, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    if direction is None:
        return
    arrow = "←  →" if is_open else "→  ←"
    font = _font(theme.FONT_SIZE_TITLE, QFont.Weight.Bold)
    _centered_text(painter, QPointF(center_x, bottom + rect.height() * 0.1), arrow, font, color)
    label = (translate("FingeringViewers", "Opening") if is_open else translate("FingeringViewers", "Closing"))
    _centered_text(painter, QPointF(center_x, bottom + rect.height() * 0.2), label,
                   _font(theme.FONT_SIZE_CAPTION, QFont.Weight.DemiBold), color)


# Button accordion: the right hand with pitch from left to right and row 1 on top.

ACCORDION_BUTTON_FRACTION = 0.44
ACCORDION_MARGIN = 0.9
NATURAL_PITCH_CLASSES = frozenset((0, 2, 4, 5, 7, 9, 11))


@dataclass(frozen=True)
class AccordionGeometry:
    """The center and radius of each button by (row, number) and the keyboard background."""

    background: QRectF
    buttons: dict[tuple[int, int], tuple[QPointF, float]]
    row_labels: dict[int, QPointF]


def accordion_geometry(rect: QRectF, system: str, row_count: int) -> AccordionGeometry:
    buttons = button_accordion.load_buttons(system, row_count)
    unit = button_accordion.COLUMN_SEMITONES
    margin = ACCORDION_MARGIN
    source = QRectF(button_accordion.LOWEST_MIDI / unit - margin - 0.6, -margin,
                    (button_accordion.HIGHEST_MIDI - button_accordion.LOWEST_MIDI) / unit + 2 * margin + 0.6,
                    (row_count - 1) * button_accordion.ROW_SPACING + 2 * margin)
    scale, dx, dy = _fit_transform(source, rect.adjusted(0, 18, 0, 0))
    places = {(button.row, button.number): (QPointF(button.y * scale + dx, button.x * scale + dy),
                                            ACCORDION_BUTTON_FRACTION * scale)
              for button in buttons}
    background = QRectF(source.left() * scale + dx, source.top() * scale + dy, source.width() * scale,
                        source.height() * scale)
    labels = {row: QPointF((button_accordion.LOWEST_MIDI / unit - 0.9) * scale + dx,
                           (row - 1) * button_accordion.ROW_SPACING * scale + dy)
              for row in range(1, row_count + 1)}
    return AccordionGeometry(background, places, labels)


def paint_button_accordion(painter: QPainter, rect: QRectF, context: PanelContext,
                           step: ButtonAccordionStep | None) -> None:
    geometry = accordion_geometry(rect, context.system, context.row_count)
    lit, alternatives = {}, set()
    if step is not None:
        for note in step.notes:
            lit[(note.button.row, note.button.number)] = note.shown
            alternatives.update((button.row, button.number) for button in note.alternatives)
    accent = context.note_color
    painter.setPen(QPen(theme.BORDER, 1.0))
    painter.setBrush(theme.SURFACE)
    painter.drawRoundedRect(geometry.background, 10, 10)
    system_text = translate("FingeringViewers", "System {system}, %n rows", None, context.row_count).format(
        system=context.system)
    _draw_line(painter, rect, rect.top(), system_text, _font(theme.FONT_SIZE_CAPTION, QFont.Weight.Medium),
               theme.TEXT_MUTED)
    for row, point in geometry.row_labels.items():
        _centered_text(painter, point, str(row), _font(theme.FONT_SIZE_CAPTION, QFont.Weight.DemiBold),
                       theme.TEXT_MUTED)
    for button in button_accordion.load_buttons(context.system, context.row_count):
        place = (button.row, button.number)
        center, radius = geometry.buttons[place]
        font = _font(radius * 0.7, QFont.Weight.Bold)
        if place in lit:
            _circle(painter, center, radius, accent, accent.lighter(130), 2.0)
            _centered_text(painter, center, format_note(lit[place]), font, theme.ON_ACCENT)
            continue
        is_natural = button.midi % 12 in NATURAL_PITCH_CLASSES
        if place in alternatives:
            _circle(painter, center, radius, theme.SURFACE_RAISED if is_natural else theme.BACKGROUND, accent, 1.5,
                    Qt.PenStyle.DashLine)
        else:
            _circle(painter, center, radius, theme.SURFACE_RAISED if is_natural else theme.BACKGROUND,
                    theme.BORDER_STRONG, 1.0)
        _centered_text(painter, center, format_note(button.midi), _font(radius * 0.55, QFont.Weight.Medium),
                       theme.TEXT_MUTED if is_natural else theme.TEXT_FAINT)


# Piano accordion: the treble keyboard of the right hand on top (lowest key on the left) and the Stradella bass of the
# left hand below, its 6 rows from the bellows (counterbass) outward, each one shifted a little to the right as on the
# instrument, and its 20 columns along the circle of fifths.

STRADELLA_ROW_SHIFT = 0.3  # how far each row sits to the right of the one before, in columns
STRADELLA_BUTTON_FRACTION = 0.4  # radius over the distance between 2 columns
KEYBOARD_SHARE = 0.4  # share of the height for the treble keyboard above the bass
SIDE_KEYBOARD_SHARE = 0.42  # share of the width for the treble keyboard beside the bass
STRADELLA_LABEL_WIDTH = 86.0  # room for the row names left of the grid
PIANO_ACCORDION_CAPTION = 18.0  # height of the caption of each hand
PIANO_ACCORDION_GAP = 10.0
BLACK_KEY_LENGTH = 0.62


def stradella_label(button: stradella.StradellaButton) -> str:
    """The short name of a button as accordion music writes it: the note of a bass or counterbass button (its row
    tells them apart) and the root with M, m, 7 or d on a chord."""
    if button.row == stradella.ROW_BASS:
        return button.root_name
    if button.row == stradella.ROW_COUNTERBASS:
        return NOTE_NAMES[button.pitch_classes[0]]
    return button.root_name + {stradella.ROW_MAJOR: "M", stradella.ROW_MINOR: "m", stradella.ROW_SEVENTH: "7",
                               stradella.ROW_DIMINISHED: "d"}[button.row]


def stradella_row_name(row: str) -> str:
    names = {stradella.ROW_COUNTERBASS: translate("FingeringViewers", "Counterbass"),
             stradella.ROW_BASS: translate("FingeringViewers", "Bass"),
             stradella.ROW_MAJOR: translate("FingeringViewers", "Major"),
             stradella.ROW_MINOR: translate("FingeringViewers", "Minor"),
             stradella.ROW_SEVENTH: translate("FingeringViewers", "7th"),
             stradella.ROW_DIMINISHED: translate("FingeringViewers", "Dim.")}
    return names[row]


def stradella_button_text(button: stradella.StradellaButton) -> str:
    """Row and root of a button, for the note column ("Bass C", "Major chord G")."""
    texts = {stradella.ROW_COUNTERBASS: translate("FingeringViewers", "Counterbass {note} (column {root})"),
             stradella.ROW_BASS: translate("FingeringViewers", "Bass {root}"),
             stradella.ROW_MAJOR: translate("FingeringViewers", "Major chord {root}"),
             stradella.ROW_MINOR: translate("FingeringViewers", "Minor chord {root}"),
             stradella.ROW_SEVENTH: translate("FingeringViewers", "7th chord {root}"),
             stradella.ROW_DIMINISHED: translate("FingeringViewers", "Diminished chord {root}")}
    return texts[button.row].format(root=button.root_name, note=NOTE_NAMES[button.pitch_classes[0]])


@dataclass(frozen=True)
class PianoAccordionGeometry:
    """The treble keyboard (its caption, background and each key by MIDI pitch) and the Stradella bass (its caption,
    background, each button by (row, column) and the place of each row name)."""

    keyboard_caption: QRectF
    keyboard: QRectF
    keys: dict[int, QRectF]
    bass_caption: QRectF
    bass: QRectF
    buttons: dict[tuple[str, int], tuple[QPointF, float]]
    row_labels: dict[str, QPointF]

    def places(self) -> dict[tuple, tuple[QPointF, float]]:
        """Where a ring closes on each key (("right", pitch)) and on each bass button ((row, column))."""
        places: dict[tuple, tuple[QPointF, float]] = dict(self.buttons)
        for midi, key in self.keys.items():
            center_y = key.top() + key.height() * (0.7 if not is_black_key(midi) else 0.6)
            places[("right", midi)] = (QPointF(key.center().x(), center_y), max(4.0, key.width() * 0.45))
        return places


def _stradella_step(area: QRectF) -> float:
    """The distance between 2 bass buttons that fits the grid (with its row names) in `area`."""
    label_width = min(STRADELLA_LABEL_WIDTH, area.width() * 0.18)
    columns = stradella.COLUMN_COUNT + STRADELLA_ROW_SHIFT * (len(stradella.ROWS) - 1)
    return max(1.0, min((area.width() - label_width) / columns, area.height() / len(stradella.ROWS)))


def piano_accordion_geometry(rect: QRectF, low: int, high: int) -> PianoAccordionGeometry:
    """The keyboard above the bass grid, or beside it when that gives bigger buttons (a wide and low panel)."""
    stacked_keyboard = (rect.height() - 2 * PIANO_ACCORDION_CAPTION - PIANO_ACCORDION_GAP) * KEYBOARD_SHARE
    stacked_bass = QRectF(rect.left(), rect.top() + 2 * PIANO_ACCORDION_CAPTION + PIANO_ACCORDION_GAP
                          + stacked_keyboard, rect.width(), 0.0)
    stacked_bass.setBottom(rect.bottom())
    side_width = rect.width() * SIDE_KEYBOARD_SHARE
    side_bass = QRectF(rect.left() + side_width + PIANO_ACCORDION_GAP, rect.top() + PIANO_ACCORDION_CAPTION,
                       rect.width() - side_width - PIANO_ACCORDION_GAP, rect.height() - PIANO_ACCORDION_CAPTION)
    if _stradella_step(side_bass) > _stradella_step(stacked_bass) * 1.15:
        # Beside: the keys no longer than a real keyboard is deep for its width.
        keyboard_height = min(rect.height() - PIANO_ACCORDION_CAPTION, side_width * 0.28)
        keyboard = QRectF(rect.left(), rect.top() + PIANO_ACCORDION_CAPTION, side_width, keyboard_height)
        keyboard_caption = QRectF(rect.left(), rect.top(), side_width, PIANO_ACCORDION_CAPTION)
        area = side_bass
    else:
        keyboard = QRectF(rect.left(), rect.top() + PIANO_ACCORDION_CAPTION, rect.width(), max(10.0, stacked_keyboard))
        keyboard_caption = QRectF(rect.left(), rect.top(), rect.width(), PIANO_ACCORDION_CAPTION)
        area = stacked_bass
    first = UNIT_LAYOUT[low - KEYBOARD_LOWEST_PITCH][0]
    last = UNIT_LAYOUT[high - KEYBOARD_LOWEST_PITCH][0] + UNIT_LAYOUT[high - KEYBOARD_LOWEST_PITCH][1]
    unit = keyboard.width() / max(last - first, 1.0)
    keys = {}
    for midi in range(low, high + 1):
        x, width = UNIT_LAYOUT[midi - KEYBOARD_LOWEST_PITCH]
        length = keyboard.height() * (BLACK_KEY_LENGTH if is_black_key(midi) else 1.0)
        keys[midi] = QRectF(keyboard.left() + (x - first) * unit, keyboard.top(), width * unit, length)
    label_width = min(STRADELLA_LABEL_WIDTH, area.width() * 0.18)
    rows = len(stradella.ROWS)
    columns = stradella.COLUMN_COUNT + STRADELLA_ROW_SHIFT * (rows - 1)
    step = _stradella_step(area)
    radius = max(3.0, step * STRADELLA_BUTTON_FRACTION)
    grid_left = area.left() + label_width + (area.width() - label_width - step * columns) / 2
    grid_top = area.top()
    buttons, labels = {}, {}
    for row_index, row in enumerate(stradella.ROWS):
        y = grid_top + (row_index + 0.5) * step
        shift = STRADELLA_ROW_SHIFT * row_index
        for column in range(stradella.COLUMN_COUNT):
            buttons[(row, column)] = (QPointF(grid_left + (column + shift + 0.5) * step, y), radius)
        labels[row] = QPointF(max(area.left(), grid_left - label_width), y)
    bass = QRectF(grid_left - step * 0.15, grid_top, step * (columns + 0.3), step * rows)
    caption_left = max(area.left(), grid_left - label_width)
    caption_top = max(rect.top(), grid_top - PIANO_ACCORDION_CAPTION)
    bass_caption = QRectF(caption_left, caption_top, rect.right() - caption_left, PIANO_ACCORDION_CAPTION)
    return PianoAccordionGeometry(keyboard_caption, keyboard, keys, bass_caption, bass, buttons, labels)


def paint_piano_accordion(painter: QPainter, rect: QRectF, context: PanelContext,
                          step: PianoAccordionStep | None) -> None:
    low, high = context.instrument.range_low, context.instrument.range_high
    geometry = piano_accordion_geometry(rect, low, high)
    lit_keys = {note.shown for note in step.notes if not note.is_left} if step is not None else set()
    lit_buttons = {(note.button.row, note.button.column) for note in step.notes if note.is_left} if step else set()
    caption_font = _font(theme.FONT_SIZE_CAPTION, QFont.Weight.Medium)
    _draw_line(painter, geometry.keyboard_caption, geometry.keyboard_caption.top(),
               translate("FingeringViewers", "Right hand: treble keyboard"), caption_font, theme.TEXT_MUTED)
    _draw_line(painter, geometry.bass_caption, geometry.bass_caption.top(),
               translate("FingeringViewers", "Left hand: Stradella bass"), caption_font, theme.TEXT_MUTED)
    _paint_treble_keys(painter, geometry, lit_keys)
    painter.setPen(QPen(theme.BORDER, 1.0))
    painter.setBrush(theme.SURFACE)
    painter.drawRoundedRect(geometry.bass, 8, 8)
    for row, point in geometry.row_labels.items():
        font = _font(theme.FONT_SIZE_CAPTION, QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(theme.TEXT_MUTED)
        metrics = QFontMetricsF(font)
        painter.drawText(QPointF(point.x(), point.y() + (metrics.ascent() - metrics.descent()) / 2),
                         stradella_row_name(row))
    for (row, column), (center, radius) in geometry.buttons.items():
        button = stradella.StradellaButton(row, column)
        is_c = column == stradella.C_COLUMN and row == stradella.ROW_BASS
        font = _font(radius * 0.7, QFont.Weight.Bold)
        if (row, column) in lit_buttons:
            _circle(painter, center, radius, theme.LEFT_HAND, theme.LEFT_HAND.lighter(130), 2.0)
            _centered_text(painter, center, stradella_label(button), font, theme.ON_ACCENT)
            continue
        # The C bass carries a mark (a dent on the instrument), drawn as a stronger ring.
        outline = theme.TEXT_MUTED if is_c else theme.BORDER_STRONG
        _circle(painter, center, radius, theme.SURFACE_RAISED if row == stradella.ROW_BASS else theme.BACKGROUND,
                outline, 1.6 if is_c else 1.0)
        if row in (stradella.ROW_BASS, stradella.ROW_COUNTERBASS) and radius >= 7:
            _centered_text(painter, center, stradella_label(button), _font(radius * 0.62, QFont.Weight.Medium),
                           theme.TEXT_MUTED if row == stradella.ROW_BASS else theme.TEXT_FAINT)


def _paint_treble_keys(painter: QPainter, geometry: PianoAccordionGeometry, lit: set[int]) -> None:
    """White keys first and black ones on top; the lit ones in the right hand color, with their name; each C named."""
    accent = theme.RIGHT_HAND
    for is_black in (False, True):
        for midi, key in geometry.keys.items():
            if is_black_key(midi) != is_black:
                continue
            if midi in lit:
                fill = accent
            elif is_black:
                fill = theme.BACKGROUND
            else:
                fill = theme.SURFACE_RAISED
            painter.setPen(QPen(theme.BORDER_STRONG, 1.0))
            painter.setBrush(fill)
            painter.drawRoundedRect(key.adjusted(0.5, 0, -0.5, 0), 2, 2)
            if midi in lit or (midi % 12 == 0 and not is_black):
                font = _font(min(key.width() * 0.62, theme.FONT_SIZE_SMALL), QFont.Weight.Bold if midi in lit
                             else QFont.Weight.Medium)
                center = QPointF(key.center().x(), key.bottom() - max(8.0, key.height() * 0.14))
                if is_black:
                    center = QPointF(key.center().x(), key.bottom() + 9.0)
                color = theme.ON_ACCENT if midi in lit and not is_black else (accent if midi in lit
                                                                              else theme.TEXT_FAINT)
                _centered_text(painter, center, format_note(midi), font, color)


def button_places(context: PanelContext, panel_rect: QRectF) -> dict[tuple, tuple[QPointF, float]]:
    """The center and radius of each button in the panel of `panel_rect` (the key of a button is (hand, number) on
    the bandoneon, (row, number) on the button accordion and ("right", pitch) or (row, column) on the piano
    accordion); empty if the panel is too small to draw the diagram."""
    rects = panel_rects(panel_rect)
    if rects is None or rects[1].width() <= 20:
        return {}
    diagram_rect = rects[1]
    if context.viewer == BANDONEON_VIEWER:
        return bandoneon_geometry(diagram_rect).buttons
    if context.viewer == PIANO_ACCORDION_VIEWER:
        return piano_accordion_geometry(diagram_rect, context.instrument.range_low,
                                        context.instrument.range_high).places()
    return accordion_geometry(diagram_rect, context.system, context.row_count).buttons


def cue_places(context: PanelContext, panel_rect: QRectF) -> dict[tuple, CueSpot]:
    """Where the approach cue of a coming note closes on the diagram of the panel at `panel_rect`: each key a woodwind
    fingering presses ("key", id), each valve ("valve", number) and the trigger ("trigger",), each slide position
    ("position", number), each harmonica hole ("hole", number, shaped like its cell) and each button of the bandoneon
    and the accordions (as `button_places`). A round spot is born at most halfway to its nearest neighbor. Empty if
    the panel is too small to draw the diagram."""
    rects = panel_rects(panel_rect)
    if rects is None or rects[1].width() <= 20:
        return {}
    diagram_rect = rects[1]
    viewer = context.viewer
    if viewer == WOODWIND_VIEWER:
        _, keys = woodwind_geometry(diagram_rect, context.instrument.fingering_table)
        return with_rooms({("key", key_id): place for key_id, place in keys.items()})
    if viewer == VALVES_VIEWER:
        geometry = valve_geometry(diagram_rect, context.instrument)
        places = {("valve", valve): (center, geometry.radius) for valve, center in geometry.centers.items()}
        if geometry.trigger is not None:
            places[("trigger",)] = (geometry.trigger.center(), geometry.trigger.width() / 2)
        return with_rooms(places)
    if viewer == SLIDE_VIEWER:
        geometry = slide_geometry(diagram_rect, context.instrument)
        return with_rooms({("position", position): (center, geometry.radius)
                           for position, center in geometry.marks.items()})
    if viewer == HARMONICA_VIEWER:
        holes = harmonica_geometry(diagram_rect, context.instrument.layout).holes
        return {("hole", hole): KeySpot(rect) for hole, rect in holes.items()}
    return with_rooms(button_places(context, panel_rect))


DIAGRAM_PAINTERS = {
    WOODWIND_VIEWER: paint_woodwind,
    VALVES_VIEWER: paint_valves,
    SLIDE_VIEWER: paint_slide,
    HARMONICA_VIEWER: paint_harmonica,
    BANDONEON_VIEWER: paint_bandoneon,
    BUTTON_ACCORDION_VIEWER: paint_button_accordion,
    PIANO_ACCORDION_VIEWER: paint_piano_accordion,
}
