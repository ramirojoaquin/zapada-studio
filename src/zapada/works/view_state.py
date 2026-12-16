"""Per-work view settings (Transcription/view.json): keyboard alignment, waterfall and panels (docs/formats.md)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from zapada.audio.click import MAX_BPM, MAX_COUNT_IN_BARS, MIN_BPM, ClickSettings
from zapada.errors import CodedError
from zapada.files import write_json_atomically
from zapada.instruments.keyboard_geometry import KEYBOARD_MODES, GeometryError, ManualAlignment
from zapada.score.harmony import CHORD_STYLES, find_key

FORMAT_VERSION = 1
VIEW_FILE_NAME = "view.json"
ROLL_MODES = ("scroll", "falling")
DEFAULT_ROLL_MODE = "scroll"
# Stage panels that are shown or hidden; the score starts hidden.
CHORD_SOURCES = ("audio", "notes")
DEFAULT_CHORD_SOURCE = "audio"
DEFAULT_CHORD_STYLE = "names"
# Views of the score viewer: the fixed staff (default) and the two full-score ones.
SCORE_LAYOUTS = ("notes", "pages", "strip")
DEFAULT_SCORE_LAYOUT = "notes"
DEFAULT_PARTS_VISIBLE = {"video": False, "keyboard": True, "roll": True, "score": False}
DEFAULT_SPECTROGRAM_OPACITY_PERCENT = 75
DEFAULT_NOTES_VISIBLE = True
DEFAULT_FINGERING_VISIBLE = False
DEFAULT_STATISTICS_VISIBLE = True
MIN_LOOKAHEAD_SECONDS = 1.0
MAX_LOOKAHEAD_SECONDS = 12.0
DEFAULT_LOOKAHEAD_SECONDS = 4.0
# Stage viewers: "piano" is the keyboard with the roll or the waterfall; "staff", "roll" and
# "tablature" are the generic viewers (their sheets in the catalog). The string ones (string_viewer) have their
# sheet's id: guitar, bass, ukulele (and small plucked strings) and bowed strings. The fingering ones
# (fingering_lines) read the part in a sheet of their family: "woodwind" (keys), "valves" (pistons), "slide" (slide),
# "harmonica", "bandoneon", "button-accordion" and "piano-accordion". "drum-kit" is the drums, "percussion" the
# percussion with one lane per instrument, "voice" the voice and "karaoke" the work's lyrics.
STRING_VIEWERS = ("guitar", "bass-4-string", "ukulele", "violin")
VIEWERS = ("piano", "staff", "roll", "tablature", *STRING_VIEWERS, "woodwind", "valves", "slide", "harmonica",
           "bandoneon", "button-accordion", "piano-accordion", "drum-kit", "percussion", "voice", "karaoke")
MAX_STAGE_SLOTS = 2
# Ratio between the top and the bottom viewer when the stage is split.
DEFAULT_SPLIT_SIZES = (1, 1)
# Heights remembered in the app settings per roll mode: video, viewers and, within the piano viewer, the two parts in
# the mode's order (scroll: keyboard and notes; falling: notes and keyboard).
STAGE_SIZE_COUNT = 4
# Resizable boundaries remembered per work (`stage.part_shares`): the top row (multitrack and video) against the
# viewers, the video in the top row and, inside a viewer, the boundary between its parts, each one as the share the part
# named below takes of the length it divides. Absent means the default proportion. `top-row`: the row of the height of
# row and viewers; `video-width`: the video of the width of the row; `piano`: the keyboard of the
# height of the piano viewer; `voice`: the roll of the width of the roll and the karaoke; `<viewer>`: in the string and
# fingering viewers the lane of the viewer's height in Scroll; `<viewer>:falling`: the roll on top of the string and
# fingering viewers, or the kit of the drums, of the height in Falling; `drum-kit:kit-width`: the kit drawing of the
# width in the lanes.
PART_SHARE_TOP_ROW = "top-row"
PART_SHARE_VIDEO_WIDTH = "video-width"
# The boundary of the video above the work area (before the video went beside the multitrack): read and dropped.
LEGACY_PART_SHARE_VIDEO = "video"
FALLING_PART_SUFFIX = ":falling"
DRUM_KIT_WIDTH_SHARE = "drum-kit:kit-width"
MIN_PART_SHARE, MAX_PART_SHARE = 0.05, 0.95


STRING_LABEL_MODES = ("fingers", "notes", "intervals")
STRUM_LANE, TABLATURE_LANE = "strum", "tablature"
STRING_LANES = (STRUM_LANE, TABLATURE_LANE)
STRUM_PATTERNS = ("suggested", "down", "alternate")
MAX_CAPO_FRET = 12
CAPO_VIEWERS = ("guitar", "ukulele")  # the viewers that use the work's capo
MAX_POSITION = 12


PART_SHARE_KEYS = (PART_SHARE_TOP_ROW, PART_SHARE_VIDEO_WIDTH, *VIEWERS,
                   *(viewer + FALLING_PART_SUFFIX for viewer in VIEWERS), DRUM_KIT_WIDTH_SHARE)


class ViewStateError(CodedError):
    """view.json could not be read, is not valid or could not be saved."""


def clamp_lookahead(seconds: float) -> float:
    return max(MIN_LOOKAHEAD_SECONDS, min(MAX_LOOKAHEAD_SECONDS, float(seconds)))


@dataclass(frozen=True)
class StageSlot:
    """A stage place: which viewer it shows and of which part (the `parts.Part.track` track; empty is the user's part,
    that of Play along or, without it, the piano one)."""

    viewer: str
    part: str = ""


DEFAULT_STAGE_SLOTS = (StageSlot("piano"),)


# Options per viewer (`stage.viewer_options` of view.json): an object per viewer with only the options that differ from
# their default. Those of the fingering viewers are texts (`fingering_lines.OPTION_*`); those of the string ones, those
# of `StringViewerSettings` with the type of each; those of the drums, voice and staff, those of `SONG_VIEWER_OPTIONS`.
ViewerOptions = dict[str, dict[str, str | int | bool | list[str]]]
# "notes" option of the viewers with a timeline (R12): how the notes passing the playhead are drawn. Empty is the
# viewer's own representation (chips, buttons, tablature, bars); "scroll" and "falling" are the piano viewer's
# horizontal roll and waterfall, with their own pitch axis, instead of the time lane. The viewers with a lane
# (`LANE_ROLL_VIEWERS`) draw it as the Scroll roll by default, with the fingering on each note; the others draw their
# own representation by default. Only a choice that differs from the default is saved. The drums have no pitches:
# their "scroll" is the usual one and "falling" drops their pieces as columns toward the kit.
NOTES_OPTION = "notes"
NOTES_OWN = ""
NOTES_MODES = ROLL_MODES
NOTES_VIEWERS = ("roll", "tablature", *STRING_VIEWERS, "woodwind", "valves", "slide", "harmonica", "bandoneon",
                 "button-accordion", "piano-accordion", "drum-kit", "voice")
LANE_ROLL_VIEWERS = ("tablature", *STRING_VIEWERS, "woodwind", "valves", "slide", "harmonica", "bandoneon",
                     "button-accordion", "piano-accordion")
# Options of the drums, percussion, voice and staff viewers, with their default value: drums in lanes (`lanes`), on
# a staff (`staff`) or as the notation of the work's score (`score`), the lanes that are not shown, whether the kit
# drawing is seen (`kit`) and the order the person gave the rows (`row_order`, empty: the usual one); the percussion
# in lanes or as notation and its row order; the lyrics and the original voice curve in the voice viewer; the staff
# in written (`written`) or real (`concert`) pitch.
DRUM_LAYOUTS = ("lanes", "staff", "score")
PERCUSSION_LAYOUTS = ("lanes", "score")
STAFF_PITCHES = ("written", "concert")
# What the voice viewer shows: the roll, the karaoke or both together. Empty is the default, which depends on the work:
# both if it has lyrics and the roll if not (`resolve_voice_mode`).
VOICE_MODES = ("roll", "karaoke", "both")
VOICE_MODE_AUTOMATIC = ""
SONG_VIEWER_OPTIONS: dict[str, dict[str, str | bool | tuple[str, ...]]] = {
    "drum-kit": {"layout": DRUM_LAYOUTS[0], "hidden_lanes": (), "kit": True, "row_order": ()},
    "percussion": {"layout": PERCUSSION_LAYOUTS[0], "row_order": ()},
    "voice": {"lyrics": True, "original_curve": True, "mode": VOICE_MODE_AUTOMATIC},
    "staff": {"pitch": STAFF_PITCHES[0]},
}
SONG_OPTION_CHOICES = {("drum-kit", "layout"): DRUM_LAYOUTS, ("percussion", "layout"): PERCUSSION_LAYOUTS,
                       ("staff", "pitch"): STAFF_PITCHES,
                       ("voice", "mode"): (VOICE_MODE_AUTOMATIC, *VOICE_MODES)}


def resolve_voice_mode(mode: str, has_lyrics: bool) -> str:
    """The voice viewer mode that is seen: the chosen one or, if not chosen, both with lyrics and the roll without
    them."""
    if mode != VOICE_MODE_AUTOMATIC:
        return mode
    return "both" if has_lyrics else "roll"


@dataclass(frozen=True)
class StringViewerSettings:
    """Options of a string viewer (docs/formats.md, `stage.viewer_options`). Empty `instrument` and `tuning` are the
    part's sheet and its first tuning; `position` 0 is automatic; empty `lane` is the viewer's default (strum on the
    ukulele, tablature on the others). `is_chord_shown` and `is_lane_shown` are the chord (or note) panel beside the
    neck and the lane under it: both off leaves only the neck (what the old `compact` option did)."""

    instrument: str = ""
    tuning: str = ""
    capo: int = 0
    position: int = 0
    labels: str = "fingers"
    lane: str = ""
    pattern: str = "suggested"
    is_chord_shown: bool = True
    is_lane_shown: bool = True


# Name of each string option in view.json and its field in `StringViewerSettings`.
STRING_OPTION_FIELDS = {"instrument": "instrument", "tuning": "tuning", "capo": "capo", "position": "position",
                        "labels": "labels", "lane": "lane", "pattern": "pattern", "chord_panel": "is_chord_shown",
                        "lane_shown": "is_lane_shown"}
# The option of the works saved before 0.3.7: `"compact": true` hid the panel and the lane together.
LEGACY_COMPACT_OPTION = "compact"


def string_viewer_settings(viewer: str, options: dict, field_path: str = "stage.viewer_options"
                           ) -> StringViewerSettings:
    """The options of a string viewer read from its view.json object (missing ones, by default)."""
    defaults = StringViewerSettings()
    values = {}
    legacy_compact = options.get(LEGACY_COMPACT_OPTION, False)
    if not isinstance(legacy_compact, bool):
        raise ViewStateError("view-field-invalid", field=f"{field_path}.{viewer}.{LEGACY_COMPACT_OPTION}",
                             value=repr(legacy_compact))
    if legacy_compact:
        options = {"chord_panel": False, "lane_shown": False, **options}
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
    """The view.json object of a string viewer's options: only those that are not the default."""
    defaults = StringViewerSettings()
    return {name: getattr(settings, field_name) for name, field_name in STRING_OPTION_FIELDS.items()
            if getattr(settings, field_name) != getattr(defaults, field_name)}


