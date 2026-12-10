"""Dibujo con QPainter del panel de los visores de digitación (llaves, pistones, vara, armónica y bandoneón): a la
izquierda la nota grande con su altura real o escrita y lo que hay que tocar, a la derecha el diagrama del
instrumento con lo que se aprieta encendido.

El panel cambia solo cuando cambia la nota, así que la escena lo pinta en una imagen (una vez por nota y tamaño) y
la sube a la GPU; lo que se mueve en cada cuadro (el carril de notas) va como rectángulos de la escena. Lo mismo se
dibuja fuera de pantalla, así que la exportación de video sale de este código.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from functools import cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen

from zapada.app.ui import theme
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.live_text import translate
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    BUTTON_ACCORDION_VIEWER,
    HARMONICA_VIEWER,
    PITCH_CONCERT,
    SLIDE_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
    BandoneonStep,
    BrassStep,
    ButtonAccordionStep,
    HarmonicaStep,
    WoodwindStep,
)
from zapada.instruments import bandoneon, button_accordion
from zapada.instruments.bandoneon import DIRECTION_OPEN
from zapada.instruments.brass import BrassFingering
from zapada.instruments.catalog import load_fingering_table
from zapada.instruments.harmonica import HarmonicaOption, harmonica_symbol, key_offset, load_harmonica_layout
from zapada.instruments.model import Instrument
from zapada.instruments.notes import format_note

PANEL_PADDING = 16
INFO_MIN_WIDTH = 180
INFO_MAX_WIDTH = 300
INFO_WIDTH_FRACTION = 0.3
# Colores del sentido del fuelle: no son los de las manos (ámbar y celeste), que en el bandoneón ya dicen los tableros.
OPENING_COLOR = theme.SUCCESS
CLOSING_COLOR = theme.VIOLET
DOUBT_COLOR = theme.ACCENT
UNCOVERED_COLOR = theme.DANGER
BEND_MARK = "'"
# Convención provisoria de la corredera de la cromática (la de signos de armónica sigue abierta, decisión 8).
SLIDE_MARK = "<"
# Tamaño en las coordenadas de las tablas y la disposición del bandoneón.
WOODWIND_KEY_RADIUS = 7.0
WOODWIND_BODY_HALF_WIDTH = 16.0
WOODWIND_KEY_GAP = 0.42  # radio máximo como fracción de la distancia entre las 2 llaves más cercanas
BANDONEON_BUTTON_RADIUS = 11.0


def direction_color(direction: str) -> QColor:
    return OPENING_COLOR if direction == DIRECTION_OPEN else CLOSING_COLOR


def valves_text(fingering: BrassFingering) -> str:
    """Pistones como se escriben en una tabla: "0" al aire, "1-3", y "T" delante con el gatillo del corno ("T" solo
    es el gatillo al aire)."""
    valves = "-".join(str(valve) for valve in fingering.valves)
    if fingering.trigger:
        return f"T {valves}".strip()
    return valves or "0"


def harmonica_text(option: HarmonicaOption) -> str:
    """Soplar `4`, aspirar `-4`; cada semitono de benda suma un apóstrofo y la corredera de la cromática un `<`."""
    return harmonica_symbol(option.hole, option.blow) + BEND_MARK * option.bend_semitones + (
        SLIDE_MARK if option.slide else "")


@dataclass(frozen=True)
class PanelContext:
    """Lo que el panel necesita además del paso: el visor, la ficha, Escrita o Altura real, la tonalidad de la
    armónica y el color de la parte (RGBA, para que el contexto sirva de clave de la imagen)."""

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
    """El texto de la columna izquierda: título, nota grande, otra altura, digitación y avisos (de arriba abajo)."""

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
    """(columna de la nota, diagrama) dentro del panel; None si el panel es demasiado chico para dibujarlos."""
    inner = rect.adjusted(PANEL_PADDING, PANEL_PADDING, -PANEL_PADDING, -PANEL_PADDING)
    if inner.width() < 40 or inner.height() < 30:
        return None
    left_width = info_width(inner.width())
    return (QRectF(inner.left(), inner.top(), left_width, inner.height()),
            QRectF(inner.left() + left_width + PANEL_PADDING, inner.top(), inner.width() - left_width - PANEL_PADDING,
                   inner.height()))


def paint_panel(painter: QPainter, rect: QRectF, context: PanelContext, step, is_next: bool) -> None:
    """El panel completo para un paso (None sin nota): fondo, columna de la nota y diagrama."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.fillRect(rect, theme.BACKGROUND)
    rects = panel_rects(rect)
    if rects is None:
        painter.restore()
        return
    info_rect, diagram_rect = rects
    _paint_info(painter, info_rect, info_lines(context, step, is_next), is_next)
    if diagram_rect.width() > 20:
        painter.setOpacity(0.55 if is_next else 1.0)
        DIAGRAM_PAINTERS[context.viewer](painter, diagram_rect, context, step)
        painter.setOpacity(1.0)
    painter.restore()


