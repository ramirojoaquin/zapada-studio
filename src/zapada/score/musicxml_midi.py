"""The MIDI file of a MusicXML score: what a notation program that does not read our MusicXML (or the person who only
wants the notes in a sequencer) can open.

One type 1 file: a first track with the title, the tempo and the time signatures, then one track per `<part>` with its
name, its General MIDI sound (`<midi-program>`; the percussion on channel 10 with the key of each instrument) and its
notes, as they sound (a transposing instrument is moved by its `<transpose>`, tied notes are one note). The score is
played as written: repeats, endings (1st and 2nd time), D.C., D.S., To Coda and Fine are followed, so the bars are the
bars played, and the time signature and the tempo change where the score changes them. The pitch data of MusicXML is
already the sounding pitch (an `<octave-shift>` only says how the notes are written), so 8va and 8vb lines do not
move the notes again. A dynamics mark sets the velocity of the notes after it (80 without one).

What MIDI can say is played: a glissando is a pitch bend from its note to the one it reaches (range of 12
semitones, as in the MIDI of the transcription), over the real curve of the glide when it is given and in a straight
line otherwise; each syllable is a lyric event on its note and each chord symbol a text event at its beat;
staccato notes sound half of their length (staccatissimo a quarter), accents and marcatos are louder and the notes
under a slur last until the next one. The notation itself (slurs, articulations, chord symbols, lyrics and glissando
lines as symbols, tablature, how a note is spelled and the page) does not exist in a MIDI file: a program that opens
it plays them but does not draw them again.
"""
from __future__ import annotations

import bisect
import io
import logging
import re
import xml.etree.ElementTree as ElementTree
from collections.abc import Sequence
from dataclasses import dataclass, field
from fractions import Fraction

import mido
import numpy as np

from zapada.transcription.glides import Glide
from zapada.transcription.notes_io import (
    DEFAULT_BEATS_PER_MINUTE,
    DEFAULT_VELOCITY,
    PERCUSSION_CHANNEL,
    TICKS_PER_BEAT,
    bend_range_messages,
    bend_value,
)

logger = logging.getLogger(__name__)

NATURAL_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
MICROSECONDS_PER_MINUTE = 60_000_000
OCTAVE_SEMITONES = 12
MIDI_CHANNELS = 16
MAX_PLAYED_PASSES = 16
DYNAMICS_DEFAULT_VELOCITY = 90
DYNAMIC_VELOCITIES = {"pppp": 8, "ppp": 20, "pp": 33, "p": 49, "mp": 64, "mf": 80, "f": 96, "ff": 112, "fff": 124,
                      "ffff": 127, "sf": 112, "sfz": 112, "sffz": 120, "fz": 112, "rf": 104, "rfz": 104, "fp": 96,
                      "sfp": 96, "sfpp": 96}
# How a note is played from its articulation: the share of its length it sounds and the velocity it is multiplied by.
SHORTENED_LENGTHS = {"staccato": Fraction(1, 2), "staccatissimo": Fraction(1, 4)}
ACCENT_FACTORS = {"accent": 1.2, "strong-accent": 1.35}
# A glissando is a pitch bend with a point about every 1/16 beat.
BEND_STEP_TICKS = TICKS_PER_BEAT // 16
CHORD_KINDS = {"major": "", "minor": "m", "dominant": "7", "major-seventh": "maj7", "minor-seventh": "m7",
               "diminished": "dim", "diminished-seventh": "dim7", "augmented": "aug", "half-diminished": "m7b5",
               "major-sixth": "6", "minor-sixth": "m6", "dominant-ninth": "9", "major-minor": "m(maj7)",
               "suspended-fourth": "sus4", "suspended-second": "sus2", "power": "5"}
ACCIDENTALS = {-2: "bb", -1: "b", 0: "", 1: "#", 2: "##"}
PITCHED_CHANNELS = [channel for channel in range(MIDI_CHANNELS) if channel != PERCUSSION_CHANNEL]


@dataclass
class PartSound:
    """How a `<score-part>` sounds: its name, channel (None until assigned) and General MIDI program, and the key of
    each of its percussion instruments by instrument id."""

    name: str
    channel: int | None = None
    program: int = 0
    keys: dict[str, int] = field(default_factory=dict)