def song_viewer_option(options: ViewerOptions, viewer: str, name: str) -> str | bool | tuple[str, ...]:
    """An option of the drums, voice or staff: the saved one or, if there is none, the default."""
    value = options.get(viewer, {}).get(name, SONG_VIEWER_OPTIONS[viewer][name])
    return tuple(value) if isinstance(value, list) else value


def song_viewer_options(viewer: str, options: dict, field_path: str = "stage.viewer_options"
                        ) -> dict[str, str | bool | list[str]]:
    """Validates the drums, voice or staff options and keeps only those that differ from the default. An unknown name is
    ignored, as in the string ones."""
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
    """Gathers the options of the viewer families: each viewer with the options of all."""
    merged: ViewerOptions = {}
    for group in groups:
        for viewer, values in group.items():
            merged.setdefault(viewer, {}).update(values)
    return merged


def default_notes_mode(viewer: str) -> str:
    """How a viewer draws the notes when nothing was chosen: the Scroll roll in the viewers with a lane, its own
    representation in the rest."""
    return NOTES_MODES[0] if viewer in LANE_ROLL_VIEWERS else NOTES_OWN


def viewer_notes_mode(options: ViewerOptions, viewer: str) -> str:
    """How the viewer draws the notes: `NOTES_OWN` (its representation) or one of `NOTES_MODES`."""
    return str(options.get(viewer, {}).get(NOTES_OPTION, default_notes_mode(viewer)))