def _pitch_lines(context: PanelContext, sounding: int, written: int) -> tuple[str, str]:
    """(nota grande, otra altura): la escrita grande y la real chica, o al revés con Altura real. En un instrumento
    que no transpone hay una sola altura."""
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
        fingering = step.fingering.label or translate("FingeringViewers", "Register {register}").format(
            register=step.fingering.register)
        if step.alternates == 1:
            fingering += "  " + translate("FingeringViewers", "(1 alternate)")
        elif step.alternates:
            fingering += "  " + translate("FingeringViewers", "({count} alternates)").format(count=step.alternates)
        if step.fingering.is_doubtful:
            warnings.append((translate("FingeringViewers", "In doubt: {reason}").format(
                reason=step.fingering.doubt), DOUBT_COLOR.rgba()))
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
    other = translate("FingeringViewers", "System {system}, {rows} rows").format(system=context.system,
                                                                                 rows=context.row_count)
    return top_notes_text(step.notes), other, _accordion_fingering_text(step), []


def _bandoneon_lines(_context: PanelContext, step: BandoneonStep) -> StepLines:
    fingering = (translate("FingeringViewers", "Opening the bellows") if step.direction == DIRECTION_OPEN
                 else translate("FingeringViewers", "Closing the bellows"))
    return top_notes_text(step.notes), "", fingering, []


STEP_LINES = {WoodwindStep: _woodwind_lines, BrassStep: _brass_lines, HarmonicaStep: _harmonica_lines,
              ButtonAccordionStep: _accordion_lines, BandoneonStep: _bandoneon_lines}


def top_notes_text(notes, count: int = 3) -> str:
    """The highest `count` notes of a chord of buttons, and how many more there are ("C5  A4  F4 +2")."""
    text = "  ".join(format_note(item.shown) for item in sorted(notes, key=lambda item: -item.shown)[:count])
    return text + (f" +{len(notes) - count}" if len(notes) > count else "")


def octave_shift(step) -> int:
    """The octaves a step was moved to fit the instrument; for a chord of buttons, the largest of its notes."""
    if isinstance(step, (ButtonAccordionStep, BandoneonStep)):
        return max((item.octaves for item in step.notes), key=abs, default=0)
    return step.octaves


def info_lines(context: PanelContext, step, is_next: bool) -> InfoLines:
    caption = instrument_name(context.instrument.id, context.instrument.name)
    if is_next:
        caption = translate("FingeringViewers", "Next: {instrument}").format(instrument=caption)
    if step is None:
        return InfoLines(caption, "", "", "")
    note, other, fingering, warnings = STEP_LINES[type(step)](context, step)
    octave_warning = _octave_warning(octave_shift(step))
    if octave_warning is not None:
        warnings.append(octave_warning)
    return InfoLines(caption, note, other, fingering, tuple(warnings))


def _accordion_fingering_text(step: ButtonAccordionStep) -> str:
    """Fila y botón de cada nota (hasta 3) y, con 5 filas, el botón que la repite."""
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
    if option.bend_semitones == 1:
        text += ", " + translate("FingeringViewers", "bend 1 semitone")
    elif option.is_bend:
        text += ", " + translate("FingeringViewers", "bend {semitones} semitones").format(
            semitones=option.bend_semitones)
    if option.slide:
        text += ", " + translate("FingeringViewers", "slide in")
    return text


def _paint_info(painter: QPainter, rect: QRectF, lines: InfoLines, is_next: bool) -> None:
    """Columna de la nota: el título, la nota grande, la otra altura, la digitación y los avisos."""
    note_size = min(72.0, max(22.0, rect.height() * 0.34))
    if lines.note:
        # Un acorde del bandoneón puede no entrar: la nota se achica hasta el ancho de la columna.
        width = QFontMetricsF(_font(note_size, QFont.Weight.DemiBold, True)).horizontalAdvance(lines.note)
        note_size = max(16.0, min(note_size, note_size * rect.width() / max(width, 1.0)))
    y = rect.top()
    caption_font = _font(theme.FONT_SIZE_SMALL, QFont.Weight.Medium)
    y = _draw_line(painter, rect, y, lines.caption, caption_font, theme.TEXT_MUTED)
    note_color = theme.TEXT_MUTED if is_next else theme.TEXT
    y = _draw_line(painter, rect, y + 2, lines.note or "-", _font(note_size, QFont.Weight.DemiBold, True),
                   note_color if lines.note else theme.TEXT_FAINT)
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
    """(escala, dx, dy) que ponen `source` centrado dentro de `target` sin deformarlo."""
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


