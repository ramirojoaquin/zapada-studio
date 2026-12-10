"""Ajustes de vista por obra (Transcripcion/view.json): alineación del teclado, cascada y paneles (docs/formats.md)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import write_json_atomically
from zapada.instruments.keyboard_geometry import KEYBOARD_MODES, GeometryError, ManualAlignment
from zapada.score.harmony import CHORD_STYLES, find_key

FORMAT_VERSION = 1
VIEW_FILE_NAME = "view.json"
ROLL_MODES = ("scroll", "falling")
# Versiones anteriores tenían la partitura como tercer modo del rollo; hoy es un panel aparte.
LEGACY_SCORE_ROLL_MODE = "score"
DEFAULT_ROLL_MODE = "scroll"
# Paneles del escenario que se muestran u ocultan; la partitura empieza oculta.
CHORD_SOURCES = ("audio", "notes")
DEFAULT_CHORD_SOURCE = "audio"
DEFAULT_CHORD_STYLE = "names"
PARTS = ("video", "keyboard", "roll", "score")
# Vistas del visor de partitura: el pentagrama fijo (por omisión) y las dos de partitura entera.
SCORE_LAYOUTS = ("notes", "pages", "strip")
DEFAULT_SCORE_LAYOUT = "notes"
DEFAULT_PARTS_VISIBLE = {"video": True, "keyboard": True, "roll": True, "score": False}
DEFAULT_SPECTROGRAM_OPACITY_PERCENT = 75
DEFAULT_NOTES_VISIBLE = True
DEFAULT_FINGERING_VISIBLE = False
DEFAULT_STATISTICS_VISIBLE = True
MIN_LOOKAHEAD_SECONDS = 1.0
MAX_LOOKAHEAD_SECONDS = 12.0
DEFAULT_LOOKAHEAD_SECONDS = 4.0
# Visores del escenario (VIS-03, VIS-04, VIS-25): "piano" es el teclado con el rollo o la cascada; "staff", "roll" y
# "tablature" son los visores genéricos (sus fichas en el catálogo). Los de cuerdas (F9a, string_viewer) tienen el
# id de su ficha: guitarra, bajo, ukelele (y cuerdas pulsadas chicas) y cuerdas frotadas. Los de digitación (F9b,
# fingering_lines) leen la parte en una ficha de su familia: "woodwind" (llaves), "valves" (pistones), "slide"
# (vara), "harmonica", "bandoneon" y "button-accordion". "drum-kit" es la batería (VIS-16), "voice" la voz (VIS-17) y "karaoke" la letra
# de la obra (LYR-06), de F9c.
STRING_VIEWERS = ("guitar", "bass-4-string", "ukulele", "violin")
VIEWERS = ("piano", "staff", "roll", "tablature", *STRING_VIEWERS, "woodwind", "valves", "slide", "harmonica",
           "bandoneon", "button-accordion", "drum-kit", "voice",
           "karaoke")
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
CAPO_VIEWERS = ("guitar", "ukulele")  # los visores que usan la cejilla de la obra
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


# Opciones por visor (`stage.viewer_options` de view.json): un objeto por visor con solo las opciones que difieren
# de su valor por omisión. Las de los visores de digitación son textos (`fingering_lines.OPTION_*`); las de los de
# cuerdas, las de `StringViewerSettings` con el tipo de cada una; las de la batería, la voz y el pentagrama, las de
# `SONG_VIEWER_OPTIONS`. F9a las guardaba aparte, en `stage.string_viewers`, y F9c en `stage.options`, con el mismo
# formato de un objeto por visor: se siguen leyendo de ahí y se vuelven a guardar en `viewer_options`.
ViewerOptions = dict[str, dict[str, str | int | bool | list[str]]]
LEGACY_STRING_VIEWERS_KEY = "string_viewers"
LEGACY_SONG_OPTIONS_KEY = "options"
# Opción "notes" de los visores con una línea de tiempo (R12): cómo se dibujan las notas que pasan por el cabezal.
# Vacío es la representación propia del visor (la de omisión); "scroll" y "falling" son el rollo horizontal y la
# cascada del visor de piano, con su propio eje de alturas, en lugar del carril de tiempo. La batería no tiene
# alturas: su "scroll" es el de siempre y "falling" deja caer sus piezas como columnas hacia el kit.
NOTES_OPTION = "notes"
NOTES_OWN = ""
NOTES_MODES = ROLL_MODES
NOTES_VIEWERS = ("roll", "tablature", *STRING_VIEWERS, "woodwind", "valves", "slide", "harmonica", "bandoneon",
                 "button-accordion", "drum-kit", "voice")
# Opciones de los visores de batería y voz y del pentagrama (F9c), con su valor por omisión: la batería en carriles
# (`lanes`) o pentagrama (`staff`) y los carriles que no se muestran y si se ve el dibujo del kit (`kit`); la letra y la curva de la voz original en el
# visor de voz; el pentagrama en altura escrita (`written`) o real (`concert`).
DRUM_LAYOUTS = ("lanes", "staff")
STAFF_PITCHES = ("written", "concert")
# Qué ve el visor de voz: el rollo, el karaoke o los dos juntos. Vacío es el de omisión, que depende de la obra: los
# dos si tiene letra y el rollo si no (`resolve_voice_mode`).
VOICE_MODES = ("roll", "karaoke", "both")
VOICE_MODE_AUTOMATIC = ""
SONG_VIEWER_OPTIONS: dict[str, dict[str, str | bool | tuple[str, ...]]] = {
    "drum-kit": {"layout": DRUM_LAYOUTS[0], "hidden_lanes": (), "kit": True},
    "voice": {"lyrics": True, "original_curve": True, "mode": VOICE_MODE_AUTOMATIC},
    "staff": {"pitch": STAFF_PITCHES[0]},
}
SONG_OPTION_CHOICES = {("drum-kit", "layout"): DRUM_LAYOUTS, ("staff", "pitch"): STAFF_PITCHES,
                       ("voice", "mode"): (VOICE_MODE_AUTOMATIC, *VOICE_MODES)}


def resolve_voice_mode(mode: str, has_lyrics: bool) -> str:
    """El modo del visor de voz que se ve: el elegido o, sin elegir, los dos con letra y el rollo sin ella."""
    if mode != VOICE_MODE_AUTOMATIC:
        return mode
    return "both" if has_lyrics else "roll"


@dataclass(frozen=True)
class StringViewerSettings:
    """Opciones de un visor de cuerdas (docs/formats.md, `stage.viewer_options`). `instrument` y `tuning` vacíos son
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