def is_score_notation(options: ViewerOptions, viewer: str) -> bool:
    """The drums or the percussion draw the work's score (layout `score`), unless Roll or Falling draw the notes."""
    return (viewer in SONG_VIEWER_OPTIONS and song_viewer_option(options, viewer, "layout") == "score"
            and viewer_notes_mode(options, viewer) == NOTES_OWN)


def _parse_viewer_options(raw: object, field_path: str, viewers: tuple[str, ...]) -> ViewerOptions:
    """Validates the per-viewer options of `field_path` and leaves them without the defaults."""
    if not isinstance(raw, dict):
        raise ViewStateError("view-field-invalid", field=field_path, value=repr(raw))
    parsed: ViewerOptions = {}
    for viewer, options in raw.items():
        if viewer not in viewers or not isinstance(options, dict) or not all(isinstance(name, str)
                                                                            for name in options):
            raise ViewStateError("view-field-invalid", field=field_path, value=repr({viewer: options}))
        notes_mode = default_notes_mode(viewer)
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
            # In the fingering ones, an empty text is the default value.
            options = {name: value for name, value in options.items() if value}
        if notes_mode != default_notes_mode(viewer):
            options = {**options, NOTES_OPTION: notes_mode}
        if options:
            parsed[viewer] = dict(options)
    return parsed