@dataclass
class ScoreTimeline:
    """What the whole score says about time, in quarter notes from the start: the tempo (quarters per minute) and the
    meter (beats, beat type) at each position."""

    tempos: dict[Fraction, float] = field(default_factory=dict)
    meters: dict[Fraction, tuple[int, int]] = field(default_factory=dict)


def musicxml_to_midi(musicxml: bytes, glides: Sequence[Sequence[Glide]] = ()) -> mido.MidiFile:
    """The MIDI of a MusicXML score. `glides` are the real curves of the glides of each part (in the order of the
    parts, each in time order); a glissando of the score takes the next one of its part with the same interval, and
    without one it is a straight line. Raises `ValueError` when it is not a partwise score or has no notes."""
    root = ElementTree.fromstring(musicxml)
    if root.tag != "score-partwise":
        raise ValueError(f"not a partwise MusicXML score: <{root.tag}>")
    sounds = _part_sounds(root)
    timeline = ScoreTimeline()
    parts = root.findall("part")
    order = _playing_order(parts)
    plays = [_read_part(part, sounds[part.get("id")], timeline, order, list(glides[number]) if number < len(glides)
                        else []) for number, part in enumerate(parts)]
    if not any(play.notes for play in plays):
        raise ValueError("the score has no notes")
    midi = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_BEAT)
    midi.tracks.append(_conductor_track(root.findtext("work/work-title") or "", timeline))
    for part, play in zip(parts, plays, strict=True):
        midi.tracks.append(_part_track(sounds[part.get("id")], play))
    return midi


def musicxml_to_midi_bytes(musicxml: bytes, glides: Sequence[Sequence[Glide]] = ()) -> bytes:
    """The MIDI file of a MusicXML score, as the bytes to write."""
    buffer = io.BytesIO()
    musicxml_to_midi(musicxml, glides).save(file=buffer)
    return buffer.getvalue()


def _part_sounds(root: ElementTree.Element) -> dict[str, PartSound]:
    sounds: dict[str, PartSound] = {}
    for entry in root.iterfind("part-list/score-part"):
        sound = PartSound(entry.findtext("part-name") or entry.get("id", ""))
        for midi in entry.iterfind("midi-instrument"):
            if midi.findtext("midi-unpitched") is not None:
                sound.keys[midi.get("id", "")] = int(midi.findtext("midi-unpitched")) - 1
                sound.channel = PERCUSSION_CHANNEL
            elif sound.channel is None:
                sound.program = int(midi.findtext("midi-program") or 1) - 1
                declared = int(midi.findtext("midi-channel") or 0) - 1
                sound.channel = declared if 0 <= declared < MIDI_CHANNELS else None
        sounds[entry.get("id", "")] = sound
    taken = {sound.channel for sound in sounds.values() if sound.channel is not None}
    free = iter([channel for channel in PITCHED_CHANNELS if channel not in taken])
    for sound in sounds.values():
        if sound.channel is None:
            sound.channel = next(free, PITCHED_CHANNELS[-1])
    return sounds


@dataclass
class PlayedNote:
    """A note as it sounds: `shortened` is the share of its length it sounds (staccato), `is_legato` that a slur holds
    it until the next note of its voice, and `glide_to` the pitch it slides to, over `curve` (semitones above its
    pitch, evenly spaced from its start to its end) or in a straight line without one."""

    pitch: int
    start: Fraction
    end: Fraction
    velocity: int = DEFAULT_VELOCITY
    voice: tuple[str, str] = ("1", "1")
    shortened: Fraction | None = None
    is_legato: bool = False
    glide_to: int | None = None
    curve: tuple[float, ...] | None = None


@dataclass
class PartPlay:
    """What a part plays: its notes and the texts at a position, as (quarters, kind of meta event, text)."""

    notes: list[PlayedNote] = field(default_factory=list)
    texts: list[tuple[Fraction, str, str]] = field(default_factory=list)