# Nombre de cada opción de cuerdas en view.json y su campo en `StringViewerSettings`.
STRING_OPTION_FIELDS = {"instrument": "instrument", "tuning": "tuning", "capo": "capo", "position": "position",
                        "labels": "labels", "lane": "lane", "pattern": "pattern", "compact": "is_compact"}


def string_viewer_settings(viewer: str, options: dict, field_path: str = "stage.viewer_options"
                           ) -> StringViewerSettings:
    """Las opciones de un visor de cuerdas leídas de su objeto de view.json (las que faltan, por omisión)."""
    defaults = StringViewerSettings()
    values = {}
    for name, field_name in STRING_OPTION_FIELDS.items():
        default = getattr(defaults, field_name)
        value = options.get(name, default)
        if isinstance(value, bool) != isinstance(default, bool) or not isinstance(value, type(default)):
            raise ViewStateError("view-field-invalid", field=f"{field_path}.{viewer}.{name}", value=repr(value))
        values[field_name] = value
    settings = StringViewerSettings(**values)
    checks = {"capo": 0 <= settings.capo <= MAX_CAPO_FRET, "position": 0 <= settings.position <= MAX_POSITION,
              "labels": settings.labels in STRING_LABEL_MODES, "lane": settings.lane in ("", *STRING_LANES),
              "pattern": settings.pattern in STRUM_PATTERNS}
    for name, is_valid in checks.items():
        if not is_valid:
            raise ViewStateError("view-field-invalid", field=f"{field_path}.{viewer}.{name}",
                                 value=repr(options.get(name)))
    return settings


