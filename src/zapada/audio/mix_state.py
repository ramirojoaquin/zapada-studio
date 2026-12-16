"""Mixer state of a work (the `mix` key of work.json): volumes, M, S, expanded families, Play along with its mode and
guide level. Contract in docs/formats.md. The rule of what sounds lives here too: the gain of each track file (the
separated tracks and the curated units found in "other", which play by difference with its residue), the presets and
when the original audio is valid. No Qt.

A value out of range, an unknown mode or a block of the wrong shape is an explicit error: it is never silently fixed
(the app reports it and starts from the default mix)."""
from __future__ import annotations

import copy
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from functools import cached_property

from zapada.audio.equalizer import FLAT_EQ, EqChain, EqSettings, eq_payload, non_flat, read_eq_payload
from zapada.errors import CodedError
from zapada.separation.stems import OTHERS_STEM, present_children
from zapada.transcription.track_notes import is_derived_track
from zapada.works.work import WorkPaths, read_work_document, update_work_document

MIX_VERSION = 1
DEFAULT_GUIDE_PERCENT = 20
MIN_GUIDE_PERCENT = 5
MAX_GUIDE_PERCENT = 50
FULL_VOLUME_PERCENT = 100
# Decimals of a track volume: the mixer fader goes down to -60 dB without jumps between 0 and 1 %.
VOLUME_DECIMALS = 4
# Pan of a track: from -100 (all left) to 100 (all right); 0 is the center.
MAX_PAN_PERCENT = 100
# Gain difference below which a curated source adds nothing.
GAIN_EPSILON = 1e-9
# A curated source panned differently from its base sounds as two terms over the same file: its own and its base
# subtracted, keyed by the source's key plus this suffix (`base_term`).
BASE_TERM_SUFFIX = "#base"
# The MIDI audio of a part (zapada.audio.part_audio) is another mixer source: its track's key plus this suffix
# (`part_term`).
PART_TERM_SUFFIX = "#midi"
# The lyrics sung by the synthetic voice (zapada.singing, the lead vocals) are one more mixer source: its track's key
# plus this suffix (`sung_term`).
SUNG_TERM_SUFFIX = "#sung"
# Mixer sources besides the tracks: the work's original audio (it sounds while the mixer state leaves everything as
# recorded) and the MIDI rendered with FluidSynth (MIDI and Both without the live piano).
ORIGINAL_SOURCE = "original"
TRANSCRIPTION_SOURCE = "transcription"
# Mixer undo: how many changes the session keeps, and within how long the consecutive steps of one slider
# (a track's volume, the guide level) count as a single change.
MIX_HISTORY_LIMIT = 100
MIX_HISTORY_MERGE_SECONDS = 1.0


class PartMode(StrEnum):
    """How the musician's part sounds with Play along on: Muted, or Guide at `guide_percent` (the value is what
    work.json stores)."""

    MUTED = "silenced"
    GUIDE = "guide"


class TrackSource(StrEnum):
    """What a track plays: its own recording (the separated track), its MIDI audio (the notes with the sound of its
    instrument) or, for the lead vocals, its lyrics sung by the synthetic voice (the value is what work.json
    stores)."""

    ORIGINAL = "original"
    MIDI = "midi"
    SUNG = "sung"


class MixPreset(StrEnum):
    """The 3 mixer shortcuts: All returns to the original and turns Play along off, Without my part turns Play along
    on with its stored mode, Only my part lets only the part sound without turning the switch on. Not stored."""

    ALL = "all"
    WITHOUT_MY_PART = "without_my_part"
    ONLY_MY_PART = "only_my_part"


@dataclass
class TrackSettings:
    volume_percent: int | float = FULL_VOLUME_PERCENT
    is_muted: bool = False
    is_soloed: bool = False
    pan_percent: int = 0
    eq: EqSettings = FLAT_EQ
    source: TrackSource = TrackSource.ORIGINAL
    sound: str = ""  # the catalog instrument whose MIDI sound the track uses; "" = the sound of its own instrument
    # Its S switched it to MIDI (a percussion instrument inside its group's recording): taking the S off gives it its
    # recording back.
    is_solo_midi: bool = False

    def is_default(self) -> bool:
        return self == TrackSettings()

    def is_sound_default(self) -> bool:
        """M, S, volume, pan and equalizer are the default; the source and the MIDI sound do not change how a recording
        sounds."""
        return replace(self, source=TrackSource.ORIGINAL, sound="", is_solo_midi=False).is_default()


@dataclass
class YourPart:
    """Play along: the musician's track, how it sounds (Muted or Guide) and the guide level. `instrument` is the
    catalog instrument chosen when it has no track of its own (a saxophone sounds inside `other`); None if the track
    itself was chosen."""

    track: str | None = None
    mode: PartMode = PartMode.MUTED
    guide_percent: int = DEFAULT_GUIDE_PERCENT
    instrument: str | None = None