@dataclass
class MeasureState:
    """What holds at the start of a measure by the order it is written in: the divisions per quarter note, the
    transposition in semitones, the meter and the tempo."""

    divisions: int = 1
    semitones: int = 0
    meter: tuple[int, int] | None = None
    tempo: float | None = None


@dataclass
class MeasureMarks:
    """What a measure says about the order it is played in: repeat bars, the endings (voltas) it belongs to and the
    jumps and the places they go to (segno, coda, D.C., D.S., To Coda, Fine)."""

    is_repeat_start: bool = False
    repeat_times: int | None = None
    endings: frozenset[int] | None = None
    segno: str | None = None
    coda: str | None = None
    jump_to_start: bool = False
    jump_to_segno: str | None = None
    jump_to_coda: str | None = None
    is_fine: bool = False


def _tempo_of(sound_tag: ElementTree.Element | None) -> float | None:
    if sound_tag is None or not sound_tag.get("tempo"):
        return None
    try:
        tempo = float(sound_tag.get("tempo"))
    except ValueError:
        return None
    return tempo if tempo > 0 else None


def _sound_tags(measure: ElementTree.Element) -> list[ElementTree.Element]:
    return [child if child.tag == "sound" else child.find("sound") for child in measure
            if child.tag in ("direction", "sound") and (child.tag == "sound" or child.find("sound") is not None)]


def _measure_start_states(measures: list[ElementTree.Element]) -> list[MeasureState]:
    """The state at the start of each measure, reading them in the order they are written."""
    states: list[MeasureState] = []
    current = MeasureState()
    for measure in measures:
        states.append(MeasureState(current.divisions, current.semitones, current.meter, current.tempo))
        for attributes in measure.findall("attributes"):
            current.divisions = int(attributes.findtext("divisions") or current.divisions)
            if attributes.find("transpose") is not None:
                current.semitones = (int(attributes.findtext("transpose/chromatic") or 0)
                                     + OCTAVE_SEMITONES * int(attributes.findtext("transpose/octave-change") or 0))
            current.meter = _meter(attributes.find("time")) or current.meter
        for sound_tag in _sound_tags(measure):
            current.tempo = _tempo_of(sound_tag) or current.tempo
    return states


def _measure_marks(measures: list[ElementTree.Element]) -> list[MeasureMarks]:
    marks: list[MeasureMarks] = []
    open_endings: frozenset[int] | None = None
    for measure in measures:
        found = MeasureMarks()
        is_closing = False
        for barline in measure.findall("barline"):
            ending = barline.find("ending")
            if ending is not None and ending.get("type") == "start":
                open_endings = frozenset(int(number) for number in re.findall(r"\d+", ending.get("number", "")))
            elif ending is not None and ending.get("type") in ("stop", "discontinue"):
                is_closing = True
            repeat = barline.find("repeat")
            if repeat is not None and repeat.get("direction") == "forward":
                found.is_repeat_start = True
            elif repeat is not None and repeat.get("direction") == "backward":
                found.repeat_times = max(int(repeat.get("times") or 2), 1)
        found.endings = open_endings or None
        for sound_tag in _sound_tags(measure):
            found.segno = sound_tag.get("segno") or found.segno
            found.coda = sound_tag.get("coda") or found.coda
            found.jump_to_start = found.jump_to_start or sound_tag.get("dacapo") == "yes"
            found.jump_to_segno = sound_tag.get("dalsegno") or found.jump_to_segno
            found.jump_to_coda = sound_tag.get("tocoda") or found.jump_to_coda
            found.is_fine = found.is_fine or bool(sound_tag.get("fine"))
        if is_closing:
            open_endings = None
        marks.append(found)
    return marks