def string_viewer_options(settings: StringViewerSettings) -> dict[str, str | int | bool]:
    """El objeto de view.json de las opciones de un visor de cuerdas: solo las que no son las de omisión."""
    defaults = StringViewerSettings()
    return {name: getattr(settings, field_name) for name, field_name in STRING_OPTION_FIELDS.items()
            if getattr(settings, field_name) != getattr(defaults, field_name)}


def song_viewer_option(options: ViewerOptions, viewer: str, name: str) -> str | bool | tuple[str, ...]:
    """Una opción de la batería, la voz o el pentagrama: la guardada o, si no hay, la de omisión."""
    value = options.get(viewer, {}).get(name, SONG_VIEWER_OPTIONS[viewer][name])
    return tuple(value) if isinstance(value, list) else value


def song_viewer_options(viewer: str, options: dict, field_path: str = "stage.viewer_options"
                        ) -> dict[str, str | bool | list[str]]:
    """Valida las opciones de la batería, la voz o el pentagrama y deja solo las que difieren de la de omisión. Un
    nombre desconocido se ignora, como en los de cuerdas."""
    defaults = SONG_VIEWER_OPTIONS[viewer]
    kept: dict[str, str | bool | list[str]] = {}
    for name, value in options.items():
        if name not in defaults:
            continue
        default = defaults[name]
        if isinstance(default, tuple):
            is_valid = isinstance(value, (list, tuple)) and all(isinstance(entry, str) for entry in value)
        else:
            is_valid = (type(value) is type(default)
                        and value in SONG_OPTION_CHOICES.get((viewer, name), (value,)))
        if not is_valid:
            raise ViewStateError("view-field-invalid", field=f"{field_path}.{viewer}.{name}", value=repr(value))
        if isinstance(default, tuple):
            if value:
                kept[name] = list(value)
        elif value != default:
            kept[name] = value
    return kept


def merge_viewer_options(*groups: ViewerOptions) -> ViewerOptions:
    """Junta las opciones de las familias de visores: cada visor con las opciones de todas."""
    merged: ViewerOptions = {}
    for group in groups:
        for viewer, values in group.items():
            merged.setdefault(viewer, {}).update(values)
    return merged


def viewer_notes_mode(options: ViewerOptions, viewer: str) -> str:
    """Cómo dibuja las notas el visor: `NOTES_OWN` (su representación) o uno de `NOTES_MODES`."""
    return str(options.get(viewer, {}).get(NOTES_OPTION, NOTES_OWN))


def _parse_viewer_options(raw: object, field_path: str, viewers: tuple[str, ...]) -> ViewerOptions:
    """Valida las opciones por visor de `field_path` y las deja sin las de omisión."""
    if not isinstance(raw, dict):
        raise ViewStateError("view-field-invalid", field=field_path, value=repr(raw))
    parsed: ViewerOptions = {}
    for viewer, options in raw.items():
        if viewer not in viewers or not isinstance(options, dict) or not all(isinstance(name, str)
                                                                            for name in options):
            raise ViewStateError("view-field-invalid", field=field_path, value=repr({viewer: options}))
        notes_mode = NOTES_OWN
        if viewer in NOTES_VIEWERS and NOTES_OPTION in options:
            notes_mode = options[NOTES_OPTION]
            if notes_mode not in (NOTES_OWN, *NOTES_MODES):
                raise ViewStateError("view-field-invalid", field=f"{field_path}.{viewer}.{NOTES_OPTION}",
                                     value=repr(notes_mode))
            options = {name: value for name, value in options.items() if name != NOTES_OPTION}
        if viewer in STRING_VIEWERS:
            options = string_viewer_options(string_viewer_settings(viewer, options, field_path))
        elif viewer in SONG_VIEWER_OPTIONS:
            options = song_viewer_options(viewer, options, field_path)
        elif not all(isinstance(value, str) for value in options.values()):
            raise ViewStateError("view-field-invalid", field=f"{field_path}.{viewer}", value=repr(options))
        else:
            # En los de digitación, un texto vacío es el valor por omisión.
            options = {name: value for name, value in options.items() if value}
        if notes_mode:
            options = {**options, NOTES_OPTION: notes_mode}
        if options:
            parsed[viewer] = dict(options)
    return parsed