@dataclass
class MixState:
    tracks: dict[str, TrackSettings] = field(default_factory=dict)
    expanded: list[str] = field(default_factory=list)
    your_part: YourPart = field(default_factory=YourPart)
    is_your_part_enabled: bool = False

    def settings(self, name: str) -> TrackSettings:
        return self.tracks.get(name, TrackSettings())

    def copy(self) -> MixState:
        return copy.deepcopy(self)

    @staticmethod
    def _optional_payload(settings: TrackSettings) -> dict:
        """The equalizer, the source and the MIDI sound of a track are only stored when they are not the default; an
        absent one means flat, original and the sound of its own instrument."""
        payload = {} if settings.eq == FLAT_EQ else {"eq": eq_payload(settings.eq)}
        if settings.source != TrackSource.ORIGINAL:
            payload["source"] = settings.source.value
        if settings.sound:
            payload["sound"] = settings.sound
        if settings.is_solo_midi:
            payload["solo_midi"] = True
        return payload

    def to_payload(self) -> dict:
        return {
            "version": MIX_VERSION,
            "tracks": {name: {"volume": settings.volume_percent, "muted": settings.is_muted,
                              "soloed": settings.is_soloed,
                                     "pan": settings.pan_percent, **self._optional_payload(settings)}
                       for name, settings in self.tracks.items()},
            "expanded": list(self.expanded),
            "your_part": {"enabled": self.is_your_part_enabled, "track": self.your_part.track,
                          "mode": self.your_part.mode.value, "guide_percent": self.your_part.guide_percent,
                          "instrument": self.your_part.instrument},
        }