def play_order(measures: list[ElementTree.Element]) -> list[int]:
    """The indices of the measures in the order they are played: repeats played again, the ending of each pass, and
    D.C., D.S., To Coda and Fine followed (after a jump the repeats are not taken again and the last ending is the
    one played). Raises `ValueError` if a jump has no place to go or the repeats never end."""
    marks = _measure_marks(measures)
    count = len(measures)
    if not any(mark.is_repeat_start or mark.repeat_times or mark.endings or mark.jump_to_start or mark.jump_to_segno
               or mark.jump_to_coda for mark in marks):
        return list(range(count))
    segnos = {mark.segno: index for index, mark in reversed(list(enumerate(marks))) if mark.segno}
    codas = {mark.coda: index for index, mark in reversed(list(enumerate(marks))) if mark.coda}
    last_ending = max((number for mark in marks if mark.endings for number in mark.endings), default=1)
    order: list[int] = []
    taken: dict[int, int] = {}
    jumped: set[int] = set()
    repeat_start, pass_number, is_after_jump, index = 0, 1, False, 0
    while index < count:
        if len(order) > count * MAX_PLAYED_PASSES:
            raise ValueError("the repeats of the score never end")
        mark = marks[index]
        if mark.endings and pass_number not in mark.endings:
            index += 1
            continue
        if mark.is_repeat_start and not is_after_jump:
            repeat_start = index
        order.append(index)
        if is_after_jump and mark.is_fine:
            break
        if is_after_jump and mark.jump_to_coda is not None and index not in jumped:
            jumped.add(index)
            index = _jump_target(codas, mark.jump_to_coda, "coda")
            continue
        if mark.repeat_times and not is_after_jump:
            if taken.get(index, 0) < mark.repeat_times - 1:
                taken[index] = taken.get(index, 0) + 1
                pass_number = taken[index] + 1
                index = repeat_start
                continue
            taken[index] = 0
            pass_number, repeat_start = 1, index + 1
        if not is_after_jump and index not in jumped and (mark.jump_to_start or mark.jump_to_segno):
            jumped.add(index)
            is_after_jump, pass_number = True, last_ending
            index = 0 if mark.jump_to_start else _jump_target(segnos, mark.jump_to_segno, "segno")
            continue
        if mark.endings and (index + 1 >= count or not marks[index + 1].endings) and not mark.repeat_times:
            pass_number, repeat_start = 1, index + 1
        index += 1
    return order


def _jump_target(places: dict[str, int], name: str, kind: str) -> int:
    if name not in places:
        raise ValueError(f"the score jumps to a {kind} named {name!r} that it does not have")
    return places[name]


def _playing_order(parts: list[ElementTree.Element]) -> list[int]:
    """The order the measures of the first part are played in; the written order when the score cannot be unrolled."""
    measures = parts[0].findall("measure") if parts else []
    try:
        return play_order(measures)
    except ValueError as error:
        logger.warning("The repeats of the score were not unrolled, it is exported as written: %s", error)
        return list(range(len(measures)))


def _direction_velocity(direction: ElementTree.Element) -> int | None:
    """The velocity a dynamics mark sets for the notes after it, from its name or from `<sound dynamics>`."""
    for mark in direction.iterfind("direction-type/dynamics"):
        for child in mark:
            if child.tag in DYNAMIC_VELOCITIES:
                return DYNAMIC_VELOCITIES[child.tag]
    return _percent_velocity(direction.find("sound"))


def _percent_velocity(tag: ElementTree.Element | None) -> int | None:
    """MusicXML `dynamics` attributes are a percentage of the default (90 is 100 %)."""
    if tag is None or not tag.get("dynamics"):
        return None
    try:
        return min(max(round(float(tag.get("dynamics")) * DYNAMICS_DEFAULT_VELOCITY / 100), 1), 127)
    except ValueError:
        return None