def _parse_part_shares(raw: object) -> dict[str, float]:
    """`stage.part_shares`: boundary -> share, a number from 0.05 to 0.95 of a known boundary."""
    if isinstance(raw, dict):
        raw = {key: share for key, share in raw.items() if key != LEGACY_PART_SHARE_VIDEO}
    if not isinstance(raw, dict) or not all(
            key in PART_SHARE_KEYS and isinstance(share, (int, float)) and not isinstance(share, bool)
            and MIN_PART_SHARE <= share <= MAX_PART_SHARE for key, share in raw.items()):
        raise ViewStateError("view-field-invalid", field="stage.part_shares", value=repr(raw))
    return {key: float(share) for key, share in raw.items()}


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
    viewer_options = _parse_viewer_options(stage.get("viewer_options", {}), "stage.viewer_options", VIEWERS)
    return tuple(slots), (split_sizes[0], split_sizes[1]), tablature_instrument, viewer_options


def _parse_read_as(raw: object) -> dict[str, str]:
    """`stage.read_as`: track -> instrument id; both must be non-empty texts."""
    if not isinstance(raw, dict) or not all(
            isinstance(track, str) and track and isinstance(instrument, str) and instrument
            for track, instrument in raw.items()):
        raise ViewStateError("view-field-invalid", field="stage.read_as", value=repr(raw))
    return dict(raw)