def _checked_percent(value: object, low: int, high: int, field_name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise CodedError("mix-state-invalid", f"{field_name}={value!r} outside {low} to {high}")
    return value


def _checked_volume(value: object, field_name: str) -> int | float:
    """A track volume: an integer or a decimal, from 0 to 100."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= FULL_VOLUME_PERCENT:
        raise CodedError("mix-state-invalid", f"{field_name}={value!r} outside 0 to {FULL_VOLUME_PERCENT}")
    return value


def _checked_type(value: object, expected: type | tuple[type, ...], field_name: str) -> object:
    """`value` if it has the JSON type the contract gives `field_name`; mix-state-invalid otherwise."""
    if not isinstance(value, expected):
        raise CodedError("mix-state-invalid", f"{field_name}={value!r} has the wrong type")
    return value


def _read_track_source(name: str, value: dict) -> TrackSource:
    try:
        return TrackSource(value.get("source", TrackSource.ORIGINAL.value))
    except ValueError as error:
        raise CodedError("mix-state-invalid", f"tracks.{name}.source={value.get('source')!r} is unknown") from error


def _read_track_settings(name: str, value: object) -> TrackSettings:
    value = _checked_type(value, dict, f"tracks.{name}")
    return TrackSettings(
        volume_percent=_checked_volume(value.get("volume", FULL_VOLUME_PERCENT), f"tracks.{name}.volume"),
        is_muted=bool(value.get("muted", False)), is_soloed=bool(value.get("soloed", False)),
        pan_percent=_checked_percent(value.get("pan", 0), -MAX_PAN_PERCENT, MAX_PAN_PERCENT, f"tracks.{name}.pan"),
        eq=read_eq_payload(value["eq"], f"tracks.{name}.eq") if "eq" in value else FLAT_EQ,
        source=_read_track_source(name, value),
        sound=_checked_type(value.get("sound", ""), str, f"tracks.{name}.sound"),
        is_solo_midi=_checked_type(value.get("solo_midi", False), bool, f"tracks.{name}.solo_midi"))


def _read_your_part(part: dict) -> YourPart:
    try:
        mode = PartMode(part.get("mode", PartMode.MUTED.value))
    except ValueError as error:
        raise CodedError("mix-state-invalid", f"unknown Play along mode: {part.get('mode')!r}") from error
    return YourPart(track=_checked_type(part.get("track"), (str, type(None)), "your_part.track"), mode=mode,
                    guide_percent=_checked_percent(part.get("guide_percent", DEFAULT_GUIDE_PERCENT),
                                                   MIN_GUIDE_PERCENT, MAX_GUIDE_PERCENT, "your_part.guide_percent"),
                    instrument=_checked_type(part.get("instrument"), (str, type(None)), "your_part.instrument"))


def read_mix_state(document: dict) -> MixState:
    """The state stored in work.json; without the `mix` key (works saved before the mixer) it is the default state.
    Raises CodedError ("mix-state-invalid") for any value or block that does not follow the contract."""
    raw = document.get("mix")
    if raw is None:
        return MixState()
    if not isinstance(raw, dict) or raw.get("version") != MIX_VERSION:
        raise CodedError("mix-state-invalid", "version or shape of the mix block")
    raw_tracks = _checked_type(raw.get("tracks", {}), dict, "tracks")
    part = _checked_type(raw.get("your_part", {}), dict, "your_part")
    expanded = _checked_type(raw.get("expanded", []), list, "expanded")
    return MixState(tracks={str(name): _read_track_settings(str(name), value) for name, value in raw_tracks.items()},
                    expanded=[str(name) for name in expanded], your_part=_read_your_part(part),
                    is_your_part_enabled=bool(part.get("enabled", False)))


def sound_of(state: MixState) -> tuple:
    """What undo restores: M, S, volume, pan, equalizer and source of each track and Play along (switch, part, mode
    and guide level). The open families belong to the view and do not count."""
    tracks = {name: (settings.volume_percent, settings.is_muted, settings.is_soloed, settings.pan_percent, settings.eq,
              settings.source, settings.sound, settings.is_solo_midi)
              for name, settings in state.tracks.items() if not settings.is_default()}
    part = state.your_part
    return (tracks, state.is_your_part_enabled, part.track, part.mode, part.guide_percent, part.instrument)


def with_sound_of(state: MixState, source: MixState) -> MixState:
    """`state` with the M, S, volumes and Play along of `source`."""
    result = state.copy()
    result.tracks = copy.deepcopy(source.tracks)
    result.your_part = copy.deepcopy(source.your_part)
    result.is_your_part_enabled = source.is_your_part_enabled
    return result


# The sliders whose consecutive steps merge into one history step: each track's volume and the guide level.
GUIDE_SLIDER = "guide"


def pan_slider(track_id: str) -> str:
    """The pan slider of a track, to merge its consecutive steps into a single history change."""
    return f"pan:{track_id}"


def eq_slider(track_id: str, band: str) -> str:
    """The knob of one equalizer band of a track, to merge its consecutive steps into a single change."""
    return f"eq:{track_id}:{band}"


def volume_slider(track_id: str) -> str:
    return f"volume:{track_id}"


class MixHistory:
    """Mixer undo and redo for the session (not stored in work.json). Each change that moves M, S, a volume or Play
    along is a step; consecutive steps of the same slider within MIX_HISTORY_MERGE_SECONDS merge into one (dragging a
    volume undoes at once). Keeps the last MIX_HISTORY_LIMIT."""

    def __init__(self, limit: int = MIX_HISTORY_LIMIT, merge_seconds: float = MIX_HISTORY_MERGE_SECONDS,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self.merge_seconds = merge_seconds
        self.clock = clock
        self._undo: list[MixState] = []
        self._redo: list[MixState] = []
        self._last_key = ""
        self._last_at = 0.0

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()
        self._last_key = ""

    def record(self, before: MixState, after: MixState, slider: str = "") -> bool:
        """Records a user change. `slider` names the slider that made it (volume_slider, GUIDE_SLIDER); empty for an
        M, an S, a shortcut or the part, which always open a step. Returns True if it opened a new step (False if the
        sound did not change or it merged with the previous step of the same slider)."""
        if sound_of(before) == sound_of(after):
            return False
        now = self.clock()
        self._redo.clear()
        is_merged = (bool(slider) and slider == self._last_key and now - self._last_at < self.merge_seconds
                     and bool(self._undo))
        self._last_key, self._last_at = slider, now
        if is_merged:
            return False
        self._undo.append(before.copy())
        del self._undo[:-self.limit]
        return True

    def undo(self, current: MixState) -> MixState | None:
        """The state before the last step (with the open families of `current`), or None if there are no steps."""
        if not self._undo:
            return None
        step = self._undo.pop()
        self._redo.append(current.copy())
        self._last_key = ""
        return with_sound_of(current, step)

    def redo(self, current: MixState) -> MixState | None:
        """The state the last undo undid, or None if there is nothing to redo."""
        if not self._redo:
            return None
        step = self._redo.pop()
        self._undo.append(current.copy())
        self._last_key = ""
        return with_sound_of(current, step)


def save_mix_state(paths: WorkPaths, state: MixState) -> None:
    """Writes the `mix` key of work.json and keeps the rest of the document (zapada.works.work owns the file)."""
    update_work_document(paths, lambda document: document.update(mix=state.to_payload()))


def load_mix_state(paths: WorkPaths) -> MixState:
    return read_mix_state(read_work_document(paths))


def apply_preset(state: MixState, preset: MixPreset) -> MixState:
    """The state each preset leaves: all 3 return M, S and volumes to their default. "All" turns Play along off (the
    original sounds), "Without my part" turns it on with its stored mode and "Only my part" lets only the part sound
    (a single S) without turning Play along on. Without a chosen part, "Without my part" and "Only my part" leave
    everything sounding. The source of each track (Original or MIDI) is not a level: it stays."""
    result = state.copy()
    result.tracks = {name: TrackSettings(source=settings.source, sound=settings.sound)
                     for name, settings in state.tracks.items()
                     if settings.source != TrackSource.ORIGINAL or settings.sound}
    result.is_your_part_enabled = preset == MixPreset.WITHOUT_MY_PART
    if preset == MixPreset.ONLY_MY_PART and state.your_part.track is not None:
        result.tracks[state.your_part.track] = replace(result.settings(state.your_part.track), is_soloed=True)
    return result


@dataclass(frozen=True)
class CuratedMix:
    """What the mixer needs from the track tree (zapada.audio.track_tree): the parent of each curated unit (the residue
    `other` for a top-level unit, or the family that contains it) and the SW track of each folded head. Units sound by
    difference with their parent (docs/formats.md). `residue` is the stem whose remainder plays with no strip (the
    `other` stem once it holds units): its settings in work.json are ignored, it sounds at the master gain and is
    silent while any track is on S. `shared` maps each node whose sound is inside its parent's file (a percussion
    instrument) to that parent: it has no file of its own and only its MIDI render follows its settings."""

    parents: dict[str, str] = field(default_factory=dict)
    folds: dict[str, str] = field(default_factory=dict)
    # The lines of a section (Choir 1, Trumpet 2) with their section, and those that are not clean (docs/formats.md).
    lines: dict[str, str] = field(default_factory=dict)
    dirty_lines: frozenset[str] = frozenset()
    residue: str | None = None
    shared: dict[str, str] = field(default_factory=dict)

    def chain(self, unit: str) -> list[str]:
        """The unit and its parents up to the residue included."""
        chain = [unit]
        while chain[-1] in self.parents:
            chain.append(self.parents[chain[-1]])
        return chain

    def owner(self, node: str) -> str:
        """The track whose file holds a shared node's sound (the drums for a percussion instrument); the node itself
        when it is not shared."""
        while node in self.shared:
            node = self.shared[node]
        return node


NO_CURATION = CuratedMix()


def _part_factor(state: MixState, name: str, curated: CuratedMix = NO_CURATION) -> float:
    """What Play along does to the chosen track: mute it or keep it as a guide at its level. A line that is not clean
    cannot be taken out alone: Play along applies to its whole section (and the line adds nothing of its own)."""
    if not state.is_your_part_enabled or state.your_part.track is None:
        return 1.0
    track = curated.owner(state.your_part.track)
    if track in curated.dirty_lines:
        track = curated.lines.get(track, track)
    if track != name:
        return 1.0
    return 0.0 if state.your_part.mode == PartMode.MUTED else state.your_part.guide_percent / 100.0


def _clamped_pan(percent: int) -> float:
    return max(-MAX_PAN_PERCENT, min(MAX_PAN_PERCENT, percent)) / MAX_PAN_PERCENT


@dataclass(frozen=True)
class _CuratedTerm:
    """What a curated source adds over its base: its gain and pan minus those of the base."""

    gain: float
    base_gain: float
    pan: float
    base_pan: float
    eq: EqChain = ()
    base_eq: EqChain = ()

    def is_split(self) -> bool:
        """Its pan or equalizer differs from its base's: the difference of gains is not enough."""
        return self.pan != self.base_pan or self.eq != self.base_eq