def _read_part(part: ElementTree.Element, sound: PartSound, timeline: ScoreTimeline, order: list[int],
               curves: list[Glide]) -> PartPlay:
    """The notes of a part in quarter notes, measures in the order they are played, with the lyrics and chord symbols
    at their place; fills the tempo and the meter of the score as the part says them."""
    measures = part.findall("measure")
    states = _measure_start_states(measures)
    play = PartPlay()
    open_notes: dict[tuple[int, str, str], PlayedNote] = {}
    sliding: dict[str, PlayedNote] = {}
    slurs: dict[tuple[str, str], int] = {}
    chosen: dict[int, Glide | None] = {}
    bar_start, previous = Fraction(0), -1
    velocity, meter, tempo = DEFAULT_VELOCITY, None, None
    for index in order:
        if index >= len(measures):
            continue
        measure, state = measures[index], states[index]
        if index != previous + 1:
            open_notes.clear()
        previous = index
        divisions, semitones = state.divisions, state.semitones
        if state.meter is not None and state.meter != meter:
            timeline.meters[bar_start], meter = state.meter, state.meter
        if state.tempo is not None and state.tempo != tempo:
            timeline.tempos[bar_start], tempo = state.tempo, state.tempo
        cursor = longest = 0
        chord_start = 0
        for child in measure:
            if child.tag == "attributes":
                divisions = int(child.findtext("divisions") or divisions)
                if child.find("transpose") is not None:
                    semitones = (int(child.findtext("transpose/chromatic") or 0)
                                 + OCTAVE_SEMITONES * int(child.findtext("transpose/octave-change") or 0))
                new_meter = _meter(child.find("time"))
                if new_meter is not None and new_meter != meter:
                    timeline.meters[bar_start], meter = new_meter, new_meter
            elif child.tag in ("direction", "sound"):
                sound_tag = child if child.tag == "sound" else child.find("sound")
                new_tempo = _tempo_of(sound_tag)
                if new_tempo is not None:
                    timeline.tempos[bar_start + Fraction(cursor, divisions)], tempo = new_tempo, new_tempo
                velocity = (_direction_velocity(child) if child.tag == "direction" else
                            _percent_velocity(child)) or velocity
            elif child.tag == "harmony":
                symbol = _chord_symbol(child)
                if symbol:
                    play.texts.append((bar_start + Fraction(cursor, divisions), "text", symbol))
            elif child.tag in ("backup", "forward"):
                step = int(child.findtext("duration") or 0)
                cursor += step if child.tag == "forward" else -step
            elif child.tag == "note" and child.find("grace") is None:
                length = int(child.findtext("duration") or 0)
                is_chord = child.find("chord") is not None
                start = chord_start if is_chord else cursor
                chord_start = start
                if not is_chord:
                    cursor += length
                pitch = _sounding_pitch(child, sound, semitones)
                if pitch is not None:
                    at = bar_start + Fraction(start, divisions)
                    played = _add_note(child, pitch, at, bar_start + Fraction(start + length, divisions),
                                       _note_velocity(child, velocity), play.notes, open_notes)
                    _mark_articulation(child, played)
                    _mark_slur(child, played, slurs)
                    _mark_glissando(child, played, sliding, curves, chosen)
                    lyric = _lyric_text(child)
                    if lyric and not is_chord:
                        play.texts.append((at, "lyrics", lyric))
            longest = max(longest, cursor)
        bar_start += Fraction(longest, divisions)
    _shorten_and_hold(play.notes)
    play.notes.sort(key=lambda note: (note.start, note.pitch))
    play.texts.sort(key=lambda text: text[0])
    return play


def _note_velocity(note: ElementTree.Element, velocity: int) -> int:
    """The velocity of a note: its own `dynamics` or the last mark, louder under an accent or a marcato."""
    base = _percent_velocity(note) or velocity
    for name, factor in ACCENT_FACTORS.items():
        if note.find(f"notations/articulations/{name}") is not None:
            return min(round(base * factor), 127)
    return base


def _mark_articulation(note: ElementTree.Element, played: PlayedNote) -> None:
    for name, share in SHORTENED_LENGTHS.items():
        if note.find(f"notations/articulations/{name}") is not None:
            played.shortened = share


def _mark_slur(note: ElementTree.Element, played: PlayedNote, slurs: dict[tuple[str, str], int]) -> None:
    """A note under a slur (its first and the ones inside, not the one it ends on) is held until the next one."""
    starts = sum(1 for slur in note.iterfind("notations/slur") if slur.get("type") == "start")
    stops = sum(1 for slur in note.iterfind("notations/slur") if slur.get("type") == "stop")
    depth = slurs.get(played.voice, 0)
    played.is_legato = played.is_legato or bool(starts) or (depth > 0 and not stops)
    slurs[played.voice] = max(depth + starts - stops, 0)