def legacy_stage_slots(panels: dict[str, bool]) -> tuple[StageSlot, ...]:
    """Los visores de un view.json sin `stage`: la partitura arriba si se veía y el piano si se veía el teclado o
    las notas, como el escenario de antes."""
    slots = []
    if panels.get("score", DEFAULT_PARTS_VISIBLE["score"]):
        slots.append(StageSlot("staff"))
    if panels.get("keyboard", True) or panels.get("roll", True):
        slots.append(StageSlot("piano"))
    return tuple(slots)


def _parse_stage(document: dict) -> tuple[tuple[StageSlot, ...], tuple[int, int], str, ViewerOptions]:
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
    legacy_options = _parse_viewer_options(stage.get(LEGACY_STRING_VIEWERS_KEY, {}),
                                           f"stage.{LEGACY_STRING_VIEWERS_KEY}", STRING_VIEWERS)
    legacy_song_options = _parse_viewer_options(stage.get(LEGACY_SONG_OPTIONS_KEY, {}),
                                                f"stage.{LEGACY_SONG_OPTIONS_KEY}", tuple(SONG_VIEWER_OPTIONS))
    raw_options = stage.get("viewer_options", {})
    viewer_options = _parse_viewer_options(raw_options, "stage.viewer_options", VIEWERS)
    # Un visor que está en `viewer_options` gana aunque ahí tenga solo las de omisión.
    legacy = {viewer: options for viewer, options in {**legacy_options, **legacy_song_options}.items()
              if viewer not in raw_options}
    return tuple(slots), (split_sizes[0], split_sizes[1]), tablature_instrument, {**legacy, **viewer_options}


def _parse_chords(document: dict, defaults: ViewSettings, viewer_options: ViewerOptions) -> tuple[str, str, bool, int]:
    chords = document.get("chords", {})
    if not isinstance(chords, dict):
        raise ViewStateError("view-field-invalid", field="chords", value=repr(chords))
    source = chords.get("source", defaults.chord_source)
    if source not in CHORD_SOURCES:
        raise ViewStateError("view-field-invalid", field="chords.source", value=repr(source))
    style = chords.get("style", defaults.chord_style)
    if style not in CHORD_STYLES:
        raise ViewStateError("view-field-invalid", field="chords.style", value=repr(style))
    is_simplified = chords.get("simplified", defaults.is_chord_simplified)
    if not isinstance(is_simplified, bool):
        raise ViewStateError("view-field-invalid", field="chords.simplified", value=repr(is_simplified))
    if "capo" in chords:
        capo = chords["capo"]
        if not isinstance(capo, int) or isinstance(capo, bool) or not 0 <= capo <= MAX_CAPO_FRET:
            raise ViewStateError("view-field-invalid", field="chords.capo", value=repr(capo))
    else:
        # Un view.json anterior guardaba la cejilla en cada visor de cuerdas: la de la guitarra o el ukelele.
        capo = max((viewer_options.get(viewer, {}).get("capo", 0) for viewer in CAPO_VIEWERS), default=0)
    return source, style, is_simplified, int(capo)