def _difference(gain: float, base: float) -> float:
    """What a curated source adds over its base; a rounding residue counts as 0 (the source is not read)."""
    difference = gain - base
    return 0.0 if abs(difference) < GAIN_EPSILON else difference


class _MixRules:
    """M, S, volume and Play along of each track under the parent and child rules: a single rule for every parent,
    the curated families (Winds) too, whose children always keep their own values. The only place that turns a state
    into gains, pans and equalizers: each is computed once per state and shared by every public function."""

    def __init__(self, state: MixState, stem_names, curated: CuratedMix) -> None:
        self.state = state
        self.curated = curated
        self.stem_names = tuple(stem_names)
        self.children_of = present_children(self.stem_names)
        self.parent_of = {child: parent for parent, children in self.children_of.items() for child in children}
        self.units = tuple(unit for unit in curated.parents if OTHERS_STEM in self.stem_names)
        self.lines = tuple(line for line, section in curated.lines.items()
                           if section in self.stem_names or section in self.units)
        self.shared = tuple(node for node in curated.shared if curated.owner(node) in self.stem_names)
        self.any_solo = any(self.settings(name).is_soloed
                            for name in (*self.stem_names, *self.units, *self.lines, *self.shared))

    def settings(self, name: str) -> TrackSettings:
        """The settings of a track; the residue has none of its own (an old entry for it is ignored)."""
        if name == self.curated.residue:
            return TrackSettings()
        return self.state.settings(name)

    def is_part_inside(self, name: str) -> bool:
        """The Play along part is a shared node whose sound is inside `name`, a parent with children of its own (a
        percussion instrument beside a drum kit): its file is silent and its children sound in its place."""
        part = self.state.your_part.track
        return (self.state.is_your_part_enabled and part is not None and part != name
                and bool(self.children_of.get(name)) and self.curated.owner(part) == name)

    def level(self, name: str) -> float:
        return self.settings(name).volume_percent / 100.0 * _part_factor(self.state, name, self.curated)

    def chain(self, name: str) -> list[str]:
        """The track and those that contain it: a line, its section and the section's parents."""
        if name in self.curated.lines:
            return [name, *self.chain(self.curated.lines[name])]
        if name in self.curated.shared:
            return [name, *self.chain(self.curated.shared[name])]
        if name in self.curated.parents:
            return self.curated.chain(name)
        if name in self.parent_of:
            return [name, self.parent_of[name]]
        return [name]

    def heard_gain(self, name: str) -> float:
        """The gain a track is heard with: its volume times that of each track containing it, if all of them sound."""
        chain = self.chain(name)
        if not self.is_audible(*chain):
            return 0.0
        gain = 1.0
        for member in chain:
            gain *= self.level(member)
        return gain

    def is_audible(self, name: str, *related: str) -> bool:
        if any(self.settings(other).is_muted for other in (name, *related)):
            return False
        return not self.any_solo or any(self.settings(other).is_soloed for other in (name, *related))

    def own_gain(self, name: str) -> float:
        """Gain of a separated track by itself (without looking at whether it sounds through its children)."""
        return self.level(name) if self.is_audible(name) else 0.0

    def is_heard_through_children(self, name: str) -> bool:
        """A parent whose recording sounds through its children's files (its own is silent): a child changed, or the
        Play along part is inside it."""
        return self.is_part_inside(name) or any(not self.settings(child).is_sound_default()
                                                or _part_factor(self.state, child, self.curated) != 1.0
                                                for child in self.children_of.get(name, ()))

    @cached_property
    def track_gains(self) -> dict[str, float]:
        """Gain of each separated track file. A parent (vocals, drums) sounds with its own file while all its children
        keep their default; once a child changes (or is the Play along part), the children sound with the parent's
        volume multiplied in and the parent is silent."""
        gains: dict[str, float] = {}
        for name in self.stem_names:
            if name in self.parent_of:
                continue
            children = self.children_of.get(name, [])
            is_part_inside = self.is_part_inside(name)
            uses_children = self.is_heard_through_children(name)
            parent_level = self.settings(name).volume_percent / 100.0 if is_part_inside else self.level(name)
            gains[name] = 0.0 if uses_children or not self.is_audible(name) else self.level(name)
            for child in children:
                gains[child] = (parent_level * self.level(child)
                                if uses_children and self.is_audible(child, name) else 0.0)
        return gains

    @cached_property
    def pans(self) -> dict[str, float]:
        """The pan each track and each curated source sounds with: a child or a unit adds its own to its parent's."""
        pans: dict[str, float] = {}
        for name in self.stem_names:
            parent = self.parent_of.get(name)
            pans[name] = _clamped_pan(self.settings(name).pan_percent
                                      + (self.settings(parent).pan_percent if parent else 0))
        if OTHERS_STEM in self.stem_names:
            for unit in self.units:
                self._unit_pan(pans, unit)
            for head, target in self.curated.folds.items():
                if target in self.stem_names:
                    pans[head] = pans[target]
        for line in self.lines:
            section = self.curated.lines[line]
            pans[line] = max(-1.0, min(1.0, pans[section] + _clamped_pan(self.settings(line).pan_percent)))
        return pans

    def _unit_pan(self, pans: dict[str, float], unit: str) -> float:
        if unit not in pans:
            base = self.curated.parents[unit]
            base_pan = self._unit_pan(pans, base) if base in self.curated.parents else pans[base]
            pans[unit] = max(-1.0, min(1.0, base_pan + _clamped_pan(self.settings(unit).pan_percent)))
        return pans[unit]

    @cached_property
    def eqs(self) -> dict[str, EqChain]:
        """The equalizer each track and each curated source sounds with: its parent's chain and then its own."""
        eqs: dict[str, EqChain] = {}
        for name in self.stem_names:
            parent = self.parent_of.get(name)
            eqs[name] = non_flat(*((self.settings(parent).eq,) if parent else ()), self.settings(name).eq)
        if OTHERS_STEM in self.stem_names:
            for unit in self.units:
                self._unit_eq(eqs, unit)
            for head, target in self.curated.folds.items():
                if target in self.stem_names:
                    eqs[head] = eqs[target]
        for line in self.lines:
            eqs[line] = (*eqs[self.curated.lines[line]], *non_flat(self.settings(line).eq))
        return eqs

    def _unit_eq(self, eqs: dict[str, EqChain], unit: str) -> EqChain:
        if unit not in eqs:
            base = self.curated.parents[unit]
            base_eq = self._unit_eq(eqs, base) if base in self.curated.parents else eqs[base]
            eqs[unit] = (*base_eq, *non_flat(self.settings(unit).eq))
        return eqs[unit]

    @cached_property
    def terms(self) -> dict[str, _CuratedTerm]:
        """Each curated unit of Other, each folded head and each line of a section, with its gain, pan and equalizer
        and those of its base."""
        pans, eqs, gains = self.pans, self.eqs, self.track_gains
        terms: dict[str, _CuratedTerm] = {}
        for unit in self.units:
            base = self.curated.parents[unit]
            base_gain = gains[OTHERS_STEM] if base == OTHERS_STEM else self.heard_gain(base)
            terms[unit] = _CuratedTerm(self.heard_gain(unit), base_gain, pans[unit], pans[base], eqs[unit], eqs[base])
        for head, target in self.curated.folds.items():
            if target in self.stem_names and OTHERS_STEM in self.stem_names:
                terms[head] = _CuratedTerm(self.own_gain(target), gains[OTHERS_STEM], pans[head], pans[OTHERS_STEM],
                                           eqs[head], eqs[OTHERS_STEM])
        for line in self.lines:
            section = self.curated.lines[line]
            terms[line] = _CuratedTerm(self.heard_gain(line), self.heard_gain(section), pans[line], pans[section],
                                       eqs[line], eqs[section])
        return terms

    @cached_property
    def source_gains(self) -> dict[str, float]:
        gains = dict(self.track_gains)
        for name, term in self.terms.items():
            if not term.is_split():
                gains[name] = _difference(term.gain, term.base_gain)
            else:
                gains[name] = term.gain
                gains[base_term(name)] = -term.base_gain
        return gains

    @cached_property
    def source_pans(self) -> dict[str, float]:
        pans = dict(self.pans)
        for name, term in self.terms.items():
            if term.is_split():
                pans[base_term(name)] = term.base_pan
        return pans

    @cached_property
    def source_eqs(self) -> dict[str, EqChain]:
        eqs = dict(self.eqs)
        for name, term in self.terms.items():
            if term.is_split():
                eqs[base_term(name)] = term.base_eq
        return {name: chain for name, chain in eqs.items() if chain}

    def derived_parent(self, name: str) -> str | None:
        """The track whose notes hold this one's (the drums for a drum piece, a DrumSep track of percussion or a
        percussion instrument; the percussion beside a kit for its instruments), or None."""
        if name in self.shared:
            return self.curated.shared[name]
        if is_derived_track(name) and name in self.parent_of:
            return self.parent_of[name]
        return None

    @cached_property
    def derived_children(self) -> dict[str, tuple[str, ...]]:
        children: dict[str, list[str]] = {}
        for name in (*self.stem_names, *self.shared):
            parent = self.derived_parent(name)
            if parent is not None:
                children.setdefault(parent, []).append(name)
        return {parent: tuple(names) for parent, names in children.items()}

    def is_midi(self, name: str) -> bool:
        """It or a track containing it plays its MIDI."""
        return any(self.settings(member).source == TrackSource.MIDI for member in self.chain(name))

    def is_split_midi(self, name: str) -> bool:
        """Its MIDI plays track by track, like its recording does once a child changes: a track derived from it has
        its own M, S, volume, pan or equalizer, or is the Play along part."""
        return any(not self.settings(child).is_sound_default() or _part_factor(self.state, child, self.curated) != 1.0
                   or self.is_split_midi(child) for child in self.derived_children.get(name, ()))

    def is_inside_whole_midi(self, name: str) -> bool:
        """A track that holds this one's notes plays its MIDI whole, these notes included."""
        parent = self.derived_parent(name)
        while parent is not None:
            if self.is_midi(parent) and not self.is_split_midi(parent):
                return True
            parent = self.derived_parent(parent)
        return False

    def is_replaced_by_own_midi(self, name: str) -> bool:
        """Its recording is silent because its own MIDI audio plays in its place. Not a track whose notes sound inside
        the whole MIDI of a track containing it (that one replaces both recordings), nor a parent whose MIDI plays track
        by track while its recording sounds through its children's files: each child decides by its own MIDI, and one
        whose MIDI is not ready yet keeps its recording."""
        if not self.is_midi(name) or self.is_inside_whole_midi(name):
            return False
        return not (self.is_split_midi(name) and self.is_heard_through_children(name))

    def part_gain(self, track: str, split_sections: set[str]) -> float:
        """Gain of the MIDI audio of one part (see `part_gains`)."""
        if track in split_sections or self.is_split_midi(track) or self.is_inside_whole_midi(track):
            return 0.0
        if track in self.curated.lines:
            return self.heard_gain(track) if track in self.lines else 0.0
        if track in self.curated.shared:
            return self.heard_gain(track) if track in self.shared else 0.0
        if track in self.curated.parents:
            return self.heard_gain(track) if OTHERS_STEM in self.stem_names else 0.0
        if track in self.parent_of:
            parent = self.parent_of[track]
            return self.level(parent) * self.level(track) if self.is_audible(track, parent) else 0.0
        if track not in self.stem_names:
            return 0.0
        family = (track, *self.children_of.get(track, ()))
        is_soloed = any(self.settings(name).is_soloed for name in family)
        is_audible = not self.settings(track).is_muted and (not self.any_solo or is_soloed)
        return self.level(track) if is_audible else 0.0