def _mark_glissando(note: ElementTree.Element, played: PlayedNote, sliding: dict[str, PlayedNote],
                    curves: list[Glide], chosen: dict[int, Glide | None]) -> None:
    """A glissando (or slide) leaves the note it starts on and reaches the one it stops on."""
    for line in [*note.iterfind("notations/glissando"), *note.iterfind("notations/slide")]:
        number = line.get("number", "1")
        if line.get("type") == "start":
            sliding[number] = played
        elif line.get("type") == "stop" and number in sliding:
            origin = sliding.pop(number)
            if origin.pitch == played.pitch:
                continue
            origin.glide_to = played.pitch
            if id(origin) not in chosen:
                interval = played.pitch - origin.pitch
                found = next((glide for glide in curves if glide.target - glide.source == interval), None)
                if found is not None:
                    curves.remove(found)
                chosen[id(origin)] = found
            found = chosen[id(origin)]
            if found is not None:
                origin.curve = tuple(cents / 100.0 for cents in found.cents)


def _lyric_text(note: ElementTree.Element) -> str:
    """The syllable of the first verse of a note, with a hyphen when the word goes on."""
    lyric = note.find("lyric")
    if lyric is None:
        return ""
    text = " ".join(part.text.strip() for part in lyric.iterfind("text") if part.text and part.text.strip())
    return f"{text}-" if text and lyric.findtext("syllabic") in ("begin", "middle") else text


def _chord_symbol(harmony: ElementTree.Element) -> str:
    """The name of a chord symbol: its root, its kind as the score writes it and its bass."""
    root = harmony.findtext("root/root-step")
    if not root:
        return ""
    kind = harmony.find("kind")
    kind_text = (kind.get("text") if kind is not None and kind.get("text") is not None
                 else CHORD_KINDS.get(kind.text or "", kind.text or "") if kind is not None else "")
    bass = harmony.findtext("bass/bass-step")
    return root + _accidental(harmony, "root") + kind_text + (f"/{bass}{_accidental(harmony, 'bass')}" if bass else "")


def _accidental(harmony: ElementTree.Element, name: str) -> str:
    try:
        return ACCIDENTALS.get(round(float(harmony.findtext(f"{name}/{name}-alter") or 0)), "")
    except ValueError:
        return ""


def _shorten_and_hold(notes: list[PlayedNote]) -> None:
    """Staccato notes sound a share of their length; the others under a slur last until the next note of their voice."""
    starts: dict[tuple[str, str], list[Fraction]] = {}
    for note in notes:
        starts.setdefault(note.voice, []).append(note.start)
    for voice_starts in starts.values():
        voice_starts.sort()
    for note in notes:
        if note.shortened is not None:
            note.end = note.start + (note.end - note.start) * note.shortened
        elif note.is_legato:
            voice_starts = starts[note.voice]
            following = bisect.bisect_right(voice_starts, note.start)
            if following < len(voice_starts) and voice_starts[following] > note.end:
                note.end = voice_starts[following]


def _meter(time: ElementTree.Element | None) -> tuple[int, int] | None:
    if time is None:
        return None
    try:
        beats = sum(int(part) for part in (time.findtext("beats") or "").split("+"))
        beat_type = int(time.findtext("beat-type") or 0)
    except ValueError:
        return None
    return (beats, beat_type) if beats > 0 and beat_type > 0 and beat_type & (beat_type - 1) == 0 else None


def _sounding_pitch(note: ElementTree.Element, sound: PartSound, semitones: int) -> int | None:
    if note.find("rest") is not None:
        return None
    unpitched = note.find("unpitched")
    if unpitched is not None:
        instrument = note.find("instrument")
        return sound.keys.get(instrument.get("id", "")) if instrument is not None else None
    pitch = note.find("pitch")
    if pitch is None:
        return None
    written = ((int(pitch.findtext("octave")) + 1) * OCTAVE_SEMITONES + NATURAL_SEMITONES[pitch.findtext("step")]
               + round(float(pitch.findtext("alter") or 0)))
    return min(max(written + semitones, 0), 127)


