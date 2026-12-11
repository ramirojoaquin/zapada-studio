"""Repair of the Audiveris MusicXML so MuseScore opens it and the measures have their real time signature.

Audiveris only reads the time signature in the header of each system: a change in the middle of a system (such as 4/4 to
6/4) is lost, the rhythm of those measures fails and the voices end up longer than the measure. MuseScore
rejects the whole score with "Incomplete measure". Here the meter is inferred from the content and the voices are
trimmed.

It also normalizes what the MuseScore importer carries from one measure to the next or computes differently from the
MusicXML: fixed voices per staff (Audiveris numbers up to 12 voices per system and mixes them between staves),
incomplete tuplets (MuseScore adds what they lack and shifts the voice), measures that do not fill the meter
(MuseScore gives them a length rounded to 1/128 that the content exceeds) and breath marks at the end of a tuplet.
"""
from __future__ import annotations

import copy
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction
from math import gcd
from pathlib import Path

# Measure lengths (in whole notes) considered when inferring: 2/4, 3/4 (or 6/8), 4/4, 6/4 (or 12/8), 2/2, 3/8, 9/8 and
# the odd 5/8 and 7/8. Without an odd length, a piece in 7/8 was forced to 3/4 and what was left over got cut. 5/4 and
# 7/4 are not included: they would absorb, as a longer measure, the rhythm errors of a 4/4 or a 6/4.
CANDIDATE_LENGTHS = [Fraction(n, d)
                     for n, d in ((3, 8), (1, 2), (5, 8), (3, 4), (7, 8), (1, 1), (9, 8), (3, 2), (2, 1))]
# Costs of the fit (Viterbi) between measure lengths. A voice longer than the candidate costs a lot (notes would be
# lost); a shorter one almost nothing, because Audiveris omits symbols and leaves short measures inside a long meter, so
# a short measure does not prove a shorter meter. Changing meter costs more than several short voices: a longer meter is
# adopted only when several voices exceed it in consecutive measures, and a shorter one only if Audiveris read the
# symbol. A measure where all the voices overrun, even within EXCESS_TOLERANCE, adds COST_EXCESS: a piece in 7/8 read as
# 3/4 overruns by exactly an eighth note in every measure. (Dropping to a shorter meter after a run of unfilled measures
# was tried and not adopted: in real scores it cut notes that are kept today.)
COST_SHORT_PER_QUARTER = Fraction(1, 50)
COST_EXCESS = Fraction(1)
EXCESS_TOLERANCE = Fraction(1, 8)  # Audiveris rhythm errors usually overrun by an eighth note
COST_METER_CHANGE = Fraction(10)
BONUS_EXPLICIT_METER = Fraction(20)
NOTE_STRUCTURE_TAGS = {"note", "backup", "forward"}
# Voices per staff that MuseScore supports
MAX_VOICES_PER_STAFF = 4
# Duration of each figure in whole notes
NOTE_TYPE_WHOLES = {
    "breve": Fraction(2), "whole": Fraction(1), "half": Fraction(1, 2), "quarter": Fraction(1, 4),
    "eighth": Fraction(1, 8),
    "16th": Fraction(1, 16), "32nd": Fraction(1, 32), "64th": Fraction(1, 64), "128th": Fraction(1, 128),
}
# A group of n equal notes taking the time of m of the same value: 3:2 (triplet) and 6:4 (sextuplet of sixteenths or
# shorter)
IMPLICIT_TUPLETS = ((6, 4), (3, 2))
SEXTUPLET_MAX_TYPES = ("16th", "32nd", "64th", "128th")
# Measure elements that go last, after the voices
TRAILING_TAGS = {"barline"}
# Order of the children of <attributes> per the schema, to insert <time> where it belongs
ATTRIBUTES_BEFORE_TIME = ("footnote", "level", "divisions", "key")


@dataclass
class VoiceEvent:
    """A note or chord (the note and its `<chord/>`) of a voice."""
    elements: list[ET.Element]
    start: int
    duration: int
    voice: str
    staff: str


@dataclass
class Marker:
    """Element without duration (direction, attributes change) and the position where it was."""
    element: ET.Element
    position: int