def base_term(source: str) -> str:
    """Key of the term that subtracts the base of a curated source (negative gain and the base's pan)."""
    return source + BASE_TERM_SUFFIX


def source_gains(state: MixState, stem_names: list[str] | tuple[str, ...],
                 curated: CuratedMix = NO_CURATION) -> dict[str, float]:
    """Gain of each track file in the mix.

    M mutes the track; if there is any S, only the tracks with S sound (a child sounds if it or its parent has it). A
    parent (vocals, drums) sounds with its own file while all its children keep their default value; if any child
    changes (or is the Play along part), the children sound with the parent's volume multiplied in and the parent is
    silent. Muting the parent mutes the children.

    The curated units of Other add their file with the difference between their gain and their parent's (it can be
    negative: muting the saxophone subtracts it from Other); a folded head adds the difference between the SW track it
    folds into and Other. With everything at its default those differences are 0. If the source is panned differently
    from its base the difference is not enough (the unit's pan must sound even when its gain goes down): it adds its
    own gain and its base is subtracted apart, in `base_term`."""
    return _MixRules(state, stem_names, curated).source_gains


def source_pans(state: MixState, stem_names: list[str] | tuple[str, ...],
                curated: CuratedMix = NO_CURATION) -> dict[str, float]:
    """Pan of each track file, from -1 (left) to 1 (right). A child adds its pan to its parent's and a curated unit to
    its base's. A curated source panned differently from its base also adds the term that subtracts the base
    (`base_term`) with the base's pan."""
    return _MixRules(state, stem_names, curated).source_pans


