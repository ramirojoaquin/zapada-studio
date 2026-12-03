"""Ajustes de vista por obra (Transcripcion/view.json): alineación del teclado, cascada y paneles (docs/formats.md)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from zapada.app.key_geometry import KEYBOARD_MODES, GeometryError, ManualAlignment
from zapada.errors import CodedError
from zapada.harmony import find_key

FORMAT_VERSION = 1
VIEW_FILE_NAME = "view.json"
ROLL_MODES = ("scroll", "falling")
# Versiones anteriores tenían la partitura como tercer modo del rollo; hoy es un panel aparte.
LEGACY_SCORE_ROLL_MODE = "score"
DEFAULT_ROLL_MODE = "scroll"
# Paneles del escenario que se muestran u ocultan; la partitura empieza oculta.
PARTS = ("video", "keyboard", "roll", "score")
# Vistas del visor de partitura: el pentagrama fijo (por omisión) y las dos de partitura entera.
SCORE_LAYOUTS = ("notes", "pages", "strip")
DEFAULT_SCORE_LAYOUT = "notes"
DEFAULT_PARTS_VISIBLE = {"video": True, "keyboard": True, "roll": True, "score": False}
DEFAULT_SPECTROGRAM_OPACITY_PERCENT = 75
DEFAULT_NOTES_VISIBLE = True
DEFAULT_STATISTICS_VISIBLE = True
MIN_LOOKAHEAD_SECONDS = 1.0
MAX_LOOKAHEAD_SECONDS = 12.0
DEFAULT_LOOKAHEAD_SECONDS = 4.0
# Visores del escenario (VIS-03, VIS-04, VIS-25): el id es el de su ficha en el catálogo de instrumentos. "piano" es
# el teclado con el rollo o la cascada; "staff", "roll" y "tablature" son los visores genéricos.
# Visores de cuerdas (F9a): guitarra, bajo, ukelele (y cuerdas pulsadas chicas) y cuerdas frotadas.
STRING_VIEWERS = ("guitar", "bass-4-string", "ukulele", "violin")
VIEWERS = ("piano", "staff", "roll", "tablature", *STRING_VIEWERS)
MAX_STAGE_SLOTS = 2
# Proporción entre el visor de arriba y el de abajo cuando el escenario está dividido (VIS-07).
DEFAULT_SPLIT_SIZES = (1, 1)
# Alturas que se recuerdan en los ajustes de la app por modo del rollo: video, visores y, dentro del visor de piano,
# las dos partes en el orden del modo (scroll: teclado y notas; falling: notas y teclado).
STAGE_SIZE_COUNT = 4


STRING_LABEL_MODES = ("fingers", "notes", "intervals")
STRUM_LANE, TABLATURE_LANE = "strum", "tablature"
STRING_LANES = (STRUM_LANE, TABLATURE_LANE)
STRUM_PATTERNS = ("suggested", "down", "alternate")
MAX_CAPO_FRET = 12
MAX_POSITION = 12


class ViewStateError(CodedError):
    """view.json no se pudo leer, no es válido o no se pudo guardar."""


def clamp_lookahead(seconds: float) -> float:
    return max(MIN_LOOKAHEAD_SECONDS, min(MAX_LOOKAHEAD_SECONDS, float(seconds)))

# Modo de teclado de las versiones que alineaban con la calibración del video, que ya no existe.
LEGACY_ALIGNED_MODE = "aligned"


@dataclass(frozen=True)
class StageSlot:
    """Un lugar del escenario: qué visor muestra y de qué parte (la pista de `parts.Part.track`; vacío es la parte
    del usuario, la de Yo toco o, sin ella, la de piano)."""

    viewer: str
    part: str = ""


DEFAULT_STAGE_SLOTS = (StageSlot("piano"),)


@dataclass(frozen=True)
class StringViewerSettings:
    """Opciones de un visor de cuerdas (docs/formats.md, `stage.string_viewers`). `instrument` y `tuning` vacíos son
    la ficha de la parte y su primera afinación; `position` 0 es automática; `lane` vacío es el de omisión del visor
    (rasgueo en el ukelele, tablatura en los demás)."""

    instrument: str = ""
    tuning: str = ""
    capo: int = 0
    position: int = 0
    labels: str = "fingers"
    lane: str = ""
    pattern: str = "suggested"
    is_compact: bool = False


def _string_field(raw: dict, key: str, kind: type, viewer: str, default):
    value = raw.get(key, default)
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise ViewStateError("view-field-invalid", field=f"stage.string_viewers.{viewer}.{key}", value=repr(value))
    return value


def parse_string_viewers(raw: object) -> dict[str, StringViewerSettings]:
    if not isinstance(raw, dict):
        raise ViewStateError("view-field-invalid", field="stage.string_viewers", value=repr(raw))
    parsed = {}
    for viewer, options in raw.items():
        if viewer not in STRING_VIEWERS or not isinstance(options, dict):
            raise ViewStateError("view-field-invalid", field="stage.string_viewers", value=repr(viewer))
        defaults = StringViewerSettings()
        settings = StringViewerSettings(
            instrument=_string_field(options, "instrument", str, viewer, defaults.instrument),
            tuning=_string_field(options, "tuning", str, viewer, defaults.tuning),
            capo=_string_field(options, "capo", int, viewer, defaults.capo),
            position=_string_field(options, "position", int, viewer, defaults.position),
            labels=_string_field(options, "labels", str, viewer, defaults.labels),
            lane=_string_field(options, "lane", str, viewer, defaults.lane),
            pattern=_string_field(options, "pattern", str, viewer, defaults.pattern),
            is_compact=_string_field(options, "compact", bool, viewer, defaults.is_compact))
        checks = {"capo": 0 <= settings.capo <= MAX_CAPO_FRET, "position": 0 <= settings.position <= MAX_POSITION,
                  "labels": settings.labels in STRING_LABEL_MODES, "lane": settings.lane in ("", *STRING_LANES),
                  "pattern": settings.pattern in STRUM_PATTERNS}
        for key, is_valid in checks.items():
            if not is_valid:
                raise ViewStateError("view-field-invalid", field=f"stage.string_viewers.{viewer}.{key}",
                                     value=repr(options.get(key)))
        parsed[viewer] = settings
    return parsed


def build_string_viewers(string_viewers: dict[str, StringViewerSettings]) -> dict:
    return {viewer: {"instrument": settings.instrument, "tuning": settings.tuning, "capo": settings.capo,
                     "position": settings.position, "labels": settings.labels, "lane": settings.lane,
                     "pattern": settings.pattern, "compact": settings.is_compact}
            for viewer, settings in string_viewers.items() if settings != StringViewerSettings()}


def legacy_stage_slots(panels: dict[str, bool]) -> tuple[StageSlot, ...]:
    """Los visores de un view.json sin `stage`: la partitura arriba si se veía y el piano si se veía el teclado o
    las notas, como el escenario de antes."""
    slots = []
    if panels.get("score", DEFAULT_PARTS_VISIBLE["score"]):
        slots.append(StageSlot("staff"))
    if panels.get("keyboard", True) or panels.get("roll", True):
        slots.append(StageSlot("piano"))
    return tuple(slots)


def _parse_stage(document: dict) -> tuple[tuple[StageSlot, ...], tuple[int, int], str,
                                         dict[str, StringViewerSettings]]:
    stage = document.get("stage", {})
    if not isinstance(stage, dict):
        raise ViewStateError("view-field-invalid", field="stage", value=repr(stage))
    raw_slots = stage.get("slots", [])
    if not isinstance(raw_slots, list) or len(raw_slots) > MAX_STAGE_SLOTS:
        raise ViewStateError("view-field-invalid", field="stage.slots", value=repr(raw_slots))
    slots = []
    for raw in raw_slots:
        viewer = raw.get("viewer") if isinstance(raw, dict) else None
        part = raw.get("part", "") if isinstance(raw, dict) else None
        if viewer not in VIEWERS or not isinstance(part, str) or viewer in (slot.viewer for slot in slots):
            raise ViewStateError("view-field-invalid", field="stage.slots", value=repr(raw))
        slots.append(StageSlot(viewer, part))
    split_sizes = stage.get("split_sizes", list(DEFAULT_SPLIT_SIZES))
    if (not isinstance(split_sizes, list) or len(split_sizes) != 2
            or not all(isinstance(size, int) and not isinstance(size, bool) and size >= 0 for size in split_sizes)
            or sum(split_sizes) == 0):
        raise ViewStateError("view-field-invalid", field="stage.split_sizes", value=repr(split_sizes))
    tablature_instrument = stage.get("tablature_instrument", "")
    if not isinstance(tablature_instrument, str):
        raise ViewStateError("view-field-invalid", field="stage.tablature_instrument", value=repr(tablature_instrument))
    return tuple(slots), (split_sizes[0], split_sizes[1]), tablature_instrument, parse_string_viewers(
        stage.get("string_viewers", {}))


@dataclass
class ViewSettings:
    keyboard_mode: str = "full"
    manual_alignment: ManualAlignment | None = None
    lookahead_seconds: float = DEFAULT_LOOKAHEAD_SECONDS
    roll_mode: str = DEFAULT_ROLL_MODE
    is_notes_visible: bool = DEFAULT_NOTES_VISIBLE
    is_statistics_visible: bool = DEFAULT_STATISTICS_VISIBLE
    panels: dict[str, bool] = field(default_factory=dict)
    score_layout: str = DEFAULT_SCORE_LAYOUT
    staff_key: str = ""  # Key.label() de la tonalidad del pentagrama fijo; vacío es sin tonalidad
    stage_slots: tuple[StageSlot, ...] = DEFAULT_STAGE_SLOTS
    split_sizes: tuple[int, int] = DEFAULT_SPLIT_SIZES
    tablature_instrument: str = ""  # ficha con la que lee la tablatura; vacío, la de la parte (o la guitarra)
    string_viewers: dict[str, StringViewerSettings] = field(default_factory=dict)


def parse_view_document(document: dict) -> ViewSettings:
    if document.get("version") != FORMAT_VERSION:
        raise ViewStateError("view-version-unsupported", version=str(document.get("version")))
    defaults = ViewSettings()
    keyboard = document.get("keyboard", {})
    mode = keyboard.get("mode", defaults.keyboard_mode)
    if mode == LEGACY_ALIGNED_MODE:
        mode = defaults.keyboard_mode
    if mode not in KEYBOARD_MODES:
        raise ViewStateError("view-field-invalid", field="keyboard.mode", value=str(mode))
    roll = document.get("roll", {})
    roll_mode = roll.get("mode", defaults.roll_mode)
    is_legacy_score = roll_mode == LEGACY_SCORE_ROLL_MODE
    if is_legacy_score:
        roll_mode = defaults.roll_mode
    if roll_mode not in ROLL_MODES:
        raise ViewStateError("view-field-invalid", field="roll.mode", value=str(roll_mode))
    is_notes_visible = roll.get("notes_visible", defaults.is_notes_visible)
    if not isinstance(is_notes_visible, bool):
        raise ViewStateError("view-field-invalid", field="roll.notes_visible", value=repr(is_notes_visible))
    is_statistics_visible = roll.get("statistics_visible", defaults.is_statistics_visible)
    if not isinstance(is_statistics_visible, bool):
        raise ViewStateError("view-field-invalid", field="roll.statistics_visible", value=repr(is_statistics_visible))
    try:
        manual_document = keyboard.get("manual")
        manual = ManualAlignment.from_dict(manual_document) if manual_document else None
        lookahead = clamp_lookahead(roll.get("lookahead_seconds", defaults.lookahead_seconds))
        panels = {str(name): bool(is_visible) for name, is_visible in document.get("panels", {}).items()}
    except (GeometryError, TypeError, ValueError, AttributeError) as error:
        raise ViewStateError("view-invalid", str(error)) from error
    if is_legacy_score:
        panels.setdefault("score", True)
    score_layout = document.get("score_layout", defaults.score_layout)
    if score_layout not in SCORE_LAYOUTS:
        raise ViewStateError("view-field-invalid", field="score_layout", value=repr(score_layout))
    staff_key = document.get("staff_key", defaults.staff_key)
    if not isinstance(staff_key, str) or (staff_key and find_key(staff_key) is None):
        raise ViewStateError("view-field-invalid", field="staff_key", value=repr(staff_key))
    if "stage" in document:
        stage_slots, split_sizes, tablature_instrument, string_viewers = _parse_stage(document)
    else:
        stage_slots, split_sizes, tablature_instrument = legacy_stage_slots(panels), DEFAULT_SPLIT_SIZES, ""
        string_viewers = {}
    return ViewSettings(keyboard_mode=mode, manual_alignment=manual, lookahead_seconds=lookahead,
                        roll_mode=roll_mode, is_notes_visible=is_notes_visible,
                        is_statistics_visible=is_statistics_visible, panels=panels, score_layout=score_layout,
                        staff_key=staff_key, stage_slots=stage_slots, split_sizes=split_sizes,
                        tablature_instrument=tablature_instrument, string_viewers=string_viewers)


def build_view_document(settings: ViewSettings) -> dict:
    keyboard: dict = {"mode": settings.keyboard_mode}
    if settings.manual_alignment is not None:
        keyboard["manual"] = settings.manual_alignment.to_dict()
    return {
        "version": FORMAT_VERSION,
        "keyboard": keyboard,
        "roll": {"mode": settings.roll_mode, "lookahead_seconds": round(clamp_lookahead(settings.lookahead_seconds), 2),
                 "notes_visible": settings.is_notes_visible,
                 "statistics_visible": settings.is_statistics_visible},
        "panels": dict(settings.panels),
        "score_layout": settings.score_layout,
        "staff_key": settings.staff_key,
        "stage": {"slots": [{"viewer": slot.viewer, "part": slot.part} for slot in settings.stage_slots],
                  "split_sizes": list(settings.split_sizes),
                  "tablature_instrument": settings.tablature_instrument,
                  "string_viewers": build_string_viewers(settings.string_viewers)},
    }


def read_view_file(path: Path) -> ViewSettings:
    """Lee view.json; un archivo que no existe son los ajustes por omisión."""
    if not path.is_file():
        return ViewSettings()
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ViewStateError("view-unreadable", str(error), path=str(path)) from error
    if not isinstance(document, dict):
        raise ViewStateError("view-not-object", path=str(path))
    return parse_view_document(document)


def write_view_file(path: Path, settings: ViewSettings) -> None:
    """Escritura atómica: archivo temporal en la misma carpeta y rename (igual que markers.json)."""
    document = build_view_document(settings)
    temporary = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as error:
        raise ViewStateError("view-unsaveable", str(error), path=str(path)) from error