@dataclass
class MeasureContent:
    divisions: int
    events: list[VoiceEvent] = field(default_factory=list)
    markers: list[Marker] = field(default_factory=list)
    trailing: list[ET.Element] = field(default_factory=list)

    def voice_ends(self) -> dict[tuple[str, str], int]:
        """End of each voice (per staff and voice number) in divisions."""
        ends: dict[tuple[str, str], int] = {}
        for event in self.events:
            key = (event.staff, event.voice)
            ends[key] = max(ends.get(key, 0), event.start + event.duration)
        return ends


@dataclass
class RepairReport:
    measures: int = 0
    time_signatures_set: int = 0
    measures_rebuilt: int = 0
    events_dropped: int = 0
    events_merged: int = 0
    tuplets_completed: int = 0
    tuplets_inferred: int = 0
    measures_repaired: int = 0
    meters: list[tuple[int, str]] = field(default_factory=list)


def read_measure(measure: ET.Element, divisions: int) -> MeasureContent:
    """Places each note at its real position following backup and forward."""
    content = MeasureContent(divisions=divisions)
    cursor = 0
    last_event: VoiceEvent | None = None
    for element in measure:
        if element.tag == "note":
            if element.find("chord") is not None and last_event is not None:
                last_event.elements.append(element)
                continue
            is_grace = element.find("grace") is not None
            duration = 0 if is_grace else int(element.findtext("duration", "0"))
            last_event = VoiceEvent(
                [element], cursor, duration, element.findtext("voice", "1"), element.findtext("staff", "1"),
            )
            content.events.append(last_event)
            cursor += duration
        elif element.tag == "backup":
            cursor -= int(element.findtext("duration", "0"))
        elif element.tag == "forward":
            cursor += int(element.findtext("duration", "0"))
        elif element.tag in TRAILING_TAGS:
            content.trailing.append(element)
        else:
            content.markers.append(Marker(element, max(cursor, 0)))
    return content


def declared_length(measure: ET.Element) -> Fraction | None:
    time_element = measure.find("attributes/time")
    if time_element is None:
        return None
    return Fraction(int(time_element.findtext("beats")), int(time_element.findtext("beat-type")))


def meter_for_length(length: Fraction, preferred: tuple[int, int] | None) -> tuple[int, int]:
    """Meter for a length: the preferred one if it fits, otherwise n/4 (or n/8 when the length is not a multiple of a
    quarter)."""
    if preferred is not None and Fraction(preferred[0], preferred[1]) == length:
        return preferred
    if (length * 4).denominator == 1:
        return int(length * 4), 4
    return int(length * 8), 8


def length_cost(voice_ends: list[Fraction], length: Fraction) -> Fraction:
    cost = Fraction(0)
    if voice_ends and min(voice_ends) > length:
        # all the voices overrun, even within the tolerance (a 7/8 read as 3/4 overruns by exactly an eighth note):
        # notes would be lost in every voice, so it costs as an excess
        cost += COST_EXCESS
    for end in voice_ends:
        if end > length + EXCESS_TOLERANCE:
            cost += COST_EXCESS
        elif end < length:
            cost += COST_SHORT_PER_QUARTER * (length - end) * 4
    return cost


def infer_measure_lengths(voice_ends_per_measure: list[list[Fraction]],
                          explicit: list[Fraction | None]) -> list[Fraction]:
    """Length of each measure in whole notes: the lowest-cost path among CANDIDATE_LENGTHS (Viterbi).

    `explicit` carries, per measure, the length Audiveris read from a time signature symbol in that very measure (if it
    read one); matching it lowers the cost, unless 2 or more voices all exceed it. Measures without voices do not vote
    and inherit the neighbour.
    """
    states = CANDIDATE_LENGTHS
    best: list[dict[Fraction, tuple[Fraction, Fraction | None]]] = []
    for index, ends in enumerate(voice_ends_per_measure):
        column: dict[Fraction, tuple[Fraction, Fraction | None]] = {}
        for length in states:
            emission = length_cost(ends, length)
            # a symbol that 2 or more voices contradict by all overrunning is misread (Audiveris reads 7/8 as 3/4) and
            # earns no bonus; a single voice that overruns may be a rhythm error
            if explicit[index] == length and not (len(ends) >= 2 and min(ends) > length):
                emission -= BONUS_EXPLICIT_METER
            if index == 0:
                column[length] = (emission, None)
                continue
            previous_cost, previous_length = min(
                ((best[-1][other][0] + (0 if other == length else COST_METER_CHANGE), other) for other in states),
                key=lambda item: item[0],
            )
            column[length] = (previous_cost + emission, previous_length)
        best.append(column)
    if not best:
        return []
    length = min(states, key=lambda candidate: best[-1][candidate][0])
    path = [length]
    for column in reversed(best[1:]):
        length = column[length][1]
        path.append(length)
    return list(reversed(path))