def source_eqs(state: MixState, stem_names: list[str] | tuple[str, ...],
               curated: CuratedMix = NO_CURATION) -> dict[str, EqChain]:
    """Equalizer of each track file, only for those that are not flat: a child sounds with its parent's and then its
    own, a curated unit with its base's. A curated source whose pan or equalizer differs from its base's also adds the
    term that subtracts the base (`base_term`) with the base's."""
    return _MixRules(state, stem_names, curated).source_eqs


def meter_gains(state: MixState, stem_names: list[str] | tuple[str, ...],
                curated: CuratedMix = NO_CURATION) -> dict[str, float]:
    """The gain each curated unit is heard with (its volume times its parents'), for its meter: its file sounds with
    the difference to its parent (`source_gains`), which does not say how much is heard."""
    rules = _MixRules(state, stem_names, curated)
    return {name: rules.heard_gain(name) for name in (*rules.units, *rules.lines, *rules.shared)}


def is_inside_recording(state: MixState, track: str, curated: CuratedMix = NO_CURATION) -> bool:
    """A shared track (a percussion instrument) whose sound is still inside its group's recording: neither it nor a
    group above it plays as MIDI, so it cannot sound apart from the group."""
    node = track
    while node in curated.shared:
        if state.settings(node).source == TrackSource.MIDI:
            return False
        node = curated.shared[node]
    return track in curated.shared and state.settings(node).source != TrackSource.MIDI