# Maderas: la tabla de digitación de la ficha, con el cuerpo acostado (la boquilla a la izquierda).

@cache
def woodwind_key_radii(table_id: str) -> dict[str, float]:
    """Radio de cada llave en coordenadas de la tabla: el de omisión o, si tiene una vecina cerca (las palmas del
    saxo), menos de la mitad de la distancia a la más cercana, para que no se pisen."""
    keys = load_fingering_table(table_id).keys
    radii = {}
    for key in keys:
        closest = min((math.dist((key.x, key.y), (other.x, other.y)) for other in keys if other is not key),
                      default=0.0)
        radii[key.id] = min(WOODWIND_KEY_RADIUS, closest * WOODWIND_KEY_GAP) if closest > 0 else WOODWIND_KEY_RADIUS
    return radii


def woodwind_geometry(rect: QRectF, table_id: str) -> tuple[QRectF, dict[str, tuple[QPointF, float]]]:
    """(cuerpo, centro y radio de cada llave) del diagrama de una tabla dentro de `rect`. El largo del instrumento
    (y de la tabla) va a lo ancho y el cuerpo por la columna de los agujeros principales (la mediana de las x)."""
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
            # En duda: rayada, no llena, para que no se confunda con una digitación revisada.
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
    """Una marca grande sobre el diagrama cuando la nota no tiene digitación: se ve que falta, no que es al aire."""
    font = _font(min(rect.height() * 0.5, 96), QFont.Weight.Bold, True)
    color = QColor(UNCOVERED_COLOR)
    color.setAlpha(180)
    _centered_text(painter, rect.center(), text, font, color)


# Pistones.

@dataclass(frozen=True)
class ValveGeometry:
    """Centro de cada pistón en reposo (apretado baja `press_offset`), su radio y el gatillo del corno doble."""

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
        # El pistón apretado baja: su tapa se dibuja más abajo y llena.
        bottom = QPointF(center.x(), center.y() + geometry.press_offset)
        cap = bottom if is_down else center
        _circle(painter, bottom, radius, theme.SURFACE_PRESSED, None)
        _circle(painter, cap, radius, color if is_down else theme.SURFACE_RAISED,
                color.lighter(130) if is_down else theme.TEXT_FAINT, 2.0)
        _centered_text(painter, cap, str(valve), number_font, theme.ON_ACCENT if is_down else theme.TEXT_MUTED)
    if step is not None and fingering is None:
        _paint_diagram_notice(painter, rect, "?")


# Vara del trombón: 7 posiciones de la primera (cerca de la boquilla) a la séptima.

@dataclass(frozen=True)
class SlideGeometry:
    """Los tubos fijos (de `left` a la primera posición), la x de cada posición sobre el riel y sus marcas debajo."""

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
    # Los tubos fijos y la vara exterior estirada hasta la posición elegida (cerrada sin nota).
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


# Armónica: los agujeros en fila, con soplar arriba y aspirar abajo.

@dataclass(frozen=True)
class HarmonicaGeometry:
    """El peine, el lado de cada agujero y su rectángulo, y el botón de la corredera de la cromática."""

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
        # Soplar arriba y aspirar abajo: la nota de cada sentido en la tonalidad de la armónica.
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


# Bandoneón: los 2 tableros (izquierda y derecha) y el fuelle en el medio.

@dataclass(frozen=True)
class BandoneonGeometry:
    """Cada tablero (su rótulo y su fondo), el centro y el radio de cada botón por (mano, número) y el fuelle."""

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