def set_time_signature(measure: ET.Element, beats: int, beat_type: int) -> None:
    attributes = measure.find("attributes")
    if attributes is None:
        attributes = ET.Element("attributes")
        position = next((i for i, child in enumerate(measure) if child.tag in NOTE_STRUCTURE_TAGS or child.tag
                         == "direction"), len(measure))
        measure.insert(position, attributes)
    for stale in attributes.findall("time"):
        attributes.remove(stale)
    time_element = ET.Element("time")
    ET.SubElement(time_element, "beats").text = str(beats)
    ET.SubElement(time_element, "beat-type").text = str(beat_type)
    insert_at = 0
    for index, child in enumerate(attributes):
        if child.tag in ATTRIBUTES_BEFORE_TIME:
            insert_at = index + 1
    attributes.insert(insert_at, time_element)


def assign_lanes(
        content: MeasureContent, length_divisions: int) -> tuple[dict[tuple[int, int], list[VoiceEvent]], int, int]:
    """Splits the events of each staff into up to MAX_VOICES_PER_STAFF non-overlapping voices.

    Each event stays in its original voice if it is free; otherwise it goes to the first free voice of the staff. If
    all four are taken, it is added as a chord to an event that starts and lasts the same, and if there is none it is
    dropped. What overruns the measure is also dropped. Returns the voices, the dropped ones and those added to chords.
    """
    lanes: dict[tuple[int, int], list[VoiceEvent]] = {}
    lane_of_voice: dict[tuple[str, str], int] = {}
    dropped = merged = 0
    for event in sorted(content.events, key=lambda item: item.start):
        if event.start + event.duration > length_divisions:
            dropped += 1
            continue
        staff = int(event.staff)
        free = [lane for lane in range(MAX_VOICES_PER_STAFF) if _lane_end(lanes.get((staff, lane), [])) <= event.start]
        preferred = lane_of_voice.get((event.staff, event.voice))
        lane = preferred if preferred in free else (free[0] if free else None)
        if lane is None:
            partner = _chord_partner(lanes, staff, event)
            if partner is None:
                dropped += 1
            else:
                _merge_into_chord(partner, event)
                merged += 1
            continue
        lane_of_voice[(event.staff, event.voice)] = lane
        lanes.setdefault((staff, lane), []).append(event)
    return lanes, dropped, merged


def _lane_end(events: list[VoiceEvent]) -> int:
    return events[-1].start + events[-1].duration if events else 0


def _chord_partner(lanes: dict[tuple[int, int], list[VoiceEvent]], staff: int, event: VoiceEvent) -> VoiceEvent | None:
    for (lane_staff, _), events in lanes.items():
        for candidate in events:
            if (lane_staff == staff and candidate.start == event.start and candidate.duration == event.duration
                    and event.duration):
                return candidate
    return None


def _merge_into_chord(partner: VoiceEvent, event: VoiceEvent) -> None:
    for element in event.elements:
        if element.find("chord") is None:
            grace_count = len(element.findall("grace")) + len(element.findall("cue"))
            element.insert(grace_count, ET.Element("chord"))
        partner.elements.append(element)


def align_chord_members(event: VoiceEvent) -> None:
    """The members of a chord repeat the figure, dots and triplet ratio of the head and carry no beam or bracket
    of their own: the head marks them. Verovio discards the notes of the whole voice of the measure if a member carries
    `<beam>` or `<tuplet>` ("Adding 'beam' to a 'chord'") and MuseScore splits the chord badly if the figure differs."""
    head = event.elements[0]
    for member in event.elements[1:]:
        for stale in member.findall("beam") + member.findall("dot") + member.findall("time-modification"):
            member.remove(stale)
        for notations in member.findall("notations"):
            for tuplet in notations.findall("tuplet"):
                notations.remove(tuplet)
        duration_element, type_element = member.find("duration"), member.find("type")
        if duration_element is not None:
            duration_element.text = head.findtext("duration")
        if type_element is None or head.find("type") is None:
            continue
        type_element.text = head.findtext("type")
        position = list(member).index(type_element) + 1
        for copied in head.findall("dot") + head.findall("time-modification"):
            member.insert(position, copy.deepcopy(copied))
            position += 1