def _with_settings(state: MixState, track: str, settings: TrackSettings) -> None:
    """Stores `settings` for `track` in `state`, dropping the entry when it is the default."""
    if settings.is_default():
        state.tracks.pop(track, None)
    else:
        state.tracks[track] = settings


def with_track_solo(state: MixState, track: str, is_solo: bool, curated: CuratedMix = NO_CURATION) -> MixState:
    """`state` with the S of a track changed. A shared track (a percussion instrument) cannot sound alone while its
    sound is inside its group's recording, so soloing it makes it play as MIDI, where it does (`is_solo_midi`); taking
    its S off gives it its recording back, as it was before the solo."""
    result = state.copy()
    settings = replace(result.settings(track), is_soloed=is_solo)
    if is_solo and is_inside_recording(state, track, curated):
        settings = replace(settings, source=TrackSource.MIDI, is_solo_midi=True)
    elif not is_solo and settings.is_solo_midi:
        settings = replace(settings, source=TrackSource.ORIGINAL, is_solo_midi=False)
    _with_settings(result, track, settings)
    return result


def with_track_source(state: MixState, track: str, source: TrackSource) -> MixState:
    """`state` with what a track plays chosen by the person: the source is theirs now, not the solo's."""
    result = state.copy()
    _with_settings(result, track, replace(result.settings(track), source=source, is_solo_midi=False))
    return result


def with_all_sources(state: MixState, tracks, source: TrackSource, curated: CuratedMix = NO_CURATION) -> MixState:
    """`state` with every track of `tracks` playing its recording or its MIDI (the listening mode). A soloed shared
    track whose sound would go back inside its group's recording keeps playing as MIDI, so its solo is not silent."""
    result = state.copy()
    for track in tracks:
        _with_settings(result, track, replace(result.settings(track), source=source, is_solo_midi=False))
    for track in tracks:
        if result.settings(track).is_soloed and is_inside_recording(result, track, curated):
            result = with_track_solo(result, track, True, curated)
    return result


def is_original_mix(state: MixState, stem_names: list[str] | tuple[str, ...],
                    curated: CuratedMix = NO_CURATION) -> bool:
    """Everything sounds as in the recording: then the original audio plays, not the sum of tracks."""
    if not stem_names:
        return True
    rules = _MixRules(state, stem_names, curated)
    return (not any(rules.source_pans.values()) and not rules.source_eqs
            and rules.source_gains == _MixRules(MixState(), stem_names, curated).source_gains)


def midi_tracks(state: MixState, stem_names: list[str] | tuple[str, ...], tracks,
                curated: CuratedMix = NO_CURATION) -> frozenset[str]:
    """The tracks among `tracks` (the ones with a MIDI render or a ready live voice) whose recording their own MIDI
    audio replaces: their source is MIDI or they sit inside a track (its parent, its section, Other) whose source is
    MIDI (`_MixRules.is_replaced_by_own_midi`). A drum piece inside the whole MIDI of the drums is not one of them, nor
    are the drums while their MIDI plays piece by piece: until the MIDI that replaces a recording is ready, that
    recording keeps sounding."""
    rules = _MixRules(state, stem_names, curated)
    return frozenset(track for track in tracks if rules.is_replaced_by_own_midi(track))


def recorded_state(state: MixState, midi: frozenset[str]) -> MixState:
    """`state` as the recorded tracks must sound: the tracks in `midi` are silent there, because their MIDI audio plays
    in their place (`part_gains`)."""
    result = state.copy()
    for track in midi:
        result.tracks[track] = replace(result.settings(track), is_muted=True)
    return result


def part_term(track: str) -> str:
    """Key of the mixer source with the MIDI audio of the track."""
    return track + PART_TERM_SUFFIX