def _add_note(note: ElementTree.Element, pitch: int, start: Fraction, end: Fraction, velocity: int,
              played: list[PlayedNote], open_notes: dict[tuple[int, str, str], PlayedNote]) -> PlayedNote:
    """A note, or the continuation of the tied one before it (same pitch, voice and staff)."""
    ties = {tie.get("type") for tie in note.findall("tie")}
    voice = (note.findtext("voice") or "1", note.findtext("staff") or "1")
    key = (pitch, *voice)
    held = open_notes.pop(key, None) if "stop" in ties else None
    if held is None:
        held = PlayedNote(pitch, start, end, velocity, voice)
        played.append(held)
    else:
        held.end = end
    if "start" in ties:
        open_notes[key] = held
    return held


def _ticks(position: Fraction) -> int:
    return round(position * TICKS_PER_BEAT)


def _conductor_track(title: str, timeline: ScoreTimeline) -> mido.MidiTrack:
    events: list[tuple[int, mido.MetaMessage]] = []
    tempos = {Fraction(0): DEFAULT_BEATS_PER_MINUTE, **timeline.tempos}
    for position, tempo in tempos.items():
        events.append((_ticks(position), mido.MetaMessage("set_tempo", tempo=round(MICROSECONDS_PER_MINUTE / tempo))))
    for position, (beats, beat_type) in timeline.meters.items():
        events.append((_ticks(position), mido.MetaMessage("time_signature", numerator=beats, denominator=beat_type)))
    events.sort(key=lambda event: event[0])
    track = mido.MidiTrack([_meta_text("track_name", title)])
    previous = 0
    for tick, message in events:
        track.append(message.copy(time=tick - previous))
        previous = tick
    track.append(mido.MetaMessage("end_of_track", time=0))
    return track


def _meta_text(kind: str, text: str) -> mido.MetaMessage:
    """A text meta event; mido writes text as Latin-1, so the UTF-8 bytes go through it unchanged."""
    field_name = "name" if kind == "track_name" else "text"
    return mido.MetaMessage(kind, time=0, **{field_name: text.encode("utf-8").decode("latin-1")})


def _bend_events(note: PlayedNote, channel: int) -> list[tuple[int, float, mido.Message]]:
    """The pitch bend of a glissando: from 0 to the pitch it reaches over the length of the note (along its curve, or
    straight), and back to 0 as the note ends so the next one sounds at its pitch."""
    start, end = _ticks(note.start), max(_ticks(note.end), _ticks(note.start) + 1)
    total = note.glide_to - note.pitch
    steps = max((end - start) // BEND_STEP_TICKS, 1)
    events = []
    for step in range(steps):
        share = step / steps
        semitones = (float(np.interp(share * (len(note.curve) - 1), range(len(note.curve)), note.curve))
                     if note.curve else total * share)
        events.append((start + round((end - start) * share), 0.5,
                       mido.Message("pitchwheel", channel=channel, pitch=bend_value(semitones))))
    events.append((end, 0.5, mido.Message("pitchwheel", channel=channel, pitch=0)))
    return events


def _part_track(sound: PartSound, play: PartPlay) -> mido.MidiTrack:
    channel = sound.channel if sound.channel is not None else 0
    events: list[tuple[int, float, mido.Message | mido.MetaMessage]] = []
    for note in play.notes:
        start = _ticks(note.start)
        end = max(_ticks(note.end), start + 1)
        events.append((start, 1, mido.Message("note_on", channel=channel, note=note.pitch, velocity=note.velocity)))
        events.append((end, 0, mido.Message("note_off", channel=channel, note=note.pitch, velocity=0)))
        if note.glide_to is not None and channel != PERCUSSION_CHANNEL:
            events.extend(_bend_events(note, channel))
    for position, kind, text in play.texts:
        events.append((_ticks(position), 0.75, _meta_text(kind, text)))
    events.sort(key=lambda event: (event[0], event[1]))
    track = mido.MidiTrack([_meta_text("track_name", sound.name)])
    if channel != PERCUSSION_CHANNEL:
        track.append(mido.Message("program_change", channel=channel, program=sound.program, time=0))
    if any(note.glide_to is not None for note in play.notes) and channel != PERCUSSION_CHANNEL:
        track.extend(bend_range_messages(channel))
    previous = 0
    for tick, _, message in events:
        track.append(message.copy(time=tick - previous))
        previous = tick
    track.append(mido.MetaMessage("end_of_track", time=0))
    return track