def lane_voice(staff: int, lane: int) -> str:
    """MusicXML voice number of a voice of a staff: 1 to 4 in the first, 5 to 8 in the second."""
    return str(MAX_VOICES_PER_STAFF * (staff - 1) + lane + 1)


@dataclass
class TupletGroup:
    """Consecutive events of a voice with the same tuplet ratio (triplet, quintuplet, etc.)."""
    actual: int
    normal: int
    span: Fraction  # real duration of the whole group, in divisions
    events: list[VoiceEvent] = field(default_factory=list)

    @property
    def end(self) -> int:
        return self.events[-1].start + self.events[-1].duration

    @property
    def filled(self) -> Fraction:
        return Fraction(sum(event.duration for event in self.events)) % self.span


def tuplet_ratio(event: VoiceEvent, divisions: int) -> tuple[int, int, Fraction] | None:
    """Ratio (actual, normal) and real duration of a whole group, or None if the event is not in a group."""
    note = event.elements[0]
    modification = note.find("time-modification")
    if modification is None or event.duration == 0:
        return None
    actual, normal = int(modification.findtext("actual-notes", "1")), int(modification.findtext("normal-notes", "1"))
    unit = NOTE_TYPE_WHOLES.get(modification.findtext("normal-type") or note.findtext("type", ""))
    if unit is None or actual == normal:
        return None
    return actual, normal, unit * 4 * divisions * normal


def group_tuplets(events: list[VoiceEvent], divisions: int) -> list[TupletGroup]:
    """Groups the way MuseScore does: a group continues while the notes are contiguous, of equal ratio and do not
    complete it."""
    groups: list[TupletGroup] = []
    current: TupletGroup | None = None
    for event in events:
        if event.duration == 0:
            continue
        ratio = tuplet_ratio(event, divisions)
        if ratio is None:
            current = None
            continue
        if current is None or (current.actual, current.normal, current.span) != ratio or event.start != current.end:
            current = TupletGroup(*ratio)
            groups.append(current)
        current.events.append(event)
        if current.filled == 0:
            current = None
    return groups


def complete_tuplets(events: list[VoiceEvent], limit: int, divisions: int) -> tuple[list[VoiceEvent], int, int]:
    """Completes with hidden rests the triplet groups from which Audiveris lost notes.

    MuseScore adds what an incomplete group lacks to the voice time, so everything after shifts and the voice
    overruns the measure. The rest goes in the gap the lost note left; if there is no gap (the next note starts
    right after or the measure ends) the group is rewritten without a ratio, as plain figures (the last one may take
    the remaining gap). If that is not possible either, the group is dropped. Returns the events, the fixed groups and
    the dropped notes.
    """
    completed = dropped = 0
    result = list(events)
    for group in group_tuplets(events, divisions):
        _reduce_ratio(group)
        _retag_group(group)
        if group.filled == 0:
            continue
        missing = group.span - group.filled
        following = [event.start for event in events if event.start >= group.end and event.duration
                     and event not in group.events]
        room = min(following, default=limit) - group.end
        rests = _hidden_tuplet_rests(group, missing, divisions) if room >= missing else None
        if rests is not None:
            position = result.index(group.events[-1]) + 1
            result[position:position] = rests
            completed += 1
        elif _rewrite_without_ratio(group, room, divisions):
            completed += 1
        else:
            result = [event for event in result if event not in group.events]
            dropped += len(group.events)
    return result, completed, dropped


def _reduce_ratio(group: TupletGroup) -> None:
    """A 6:4 missing three notes is a complete 3:2: the smallest ratio with which the group closes is used."""
    common = gcd(group.actual, group.normal)
    total = Fraction(sum(event.duration for event in group.events))
    for factor in range(common, 1, -1):
        if common % factor or total % (group.span / factor):
            continue
        group.actual, group.normal, group.span = group.actual // factor, group.normal // factor, group.span / factor
        for event in group.events:
            for element in event.elements:
                modification = element.find("time-modification")
                if modification is not None:
                    modification.find("actual-notes").text = str(group.actual)
                    modification.find("normal-notes").text = str(group.normal)
        return