def sung_term(track: str) -> str:
    """Key of the mixer source with the lyrics of the track sung by the synthetic voice."""
    return track + SUNG_TERM_SUFFIX


def sung_tracks(state: MixState, tracks) -> frozenset[str]:
    """The tracks among `tracks` (the ones with a sung track) whose source is the synthetic voice."""
    return frozenset(track for track in tracks if state.settings(track).source == TrackSource.SUNG)


def part_gains(state: MixState, stem_names: list[str] | tuple[str, ...], tracks,
               curated: CuratedMix = NO_CURATION) -> dict[str, float]:
    """Gain of the MIDI audio of each part (`tracks`, mixer track names) with the M, S, volume and Play along of its
    lane. A render sounds alone, not by difference with its parent: a curated unit takes the gain it is heard with; a
    child (lead vocals, backing vocals), its volume times its parent's; a parent whose children have no notes of their
    own (the whole drum kit), its volume, and it sounds if it or any of its pieces has S. A section with the MIDI of its
    lines mutes its own: the same notes sound line by line, each with its M, S and volume. The drums do the same with
    the tracks whose notes are theirs (drum pieces, DrumSep tracks of percussion, percussion instruments): their whole
    MIDI plays while those keep their default, and once one changes each plays its own and the whole one is silent."""
    rules = _MixRules(state, stem_names, curated)
    split_sections = {curated.lines[track] for track in tracks if track in rules.lines}
    return {track: rules.part_gain(track, split_sections) for track in tracks}


def part_pans(state: MixState, stem_names: list[str] | tuple[str, ...], tracks,
              curated: CuratedMix = NO_CURATION) -> dict[str, float]:
    """Pan of the MIDI audio of each part: the same its separated track sounds with."""
    pans = _MixRules(state, stem_names, curated).pans
    return {track: pans.get(track, 0.0) for track in tracks}


def part_eqs(state: MixState, stem_names: list[str] | tuple[str, ...], tracks,
             curated: CuratedMix = NO_CURATION) -> dict[str, EqChain]:
    """Equalizer of the MIDI audio of each part: the same its separated track sounds with (only non-flat ones)."""
    eqs = _MixRules(state, stem_names, curated).eqs
    return {track: eqs[track] for track in tracks if eqs.get(track)}


def playback_mix(state: MixState, stem_names: list[str] | tuple[str, ...], renders,
                 curated: CuratedMix = NO_CURATION,
                 sung=()) -> tuple[dict[str, float], dict[str, float], dict[str, EqChain]]:
    """Gains, pans and equalizers of what the mix plays, for Optimize and the exports: each file of the recorded tracks
    and, for each track with the MIDI source and a render in `renders`, the MIDI audio (`part_term`) with the M, S and
    volume of its lane in place of its silenced recording; likewise the sung track (`sung_term`) of each track with the
    synthetic voice as its source and a sung track in `sung`. Without either it is the plain source mix."""
    midi = midi_tracks(state, stem_names, renders, curated)
    voiced = sung_tracks(state, sung) - midi
    gains = source_gains(recorded_state(state, midi | voiced), stem_names, curated)
    pans = source_pans(state, stem_names, curated)
    eqs = source_eqs(state, stem_names, curated)
    for term, tracks in ((part_term, midi), (sung_term, voiced)):
        if not tracks:
            continue
        ordered = sorted(tracks)
        gains.update({term(track): gain for track, gain in part_gains(state, stem_names, ordered, curated).items()})
        pans.update({term(track): pan for track, pan in part_pans(state, stem_names, ordered, curated).items()})
        eqs.update({term(track): chain for track, chain in part_eqs(state, stem_names, ordered, curated).items()})
    return gains, pans, eqs


def line_fallback_gains(state: MixState, stem_names: list[str] | tuple[str, ...],
                        curated: CuratedMix = NO_CURATION) -> dict[str, float]:
    """Gain of the MIDI audio (`part_term`) of the siblings when Play along picks a track that cannot be taken out
    alone: a line that is not clean (the whole section is muted, or kept as a guide) or a shared node such as a
    percussion instrument (the file that holds it is muted). The siblings (the other lines of the section, the other
    shared leaves of the same file) sound with their MIDI, with what the guide lacks to reach its level; beside a drum
    kit its pieces keep sounding from their own files, so the siblings get their whole level. Empty in any other
    case."""
    track = state.your_part.track
    if not state.is_your_part_enabled or track is None:
        return {}
    plain = state.copy()
    plain.is_your_part_enabled = False
    rules = _MixRules(plain, stem_names, curated)
    if track in curated.dirty_lines:
        section = curated.lines[track]
        factor = _part_factor(state, section, curated)
        return {line: rules.heard_gain(line) * (1.0 - factor)
                for line in rules.lines if curated.lines[line] == section and line != track}
    if track not in curated.shared:
        return {}
    owner = curated.owner(track)
    groups = set(curated.shared.values())
    factor = 0.0 if rules.children_of.get(owner) else _part_factor(state, owner, curated)
    return {node: rules.heard_gain(node) * (1.0 - factor) for node in rules.shared
            if node != track and node not in groups and curated.owner(node) == owner}