@dataclass
class ViewSettings:
    keyboard_mode: str = "full"
    manual_alignment: ManualAlignment | None = None
    lookahead_seconds: float = DEFAULT_LOOKAHEAD_SECONDS
    roll_mode: str = DEFAULT_ROLL_MODE
    is_notes_visible: bool = DEFAULT_NOTES_VISIBLE
    is_fingering_visible: bool = DEFAULT_FINGERING_VISIBLE
    is_statistics_visible: bool = DEFAULT_STATISTICS_VISIBLE
    panels: dict[str, bool] = field(default_factory=dict)
    score_layout: str = DEFAULT_SCORE_LAYOUT
    staff_key: str = ""  # Key.label() de la tonalidad del pentagrama fijo; vacío es sin tonalidad
    chord_source: str = DEFAULT_CHORD_SOURCE  # de dónde salen los acordes de la vista Notes: "audio" o "notes"
    chord_style: str = DEFAULT_CHORD_STYLE  # cómo se escriben: "names", "degrees" o "both"
    is_chord_simplified: bool = False  # solo la tríada de cada acorde
    chord_capo: int = 0  # una cejilla por obra: la de la hoja de acordes, la guitarra y el ukelele; 0, sin cejilla
    stage_slots: tuple[StageSlot, ...] = DEFAULT_STAGE_SLOTS
    split_sizes: tuple[int, int] = DEFAULT_SPLIT_SIZES
    tablature_instrument: str = ""  # ficha con la que lee la tablatura; vacío, la de la parte (o la guitarra)
    # Opciones de cada visor (las de cuerdas, digitación, batería, voz y pentagrama); sin entrada, las de omisión.
    viewer_options: ViewerOptions = field(default_factory=dict)
    # La parte abierta desde la multipista (su pista); vacío, todas las partes (MTK-05).
    open_part_track: str = ""
    # El mezclador acoplado bajo la multipista: abierto, su alto en píxeles (0, el de omisión) y si ocupa
    # toda el área de trabajo.
    is_mixer_open: bool = False
    mixer_height: int = 0
    is_mixer_maximized: bool = False


def _object_field(block: dict, name: str, field_path: str) -> dict:
    """A block of view.json that must be a JSON object (an empty one when it is missing)."""
    value = block.get(name, {})
    if not isinstance(value, dict):
        raise ViewStateError("view-field-invalid", field=field_path, value=repr(value))
    return value