def _retag_group(group: TupletGroup) -> None:
    """New triplet brackets: start on the first note of the group and stop on the last."""
    for event in group.events:
        for element in event.elements:
            for notations in element.findall("notations"):
                for tuplet in notations.findall("tuplet"):
                    notations.remove(tuplet)
    _notations(group.events[0].elements[0]).append(ET.Element("tuplet", {"type": "start", "number": "1"}))
    _notations(group.events[-1].elements[0]).append(ET.Element("tuplet", {"type": "stop", "number": "1"}))


def _notations(note: ET.Element) -> ET.Element:
    notations = note.find("notations")
    if notations is None:
        notations = ET.Element("notations")
        lyric_index = next((i for i, child in enumerate(note) if child.tag in ("lyric", "play", "listen")), len(note))
        note.insert(lyric_index, notations)
    return notations


def _hidden_tuplet_rests(group: TupletGroup, missing: Fraction, divisions: int) -> list[VoiceEvent] | None:
    """Invisible rests of the base figure of the group that complete `missing`, or None if they do not fit in
    divisions."""
    unit_type = group.events[0].elements[0].findtext("type")
    rest_duration = NOTE_TYPE_WHOLES[unit_type] * 4 * divisions * group.normal / group.actual
    count = missing / rest_duration
    if count.denominator != 1 or rest_duration.denominator != 1:
        return None
    template = group.events[-1]
    rests = []
    for index in range(int(count)):
        rest = ET.Element("note", {"print-object": "no"})
        ET.SubElement(rest, "rest")
        ET.SubElement(rest, "duration").text = str(int(rest_duration))
        ET.SubElement(rest, "voice").text = template.voice
        ET.SubElement(rest, "type").text = unit_type
        modification = ET.SubElement(rest, "time-modification")
        ET.SubElement(modification, "actual-notes").text = str(group.actual)
        ET.SubElement(modification, "normal-notes").text = str(group.normal)
        ET.SubElement(rest, "staff").text = template.staff
        start = group.end + index * int(rest_duration)
        rests.append(VoiceEvent([rest], start, int(rest_duration), template.voice, template.staff))
    for tuplet in group.events[-1].elements[0].findall("notations/tuplet"):
        if tuplet.get("type") == "stop":
            group.events[-1].elements[0].find("notations").remove(tuplet)
    _notations(rests[-1].elements[0]).append(ET.Element("tuplet", {"type": "stop", "number": "1"}))
    return rests


def _rewrite_without_ratio(group: TupletGroup, room: int, divisions: int) -> bool:
    """Rewrites the group as plain figures: as is or with the last note stretched up to what follows in the voice."""
    durations = [event.duration for event in group.events]
    for extra in (0, room):
        planned = [*durations[:-1], durations[-1] + extra]
        figures = [figure_for_duration(Fraction(duration, 4 * divisions)) for duration in planned]
        if all(figures) and all(element.find("type") is not None for event in group.events
                                for element in event.elements):
            for event, duration, figure in zip(group.events, planned, figures, strict=False):
                event.duration = duration
                for element in event.elements:
                    _set_figure(element, duration, *figure)
            return True
    return False


def _set_figure(note: ET.Element, duration: int, note_type: str, dots: int) -> None:
    for stale in note.findall("time-modification") + note.findall("dot"):
        note.remove(stale)
    for notations in note.findall("notations"):
        for tuplet in notations.findall("tuplet"):
            notations.remove(tuplet)
    duration_element = note.find("duration")
    if duration_element is not None:
        duration_element.text = str(duration)
    type_element = note.find("type")
    type_element.text = note_type
    position = list(note).index(type_element)
    for offset in range(dots):
        note.insert(position + 1 + offset, ET.Element("dot"))


def figure_for_duration(length: Fraction) -> tuple[str, int] | None:
    """Figure and dots (0 to 2) whose duration in whole notes is `length`."""
    for note_type, base in NOTE_TYPE_WHOLES.items():
        for dots in range(3):
            if base * (2 - Fraction(1, 2 ** dots)) == length:
                return note_type, dots
    return None


def has_explicit_tuplets(content: MeasureContent) -> bool:
    return any(tuplet_ratio(event, content.divisions) is not None for event in content.events)