def _parse_chords(document: dict, defaults: ViewSettings) -> tuple[str, str, bool, int, bool]:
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
    capo = chords.get("capo", 0)
    if not isinstance(capo, int) or isinstance(capo, bool) or not 0 <= capo <= MAX_CAPO_FRET:
        raise ViewStateError("view-field-invalid", field="chords.capo", value=repr(capo))
    is_expanded = chords.get("expanded", defaults.is_chord_expanded)
    if not isinstance(is_expanded, bool):
        raise ViewStateError("view-field-invalid", field="chords.expanded", value=repr(is_expanded))
    return source, style, is_simplified, capo, is_expanded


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
    staff_key: str = ""  # Key.label() of the fixed staff's key; empty is no key
    chord_source: str = DEFAULT_CHORD_SOURCE  # where the Notes view's chords come from: "audio" or "notes"
    chord_style: str = DEFAULT_CHORD_STYLE  # how they are written: "names", "degrees" or "both"
    is_chord_simplified: bool = False  # only the triad of each chord
    is_chord_expanded: bool = False  # the expanded level of the audio chords instead of the general one
    chord_capo: int = 0  # one capo per work: the chord sheet's, the guitar's and the ukulele's; 0, no capo
    stage_slots: tuple[StageSlot, ...] = DEFAULT_STAGE_SLOTS
    split_sizes: tuple[int, int] = DEFAULT_SPLIT_SIZES
    # The boundaries the person moved (`PART_SHARE_KEYS`), each one as a share; without an entry, the default.
    part_shares: dict[str, float] = field(default_factory=dict)
    tablature_instrument: str = ""  # sheet the tablature reads with; empty, the part's (or the guitar's)
    # Options of each viewer (the string, fingering, drums, voice and staff ones); without an entry, the defaults.
    viewer_options: ViewerOptions = field(default_factory=dict)
    # "View as": the instrument each track is read as (track -> instrument id), set from the View as picker.
    read_as: dict[str, str] = field(default_factory=dict)
    # The mixer docked under the multitrack: open, its height in pixels (0, the default) and whether it takes
    # the whole work area.
    is_mixer_open: bool = False
    mixer_height: int = 0
    is_mixer_maximized: bool = False
    # The click (metronome) and the count-in of the work.
    click: ClickSettings = field(default_factory=ClickSettings)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _parse_click(document: dict) -> ClickSettings:
    """`click` of view.json: what is missing takes the default; a value of another type is `view-field-invalid`."""
    defaults = ClickSettings()
    raw = _object_field(document, "click", "click")
    for name in ("enabled", "muted"):
        if not isinstance(raw.get(name, False), bool):
            raise ViewStateError("view-field-invalid", field=f"click.{name}", value=repr(raw[name]))
    volume = raw.get("volume", defaults.volume_percent)
    count_in = raw.get("count_in", defaults.count_in_bars)
    bpm = raw.get("bpm")
    if not _is_number(volume):
        raise ViewStateError("view-field-invalid", field="click.volume", value=repr(volume))
    if not _is_number(count_in):
        raise ViewStateError("view-field-invalid", field="click.count_in", value=repr(count_in))
    if bpm is not None and not _is_number(bpm):
        raise ViewStateError("view-field-invalid", field="click.bpm", value=repr(bpm))
    return ClickSettings(
        is_enabled=raw.get("enabled", defaults.is_enabled), volume_percent=min(100, max(0, int(volume))),
        is_muted=raw.get("muted", defaults.is_muted), count_in_bars=min(MAX_COUNT_IN_BARS, max(0, int(count_in))),
        bpm=min(MAX_BPM, max(MIN_BPM, float(bpm))) if bpm else None)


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
    if mode not in KEYBOARD_MODES:
        raise ViewStateError("view-field-invalid", field="keyboard.mode", value=str(mode))
    roll = _object_field(document, "roll", "roll")
    roll_mode = roll.get("mode", defaults.roll_mode)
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
    score_layout = document.get("score_layout", defaults.score_layout)
    if score_layout not in SCORE_LAYOUTS:
        raise ViewStateError("view-field-invalid", field="score_layout", value=repr(score_layout))
    staff_key = document.get("staff_key", defaults.staff_key)
    if not isinstance(staff_key, str) or (staff_key and find_key(staff_key) is None):
        raise ViewStateError("view-field-invalid", field="staff_key", value=repr(staff_key))
    if "stage" in document:
        stage_slots, split_sizes, tablature_instrument, viewer_options = _parse_stage(document)
    else:
        stage_slots, split_sizes, tablature_instrument = defaults.stage_slots, defaults.split_sizes, ""
        viewer_options = {}
    chord_source, chord_style, is_chord_simplified, chord_capo, is_chord_expanded = _parse_chords(document, defaults)
    multitrack = _object_field(_object_field(document, "stage", "stage"), "multitrack", "stage.multitrack")
    read_as = _parse_read_as(_object_field(document, "stage", "stage").get("read_as", {}))
    part_shares = _parse_part_shares(_object_field(document, "stage", "stage").get("part_shares", {}))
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
                        is_chord_simplified=is_chord_simplified, chord_capo=chord_capo,
                        is_chord_expanded=is_chord_expanded, stage_slots=stage_slots,
                        split_sizes=split_sizes, part_shares=part_shares,
                        tablature_instrument=tablature_instrument, viewer_options=viewer_options,
                        read_as=read_as, is_mixer_open=is_mixer_open,
                        mixer_height=mixer_height,
                        is_mixer_maximized=is_mixer_maximized, click=_parse_click(document))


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
                   "simplified": settings.is_chord_simplified, "capo": settings.chord_capo,
                   "expanded": settings.is_chord_expanded},
        "stage": {"slots": [{"viewer": slot.viewer, "part": slot.part} for slot in settings.stage_slots],
                  "split_sizes": list(settings.split_sizes),
                  "part_shares": {key: round(share, 4) for key, share in settings.part_shares.items()},
                  "tablature_instrument": settings.tablature_instrument,
                  "viewer_options": {viewer: dict(values) for viewer, values in settings.viewer_options.items()
                                     if values},
                  "read_as": dict(settings.read_as),
                  "multitrack": {"mixer": {"open": settings.is_mixer_open, "height": settings.mixer_height,
                                           "maximized": settings.is_mixer_maximized}}},
        "click": {"enabled": settings.click.is_enabled, "volume": settings.click.volume_percent,
                  "muted": settings.click.is_muted, "count_in": settings.click.count_in_bars,
                  "bpm": settings.click.bpm},
    }


def read_view_file(path: Path) -> ViewSettings:
    """Reads view.json; a file that does not exist is the default settings."""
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
    """Atomic write: temporary file in the same folder and rename (like markers.json)."""
    try:
        write_json_atomically(path, build_view_document(settings))
    except OSError as error:
        raise ViewStateError("view-unsaveable", str(error), path=str(path)) from error