def parse_view_document(document: dict) -> ViewSettings:
    """The settings of a parsed view.json; ViewStateError for any field or block that does not follow the contract."""
    if document.get("version") != FORMAT_VERSION:
        raise ViewStateError("view-version-unsupported", version=str(document.get("version")))
    defaults = ViewSettings()
    keyboard = _object_field(document, "keyboard", "keyboard")
    mode = keyboard.get("mode", defaults.keyboard_mode)
    if mode == LEGACY_ALIGNED_MODE:
        mode = defaults.keyboard_mode
    if mode not in KEYBOARD_MODES:
        raise ViewStateError("view-field-invalid", field="keyboard.mode", value=str(mode))
    roll = _object_field(document, "roll", "roll")
    roll_mode = roll.get("mode", defaults.roll_mode)
    is_legacy_score = roll_mode == LEGACY_SCORE_ROLL_MODE
    if is_legacy_score:
        roll_mode = defaults.roll_mode
    if roll_mode not in ROLL_MODES:
        raise ViewStateError("view-field-invalid", field="roll.mode", value=str(roll_mode))
    is_notes_visible = roll.get("notes_visible", defaults.is_notes_visible)
    if not isinstance(is_notes_visible, bool):
        raise ViewStateError("view-field-invalid", field="roll.notes_visible", value=repr(is_notes_visible))
    is_fingering_visible = roll.get("fingering_visible", defaults.is_fingering_visible)
    if not isinstance(is_fingering_visible, bool):
        raise ViewStateError("view-field-invalid", field="roll.fingering_visible", value=repr(is_fingering_visible))
    is_statistics_visible = roll.get("statistics_visible", defaults.is_statistics_visible)
    if not isinstance(is_statistics_visible, bool):
        raise ViewStateError("view-field-invalid", field="roll.statistics_visible", value=repr(is_statistics_visible))
    try:
        manual_document = keyboard.get("manual")
        manual = ManualAlignment.from_dict(manual_document) if manual_document else None
        lookahead = clamp_lookahead(roll.get("lookahead_seconds", defaults.lookahead_seconds))
        panels = {str(name): bool(is_visible)
                  for name, is_visible in _object_field(document, "panels", "panels").items()}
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
        stage_slots, split_sizes, tablature_instrument, viewer_options = _parse_stage(document)
    else:
        stage_slots, split_sizes, tablature_instrument = legacy_stage_slots(panels), DEFAULT_SPLIT_SIZES, ""
        viewer_options = {}
    chord_source, chord_style, is_chord_simplified, chord_capo = _parse_chords(document, defaults, viewer_options)
    multitrack = _object_field(_object_field(document, "stage", "stage"), "multitrack", "stage.multitrack")
    open_part_track = multitrack.get("open_part", "")
    if not isinstance(open_part_track, str):
        raise ViewStateError("view-field-invalid", field="stage.multitrack.open_part", value=repr(open_part_track))
    mixer = _object_field(multitrack, "mixer", "stage.multitrack.mixer")
    is_mixer_open = mixer.get("open", False)
    is_mixer_maximized = mixer.get("maximized", False)
    mixer_height = mixer.get("height", 0)
    for name, value in (("open", is_mixer_open), ("maximized", is_mixer_maximized)):
        if not isinstance(value, bool):
            raise ViewStateError("view-field-invalid", field=f"stage.multitrack.mixer.{name}", value=repr(value))
    if not isinstance(mixer_height, int) or isinstance(mixer_height, bool) or mixer_height < 0:
        raise ViewStateError("view-field-invalid", field="stage.multitrack.mixer.height", value=repr(mixer_height))
    return ViewSettings(keyboard_mode=mode, manual_alignment=manual, lookahead_seconds=lookahead,
                        roll_mode=roll_mode, is_notes_visible=is_notes_visible,
                        is_fingering_visible=is_fingering_visible,
                        is_statistics_visible=is_statistics_visible, panels=panels, score_layout=score_layout,
                        staff_key=staff_key, chord_source=chord_source, chord_style=chord_style,
                        is_chord_simplified=is_chord_simplified, chord_capo=chord_capo, stage_slots=stage_slots, split_sizes=split_sizes,
                        tablature_instrument=tablature_instrument, viewer_options=viewer_options,
                        open_part_track=open_part_track, is_mixer_open=is_mixer_open, mixer_height=mixer_height,
                        is_mixer_maximized=is_mixer_maximized)


def build_view_document(settings: ViewSettings) -> dict:
    keyboard: dict = {"mode": settings.keyboard_mode}
    if settings.manual_alignment is not None:
        keyboard["manual"] = settings.manual_alignment.to_dict()
    return {
        "version": FORMAT_VERSION,
        "keyboard": keyboard,
        "roll": {"mode": settings.roll_mode, "lookahead_seconds": round(clamp_lookahead(settings.lookahead_seconds), 2),
                 "notes_visible": settings.is_notes_visible,
                 "fingering_visible": settings.is_fingering_visible,
                 "statistics_visible": settings.is_statistics_visible},
        "panels": dict(settings.panels),
        "score_layout": settings.score_layout,
        "staff_key": settings.staff_key,
        "chords": {"source": settings.chord_source, "style": settings.chord_style,
                   "simplified": settings.is_chord_simplified, "capo": settings.chord_capo},
        "stage": {"slots": [{"viewer": slot.viewer, "part": slot.part} for slot in settings.stage_slots],
                  "split_sizes": list(settings.split_sizes),
                  "tablature_instrument": settings.tablature_instrument,
                  "viewer_options": {viewer: dict(values) for viewer, values in settings.viewer_options.items()
                                     if values},
                  "multitrack": {"open_part": settings.open_part_track,
                                 "mixer": {"open": settings.is_mixer_open, "height": settings.mixer_height,
                                           "maximized": settings.is_mixer_maximized}}},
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
    try:
        write_json_atomically(path, build_view_document(settings))
    except OSError as error:
        raise ViewStateError("view-unsaveable", str(error), path=str(path)) from error