def infer_implicit_tuplets(content: MeasureContent, reference: Fraction, explicit_seen: bool) -> int:
    """Turns into triplets (or sextuplets) the voices that overrun the measure because the score does not print the "3".

    An implicit triplet ("simile") leaves groups of equal notes that Audiveris reads as plain figures: the voice
    overruns the measure and, without this, the repairer would drop the leftover notes. For each voice that overruns,
    contiguous equal notes are grouped by 3 (3:2) or by 6 (6:4 in sixteenths or shorter) and the reading is accepted
    only if the voice fits in the measure and, besides, fills it exactly or the part already carries explicit triplets.
    Notes of another voice are not touched. Returns the groups created.
    """
    limit = reference * content.divisions * 4
    created = 0
    for key in sorted({(event.staff, event.voice) for event in content.events}):
        voice_events = sorted((event for event in content.events if (event.staff, event.voice) == key),
                              key=lambda item: item.start)
        if not voice_events or max(event.start + event.duration for event in voice_events) <= limit:
            continue
        plan = _plan_implicit_groups(voice_events)
        if not plan:
            continue
        shrink = sum(event.duration - event.duration * normal // actual for group, actual, normal in plan
                     for event in group)
        new_end = max(event.start + event.duration for event in voice_events) - shrink
        if new_end > limit or (new_end != limit and not explicit_seen):
            continue
        _apply_implicit_groups(voice_events, plan)
        created += len(plan)
    return created


def _plan_implicit_groups(voice_events: list[VoiceEvent]) -> list[tuple[list[VoiceEvent], int, int]]:
    """Candidate groups (events, actual, normal): runs of contiguous notes with the same figure and duration,
    undotted."""
    plan: list[tuple[list[VoiceEvent], int, int]] = []
    run: list[VoiceEvent] = []

    def close_run() -> None:
        position = 0
        note_type = run[0].elements[0].findtext("type") if run else None
        for actual, normal in IMPLICIT_TUPLETS:
            if actual == 6 and note_type not in SEXTUPLET_MAX_TYPES:
                continue
            while len(run) - position >= actual and (actual == 3 or (len(run) - position) % 6 == 0):
                group = run[position:position + actual]
                if all(event.duration * normal % actual == 0 for event in group):
                    plan.append((group, actual, normal))
                position += actual
        run.clear()

    for event in voice_events:
        note = event.elements[0]
        plain = (event.duration > 0 and note.find("grace") is None and note.find("time-modification") is None
                 and note.find("dot") is None and note.findtext("type") in NOTE_TYPE_WHOLES)
        same = (run and event.duration == run[0].duration
                and note.findtext("type") == run[0].elements[0].findtext("type")
                and event.start == run[-1].start + run[-1].duration)
        if plain and (not run or same):
            run.append(event)
            continue
        close_run()
        if plain:
            run.append(event)
    close_run()
    return plan


def _apply_implicit_groups(voice_events: list[VoiceEvent], plan: list[tuple[list[VoiceEvent], int, int]]) -> None:
    group_of = {id(event): (index, actual, normal) for index, (group, actual, normal) in enumerate(plan)
                for event in group}
    shift = 0
    for event in voice_events:
        event.start -= shift
        found = group_of.get(id(event))
        if found is None:
            continue
        _, actual, normal = found
        scaled = event.duration * normal // actual
        shift += event.duration - scaled
        event.duration = scaled
        for element in event.elements:
            element.find("duration").text = str(scaled)
            _set_time_modification(element, actual, normal)
    for group, _, _ in plan:
        _notations(group[0].elements[0]).append(ET.Element("tuplet", {"type": "start", "number": "1"}))
        _notations(group[-1].elements[0]).append(ET.Element("tuplet", {"type": "stop", "number": "1"}))


def _set_time_modification(note: ET.Element, actual: int, normal: int) -> None:
    modification = ET.Element("time-modification")
    ET.SubElement(modification, "actual-notes").text = str(actual)
    ET.SubElement(modification, "normal-notes").text = str(normal)
    after = max((index for index, child in enumerate(note) if child.tag in ("type", "dot", "accidental")),
                default=len(note) - 1)
    note.insert(after + 1, modification)