def paint_bandoneon(painter: QPainter, rect: QRectF, context: PanelContext, step: BandoneonStep | None) -> None:
    geometry = bandoneon_geometry(rect)
    direction = step.direction if step is not None else None
    lit, same, other = {}, set(), set()
    if step is not None:
        for note in step.notes:
            choice = note.choice
            lit[(choice.chosen.hand, choice.chosen.number)] = (choice.chosen.direction, note.shown)
            same.update((candidate.hand, candidate.number) for candidate in choice.same_direction)
            other.update((candidate.hand, candidate.number) for candidate in choice.other_direction)
    label_font = _font(theme.FONT_SIZE_CAPTION, QFont.Weight.DemiBold)
    hand_font = _font(theme.FONT_SIZE_CAPTION, QFont.Weight.Medium)
    hand_labels = {"left": translate("FingeringViewers", "Left hand"),
                   "right": translate("FingeringViewers", "Right hand")}
    for hand, board in geometry.boards.items():
        painter.setPen(QPen(theme.BORDER, 1.0))
        painter.setBrush(theme.SURFACE)
        painter.drawRoundedRect(geometry.backgrounds[hand], 10, 10)
        _draw_line(painter, board, board.top(), hand_labels[hand], hand_font, theme.TEXT_MUTED)
    other_direction = bandoneon.DIRECTION_CLOSE if direction == DIRECTION_OPEN else DIRECTION_OPEN
    for place, (center, radius) in geometry.buttons.items():
        if place in lit:
            button_direction, midi = lit[place]
            fill = direction_color(button_direction)
            _circle(painter, center, radius, fill, fill.lighter(130), 2.0)
            _centered_text(painter, center, format_note(midi), _font(radius * 0.62, QFont.Weight.Bold),
                           theme.ON_ACCENT)
        elif place in same and direction is not None:
            # Alternativa del mismo sentido: tenue, con línea sólida.
            faint = QColor(direction_color(direction))
            faint.setAlpha(70)
            _circle(painter, center, radius, faint, direction_color(direction), 1.5)
        elif place in other and direction is not None:
            # Alternativa del otro sentido: punteada, con "↔".
            _circle(painter, center, radius, None, direction_color(other_direction), 1.5, Qt.PenStyle.DotLine)
            _centered_text(painter, center, "↔", label_font, direction_color(other_direction))
        else:
            _circle(painter, center, radius, theme.SURFACE_RAISED, theme.BORDER_STRONG, 1.0)
    _paint_bellows(painter, geometry.bellows, direction)


def _paint_bellows(painter: QPainter, rect: QRectF, direction: str | None) -> None:
    """El fuelle en zigzag, más abierto al abrir, con flechas hacia afuera (abriendo) o hacia adentro (cerrando)."""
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


# Acordeón de botones: la mano derecha con la altura de izquierda a derecha y la fila 1 arriba.

ACCORDION_BUTTON_FRACTION = 0.44
ACCORDION_MARGIN = 0.9
NATURAL_PITCH_CLASSES = frozenset((0, 2, 4, 5, 7, 9, 11))


@dataclass(frozen=True)
class AccordionGeometry:
    """El centro y el radio de cada botón por (fila, número) y el fondo del teclado."""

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
    _draw_line(painter, rect, rect.top(), translate("FingeringViewers", "System {system}, {rows} rows").format(
        system=context.system, rows=context.row_count), _font(theme.FONT_SIZE_CAPTION, QFont.Weight.Medium),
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
            faint = QColor(accent)
            faint.setAlpha(70)
            _circle(painter, center, radius, faint, accent, 1.5)
        else:
            _circle(painter, center, radius, theme.SURFACE_RAISED if is_natural else theme.BACKGROUND,
                    theme.BORDER_STRONG, 1.0)
        _centered_text(painter, center, format_note(button.midi), _font(radius * 0.55, QFont.Weight.Medium),
                       theme.TEXT_MUTED if is_natural else theme.TEXT_FAINT)


def button_places(context: PanelContext, panel_rect: QRectF) -> dict[tuple, tuple[QPointF, float]]:
    """El centro y el radio de cada botón en el panel de `panel_rect` (la clave de un botón es (mano, número) en el
    bandoneón y (fila, número) en el acordeón); vacío si el panel es demasiado chico para dibujar el diagrama."""
    rects = panel_rects(panel_rect)
    if rects is None or rects[1].width() <= 20:
        return {}
    diagram_rect = rects[1]
    if context.viewer == BANDONEON_VIEWER:
        return bandoneon_geometry(diagram_rect).buttons
    return accordion_geometry(diagram_rect, context.system, context.row_count).buttons


DIAGRAM_PAINTERS = {
    WOODWIND_VIEWER: paint_woodwind,
    VALVES_VIEWER: paint_valves,
    SLIDE_VIEWER: paint_slide,
    HARMONICA_VIEWER: paint_harmonica,
    BANDONEON_VIEWER: paint_bandoneon,
    BUTTON_ACCORDION_VIEWER: paint_button_accordion,
}