def scale_divisions(part: ET.Element, factor: int) -> None:
    """Multiplies the divisions of the part (and every duration) so a third of a figure lands on an integer."""
    for element in part.iter():
        if element.tag in ("divisions", "duration") and element.text:
            element.text = str(int(element.text) * factor)


@dataclass
class MeasureRepair:
    dropped: int = 0
    merged: int = 0
    tuplets_completed: int = 0


def rebuild_measure(measure: ET.Element, content: MeasureContent, length_divisions: int) -> MeasureRepair:
    """Rewrites the notes of the measure with fixed voices per staff, trimmed to the measure.

    MuseScore assigns the MusicXML voices to staves and to their 4 voices once for the whole part: a voice that
    appears in both staves or a fifth voice number in a staff shifts notes of later measures and
    rejects them ("Incomplete measure"). Audiveris numbers the voices per system (up to 12, spread over both
    staves), so here each staff always uses the same 4 numbers. Returns the dropped ones and those added to chords.
    """
    lanes, dropped, merged = assign_lanes(content, length_divisions)
    repair = MeasureRepair(dropped=dropped, merged=merged)
    for key, voice_events in lanes.items():
        lanes[key], completed, tuplet_notes_dropped = complete_tuplets(
            voice_events, length_divisions, content.divisions)
        repair.tuplets_completed += completed
        repair.dropped += tuplet_notes_dropped
        for event in lanes[key]:
            align_chord_members(event)
            _drop_breath_marks_past_barline(event, length_divisions)
    movable = [marker for marker in content.markers if _is_movable(marker)]
    for child in list(measure):
        if child.tag in NOTE_STRUCTURE_TAGS or any(child is marker.element for marker in movable):
            measure.remove(child)
    for child in content.trailing:
        measure.remove(child)

    pending = sorted(movable, key=lambda marker: marker.position)
    cursor = 0
    for (staff, lane), voice_events in sorted(lanes.items()):
        voice = lane_voice(staff, lane)
        if cursor:
            measure.append(_duration_element("backup", cursor))
            cursor = 0
        for event in voice_events:
            if event.start > cursor:
                measure.append(_forward_element(event.start - cursor, voice, event.staff))
                cursor = event.start
            while pending and pending[0].position <= event.start:
                measure.append(pending.pop(0).element)
            for element in event.elements:
                _set_voice(element, voice)
            measure.extend(event.elements)
            cursor += event.duration
    if cursor < length_divisions and lanes:
        staff, lane = max(lanes)
        measure.append(_forward_element(length_divisions - cursor, lane_voice(staff, lane), str(staff)))
    measure.extend(marker.element for marker in pending)
    measure.extend(content.trailing)
    return repair


def _drop_breath_marks_past_barline(event: VoiceEvent, length_divisions: int) -> None:
    """MuseScore places the breath mark (or caesura) at the end of the figure without applying the triplet ratio: on the
    last note of a triplet it lands after the barline and rejects the measure ("Element outside measure")."""
    modification = event.elements[0].find("time-modification")
    if modification is None:
        return
    scale = Fraction(int(modification.findtext("actual-notes", "1")), int(modification.findtext("normal-notes", "1")))
    if event.start + event.duration * scale <= length_divisions:
        return
    for element in event.elements:
        for articulations in element.findall("notations/articulations"):
            for mark in articulations.findall("breath-mark") + articulations.findall("caesura"):
                articulations.remove(mark)


def _is_movable(marker: Marker) -> bool:
    """Directions and attribute changes in the middle of a measure: they are relocated to their position when the voices
    are rewritten."""
    return marker.element.tag == "direction" or (marker.element.tag == "attributes" and marker.position > 0)


def _set_voice(note: ET.Element, voice: str) -> None:
    voice_element = note.find("voice")
    if voice_element is None:
        voice_element = ET.Element("voice")
        anchor = next((i for i, child in enumerate(note) if child.tag == "duration"), len(note) - 1)
        note.insert(anchor + 1, voice_element)
    voice_element.text = voice


def _duration_element(tag: str, duration: int) -> ET.Element:
    element = ET.Element(tag)
    ET.SubElement(element, "duration").text = str(duration)
    return element


def _forward_element(duration: int, voice: str, staff: str) -> ET.Element:
    element = _duration_element("forward", duration)
    ET.SubElement(element, "voice").text = voice
    ET.SubElement(element, "staff").text = staff
    return element


def infer_part_tuplets(contents: list[MeasureContent], declared_meters: list[tuple[int, int] | None]) -> list[int]:
    """Implicit triplets per measure, taking the declared meter (the last one read) as the reference length."""
    explicit_seen = False
    created: list[int] = []
    for content, meter in zip(contents, declared_meters, strict=False):
        count = 0
        if meter is not None:
            count = infer_implicit_tuplets(content, Fraction(*meter), explicit_seen)
        explicit_seen = explicit_seen or count > 0 or has_explicit_tuplets(content)
        created.append(count)
    return created


def read_part(part: ET.Element) -> tuple[list[MeasureContent], list[Fraction | None], list[tuple[int, int] | None]]:
    """Content of each measure, the length its time signature symbol declares (if it has one) and the meter in force."""
    divisions = 1
    contents: list[MeasureContent] = []
    declared: list[Fraction | None] = []
    declared_meters: list[tuple[int, int] | None] = []
    previous_meter: tuple[int, int] | None = None
    for measure in part.findall("measure"):
        for found in measure.findall("attributes/divisions"):
            divisions = int(found.text)
        contents.append(read_measure(measure, divisions))
        time_element = measure.find("attributes/time")
        if time_element is not None:
            previous_meter = (int(time_element.findtext("beats")), int(time_element.findtext("beat-type")))
        declared_meters.append(previous_meter)
        declared.append(declared_length(measure))
    return contents, declared, declared_meters


def has_overflowing_voice(contents: list[MeasureContent], declared_meters: list[tuple[int, int] | None]) -> bool:
    return any(
        meter is not None and end > Fraction(*meter) * content.divisions * 4
        for content, meter in zip(contents, declared_meters, strict=False) for end in content.voice_ends().values()
    )


def repair_part(part: ET.Element) -> RepairReport:
    measures = part.findall("measure")
    report = RepairReport(measures=len(measures))
    contents, declared, declared_meters = read_part(part)
    if has_overflowing_voice(contents, declared_meters) and any(content.divisions % 3 for content in contents):
        scale_divisions(part, 3)
        contents, declared, declared_meters = read_part(part)

    tuplets_by_measure = infer_part_tuplets(contents, declared_meters)
    report.tuplets_inferred += sum(tuplets_by_measure)
    voice_ends = [[Fraction(end, content.divisions * 4) for end in content.voice_ends().values()]
                  for content in contents]
    lengths = infer_measure_lengths(voice_ends, declared)

    current_meter: tuple[int, int] | None = None
    for index, (measure, content, length) in enumerate(zip(measures, contents, lengths, strict=False)):
        meter = meter_for_length(length, declared_meters[index])
        if meter != current_meter:
            set_time_signature(measure, *meter)
            report.time_signatures_set += 1
            report.meters.append((index + 1, f"{meter[0]}/{meter[1]}"))
            current_meter = meter
        else:
            for attributes in measure.findall("attributes"):
                for stale in attributes.findall("time"):
                    attributes.remove(stale)
        length_divisions = length * content.divisions * 4
        if length_divisions.denominator != 1:
            continue
        repair = rebuild_measure(measure, content, int(length_divisions))
        report.events_dropped += repair.dropped
        report.events_merged += repair.merged
        report.tuplets_completed += repair.tuplets_completed
        if repair.dropped or repair.merged:
            report.measures_rebuilt += 1
        if repair.dropped or repair.merged or repair.tuplets_completed or tuplets_by_measure[index]:
            report.measures_repaired += 1
    return report


def repair_musicxml(source: Path, target: Path) -> RepairReport:
    """Reads `source`, repairs each part and writes `target`."""
    tree = ET.parse(source)
    report = RepairReport()
    for part in tree.getroot().findall("part"):
        part_report = repair_part(part)
        report.measures += part_report.measures
        report.time_signatures_set += part_report.time_signatures_set
        report.measures_rebuilt += part_report.measures_rebuilt
        report.events_merged += part_report.events_merged
        report.tuplets_completed += part_report.tuplets_completed
        report.tuplets_inferred += part_report.tuplets_inferred
        report.measures_repaired += part_report.measures_repaired
        report.events_dropped += part_report.events_dropped
        report.meters.extend(part_report.meters)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    tree.write(temporary, encoding="UTF-8", xml_declaration=True)
    os.replace(temporary, target)
    return report
