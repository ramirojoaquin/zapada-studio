"""Harmony without Qt: keys, note spelling (sharps and flats), key estimation with the Krumhansl-Kessler profiles and
chord reading (symbol, quality, inversion and degrees).

The reading works on the set of pitch classes: octave doublings do not change the result. With 3 or more pitch
classes each one is tried as the root and the reading with the fewest unexplained notes wins, with a real third
(before suspended), with the root in the bass and with the fewest extensions."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

import numpy as np

LETTERS = "CDEFGAB"
# Pitch class of each natural letter.
NATURAL_PITCH_CLASS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
# Names without a key, and those of the keys with sharps or with flats.
DEFAULT_NAMES = ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
SHARP_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
FLAT_NAMES = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
# Order in which the sharps and the flats appear in the key signature.
SHARP_LETTER_ORDER = "FCGDAEB"
FLAT_LETTER_ORDER = "BEADGCF"
# Krumhansl-Kessler profiles (major and minor key), indexed by chromatic degree from the tonic.
MAJOR_PROFILE = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
MINOR_PROFILE = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
# Names of the intervals between two notes, by semitones from the low note (in English; the interface translates).
INTERVAL_NAMES = {
    1: "minor second", 2: "major second", 3: "minor third", 4: "major third", 5: "perfect fourth",
    6: "tritone", 7: "perfect fifth", 8: "minor sixth", 9: "major sixth", 10: "minor seventh", 11: "major seventh",
}
# Alterations in the order they are added to the symbol.
ALTERATION_ORDER = ("b5", "b9", "#9", "#11", "b13")
# Labels that count as an extension when choosing the root.
EXTENSION_LABELS = frozenset({"b9", "9", "#9", "11", "#11", "b13", "13", "6"})


def format_accidental(alter: int) -> str:
    return "#" * alter if alter > 0 else "b" * -alter


def alter_between(pitch_class: int, letter: str) -> int:
    """Alteration the letter needs to sound at that pitch class (from -6 to 5)."""
    return (pitch_class - NATURAL_PITCH_CLASS[letter] + 6) % 12 - 6


@dataclass(frozen=True)
class SpelledNote:
    midi: int
    letter: str
    alter: int
    octave: int

    def name(self) -> str:
        return f"{self.letter}{format_accidental(self.alter)}{self.octave}"

    def pitch_class_name(self) -> str:
        return f"{self.letter}{format_accidental(self.alter)}"


def make_spelled_note(midi: int, letter: str, alter: int) -> SpelledNote:
    # The octave is counted on the natural letter: Cb4 = 59 and B#3 = 60.
    return SpelledNote(midi, letter, alter, (midi - alter) // 12 - 1)


@dataclass(frozen=True)
class Key:
    tonic_letter: str
    tonic_alter: int
    mode: str
    sharps: int

    def tonic(self) -> str:
        return f"{self.tonic_letter}{format_accidental(self.tonic_alter)}"

    def label(self) -> str:
        return f"{self.tonic()} {self.mode}"

    def tonic_pitch_class(self) -> int:
        return (NATURAL_PITCH_CLASS[self.tonic_letter] + self.tonic_alter) % 12

    def alter_for_letter(self, letter: str) -> int:
        if self.sharps > 0 and letter in SHARP_LETTER_ORDER[: self.sharps]:
            return 1
        if self.sharps < 0 and letter in FLAT_LETTER_ORDER[: -self.sharps]:
            return -1
        return 0


def _make_keys() -> tuple[Key, ...]:
    major = (("C", 0, 0), ("G", 0, 1), ("D", 0, 2), ("A", 0, 3), ("E", 0, 4), ("B", 0, 5), ("F", 1, 6),
             ("D", -1, -5), ("A", -1, -4), ("E", -1, -3), ("B", -1, -2), ("F", 0, -1))
    minor = (("A", 0, 0), ("E", 0, 1), ("B", 0, 2), ("F", 1, 3), ("C", 1, 4), ("G", 1, 5), ("E", -1, -6),
             ("B", -1, -5), ("F", 0, -4), ("C", 0, -3), ("G", 0, -2), ("D", 0, -1))
    return (tuple(Key(letter, alter, "major", sharps) for letter, alter, sharps in major)
            + tuple(Key(letter, alter, "minor", sharps) for letter, alter, sharps in minor))


ALL_KEYS: tuple[Key, ...] = _make_keys()


def find_key(label: str) -> Key | None:
    for key in ALL_KEYS:
        if key.label() == label:
            return key
    return None


@dataclass(frozen=True)
class KeyEstimate:
    key: Key
    correlation: float


def estimate_key(pitches: Sequence[int], weights: Sequence[float]) -> KeyEstimate | None:
    """Most likely key of the passage; `weights` are the durations. None without notes or without weight."""
    histogram = np.zeros(12)
    for pitch, weight in zip(pitches, weights, strict=True):
        histogram[pitch % 12] += weight
    if histogram.sum() <= 0 or np.std(histogram) == 0:
        return None
    best: KeyEstimate | None = None
    for key in ALL_KEYS:
        profile = MAJOR_PROFILE if key.mode == "major" else MINOR_PROFILE
        tonic = key.tonic_pitch_class()
        rotated = np.array([profile[(pitch_class - tonic) % 12] for pitch_class in range(12)])
        correlation = float(np.corrcoef(histogram, rotated)[0, 1])
        if best is None or correlation > best.correlation:
            best = KeyEstimate(key, correlation)
    return best


def _parse_name(name: str) -> tuple[str, int]:
    return name[0], (1 if "#" in name else -1 if "b" in name[1:] else 0)


def preferred_spelling(pitch_class: int, key: Key | None) -> tuple[str, int]:
    """Letter and alteration a pitch class is written with: the key's scale one if it belongs to it (in minor also the
    leading tone), and otherwise the names with sharps or flats according to the key signature."""
    if key is None:
        return _parse_name(DEFAULT_NAMES[pitch_class])
    for letter in LETTERS:
        alter = key.alter_for_letter(letter)
        if (NATURAL_PITCH_CLASS[letter] + alter) % 12 == pitch_class:
            return letter, alter
    if key.mode == "minor":
        leading_letter = LETTERS[(LETTERS.index(key.tonic_letter) - 1) % 7]
        leading_pitch_class = (key.tonic_pitch_class() - 1) % 12
        if leading_pitch_class == pitch_class:
            return leading_letter, alter_between(pitch_class, leading_letter)
    names = SHARP_NAMES if key.sharps > 0 else FLAT_NAMES if key.sharps < 0 else DEFAULT_NAMES
    return _parse_name(names[pitch_class])


def spell_pitch(midi: int, key: Key | None) -> SpelledNote:
    letter, alter = preferred_spelling(midi % 12, key)
    return make_spelled_note(midi, letter, alter)


@dataclass(frozen=True)
class ChordReading:
    symbol: str
    quality: str
    root: SpelledNote | None
    bass: SpelledNote
    inversion: int
    intervals: tuple[str, ...]
    spelled: tuple[SpelledNote, ...]
    interval_name: str | None
    # Role of each note of `spelled` (same position): "R", "3", "7", "#11"... A single note is "R" in all its octaves;
    # an interval without a root ("interval") and a note the chord does not explain are left with "".
    roles: tuple[str, ...]


# Role of each distance in semitones from the root: degree label and letters advanced from the root.
_Role = tuple[str, int]


@dataclass(frozen=True)
class _Analysis:
    roles: dict[int, _Role]
    suffix: str
    quality: str
    unexplained: int
    third_rank: int
    extension_count: int
    allowed_doubles: int


# Intervals above the root, in semitones, by the role they usually play in a chord symbol.
MINOR_SECOND = 1
MAJOR_SECOND = 2
MINOR_THIRD = 3
MAJOR_THIRD = 4
PERFECT_FOURTH = 5
TRITONE = 6
PERFECT_FIFTH = 7
MINOR_SIXTH = 8
MAJOR_SIXTH = 9
MINOR_SEVENTH = 10
MAJOR_SEVENTH = 11


@dataclass
class _Extensions:
    """The tones above the triad and the seventh: the alterations of the symbol, which of 9, 11, 13 and 6 sound, and
    how many tones the reading cannot explain."""

    alterations: set[str] = field(default_factory=set)
    has_nine: bool = False
    has_eleven: bool = False
    has_thirteen: bool = False
    has_sixth: bool = False
    unexplained: int = 0


def _third_role(has: Callable[[int], bool], roles: dict[int, _Role]) -> str:
    """The third ("M", "m") or what replaces it ("sus4", "sus2"); empty without any of them."""
    for interval, third, role in ((MAJOR_THIRD, "M", ("3", 2)), (MINOR_THIRD, "m", ("3", 2)),
                                  (PERFECT_FOURTH, "sus4", ("4", 3)), (MAJOR_SECOND, "sus2", ("2", 1))):
        if has(interval):
            roles[interval] = role
            return third
    return ""


def _seventh_role(has: Callable[[int], bool], roles: dict[int, _Role]) -> tuple[str, int]:
    """The seventh ("b7", "maj7" or empty) and the tones it leaves unexplained: both sevenths at once read as b7 with
    a major seventh that does not belong to the chord."""
    if has(MINOR_SEVENTH):
        roles[MINOR_SEVENTH] = ("7", 6)
        if has(MAJOR_SEVENTH):
            roles[MAJOR_SEVENTH] = ("maj7", 6)
            return "b7", 1
        return "b7", 0
    if has(MAJOR_SEVENTH):
        roles[MAJOR_SEVENTH] = ("7", 6)
        return "maj7", 0
    return "", 0


def _fifth_role(has: Callable[[int], bool], roles: dict[int, _Role], third: str, seventh: str) -> tuple[str, str]:
    """The fifth ("P", "dim", "aug" or empty) and the seventh, which a diminished triad with a major sixth and no
    other seventh turns into "dim7"."""
    fifth = ""
    if has(PERFECT_FIFTH):
        fifth = "P"
        roles[PERFECT_FIFTH] = ("5", 4)
    elif third == "m" and has(TRITONE):
        fifth = "dim"
        roles[TRITONE] = ("b5", 4)
    elif third == "M" and has(MINOR_SIXTH):
        fifth = "aug"
        roles[MINOR_SIXTH] = ("#5", 4)
    if fifth == "dim" and has(MAJOR_SIXTH) and not seventh:
        seventh = "dim7"
        roles[MAJOR_SIXTH] = ("7", 6)
    return fifth, seventh


def _extension_roles(has: Callable[[int], bool], roles: dict[int, _Role], third: str, fifth: str,
                     seventh: str) -> _Extensions:
    """The roles of the tones the triad and the seventh did not take: ninths, elevenths, thirteenths, the sixth and
    the alterations. A minor sixth without a perfect fifth nor a major third is not explained."""
    extensions = _Extensions()
    if has(MINOR_SECOND):
        roles[MINOR_SECOND] = ("b9", 1)
        extensions.alterations.add("b9")
    if has(MAJOR_SECOND) and third != "sus2":
        roles[MAJOR_SECOND] = ("9", 1)
        extensions.has_nine = True
    if has(MINOR_THIRD) and third == "M":
        roles[MINOR_THIRD] = ("#9", 1)
        extensions.alterations.add("#9")
    if has(PERFECT_FOURTH) and third in ("M", "m"):
        roles[PERFECT_FOURTH] = ("11", 3)
        extensions.has_eleven = True
    if has(TRITONE) and fifth != "dim":
        if fifth == "P":
            roles[TRITONE] = ("#11", 3)
            extensions.alterations.add("#11")
        else:
            roles[TRITONE] = ("b5", 4)
            extensions.alterations.add("b5")
    if has(MINOR_SIXTH) and fifth != "aug":
        roles[MINOR_SIXTH] = ("b13", 5)
        extensions.alterations.add("b13")
        if fifth != "P" and third != "M":
            extensions.unexplained += 1
    if has(MAJOR_SIXTH) and seventh != "dim7":
        if seventh:
            roles[MAJOR_SIXTH] = ("13", 5)
            extensions.has_thirteen = True
        else:
            roles[MAJOR_SIXTH] = ("6", 5)
            extensions.has_sixth = True
    return extensions


def _symbol_suffix(third: str, fifth: str, seventh: str, extensions: _Extensions) -> str:
    """The symbol after the root: the base suffix, the highest extension over a seventh (or the added tones without
    one) and the alterations in ALTERATION_ORDER. A single added tone after a plain base is written `add9` (`Amadd9`);
    several, or one after a number (`6`, `sus4`), go in parentheses with the alterations: `Am(add9,11)`,
    `B6(add11)`."""
    suffix, absorbed_sixth = _build_suffix(third, fifth, seventh, extensions.has_sixth)
    added: list[str] = []
    highest = 13 if extensions.has_thirteen else 11 if extensions.has_eleven else 9 if extensions.has_nine else 0
    if highest and seventh in ("b7", "maj7"):
        suffix = suffix.replace("7", str(highest), 1)
    else:
        if absorbed_sixth and extensions.has_nine:
            suffix += "/9"
        elif extensions.has_nine:
            added.append("9")
        if extensions.has_eleven:
            added.append("11")
        if extensions.has_thirteen:
            added.append("13")
    if extensions.has_sixth and not absorbed_sixth:
        added.append("6")
    alterations = [name for name in ALTERATION_ORDER if name in extensions.alterations]
    if not added:
        return suffix + "".join(alterations)
    if len(added) == 1 and not alterations and not suffix[-1:].isdigit() and not suffix.endswith(")"):
        return f"{suffix}add{added[0]}"
    return f"{suffix}(add{','.join(added + alterations)})"


def _analyze_root(offsets: frozenset[int]) -> _Analysis:
    """The reading of a chord from one candidate root: the role of each tone (`offsets`, semitones above the root),
    the symbol suffix, the quality and the costs read_chord compares to pick the root (unexplained tones, how far the
    third is from a real third, extensions and allowed double accidentals)."""
    has = offsets.__contains__
    roles: dict[int, _Role] = {0: ("R", 0)}
    third = _third_role(has, roles)
    third_rank = 0 if third in ("M", "m") else 1 if third else 2
    seventh, unexplained = _seventh_role(has, roles)
    fifth, seventh = _fifth_role(has, roles, third, seventh)
    extensions = _extension_roles(has, roles, third, fifth, seventh)
    text = _symbol_suffix(third, fifth, seventh, extensions)
    extension_count = sum(1 for label, _ in roles.values() if label in EXTENSION_LABELS)
    extension_count += 1 if "b5" in extensions.alterations else 0
    return _Analysis(roles, text, _classify(third, fifth, seventh), unexplained + extensions.unexplained, third_rank,
                     extension_count, 1 if seventh == "dim7" else 0)


def _build_suffix(third: str, fifth: str, seventh: str, has_sixth: bool) -> tuple[str, bool]:
    """Base suffix of the symbol and whether it already includes the sixth."""
    plain_seventh = {"b7": "7", "maj7": "maj7"}.get(seventh, "")
    if third in ("sus2", "sus4"):
        return plain_seventh + third, False
    if third == "M":
        if fifth == "aug":
            return (plain_seventh + "#5", False) if seventh else ("aug", False)
        if seventh:
            return plain_seventh, False
        return ("6", True) if has_sixth else ("", False)
    if third == "m":
        if fifth == "dim":
            return {"dim7": "dim7", "b7": "m7b5", "maj7": "m(maj7)b5"}.get(seventh, "dim"), False
        if seventh:
            return {"b7": "m7", "maj7": "m(maj7)"}[seventh], False
        return ("m6", True) if has_sixth else ("m", False)
    return plain_seventh + "(no3)", False


def _classify(third: str, fifth: str, seventh: str) -> str:
    if third in ("sus2", "sus4"):
        return "suspended"
    if fifth == "aug":
        return "augmented"
    if third == "m" and fifth == "dim":
        return "half-diminished" if seventh == "b7" else "diminished"
    if third == "M":
        return "dominant" if seventh == "b7" else "major"
    if third == "m":
        return "minor"
    return "dominant" if seventh == "b7" else "power"


def _degree_number(label: str) -> int:
    if label == "R":
        return 1
    if label == "maj7":
        return 7
    return int(label.lstrip("#b"))


def _candidate_spellings(pitch_class: int, preferred: tuple[str, int]) -> list[tuple[str, int]]:
    others = [(letter, alter) for alter in (0, 1, -1) for letter in LETTERS
              if (NATURAL_PITCH_CLASS[letter] + alter) % 12 == pitch_class and (letter, alter) != preferred]
    return [preferred, *others]


def _spell_chord_tones(root_pitch_class: int, roles: dict[int, _Role], key: Key | None,
                       allowed_doubles: int) -> dict[int, tuple[str, int]]:
    """Spelling of each pitch class of the chord, counted from the root by degree. If the root forces more double
    alterations than the chord asks for, the root is rewritten enharmonically."""
    best: dict[int, tuple[str, int]] = {}
    best_cost = (True, 99)
    for root_letter, _root_alter in _candidate_spellings(root_pitch_class, preferred_spelling(root_pitch_class, key)):
        tones: dict[int, tuple[str, int]] = {}
        for offset, (_, letter_steps) in roles.items():
            letter = LETTERS[(LETTERS.index(root_letter) + letter_steps) % 7]
            pitch_class = (root_pitch_class + offset) % 12
            tones[pitch_class] = (letter, alter_between(pitch_class, letter))
        worst = max(abs(alter) for _, alter in tones.values())
        doubles = sum(1 for _, alter in tones.values() if abs(alter) == 2)
        if worst <= 2 and doubles <= allowed_doubles:
            return tones
        cost = (worst > 2, doubles)
        if cost < best_cost:
            best, best_cost = tones, cost
    return best


def _inversion(roles: dict[int, _Role], bass_offset: int) -> int:
    if bass_offset == 0:
        return 0
    label = roles[bass_offset][0]
    if label == "3":
        return 1
    if label in ("5", "b5", "#5"):
        return 2
    if label in ("7", "maj7"):
        return 3
    return -1


def _two_class_roots(pitch_classes: list[int]) -> tuple[int, str, dict[int, _Role], str] | None:
    """Root, quality, roles and suffix of a pair of pitch classes that form a fifth, major third or minor third."""
    first, second = pitch_classes
    for root, other in ((first, second), (second, first)):
        distance = (other - root) % 12
        if distance == 7:
            return root, "power", {0: ("R", 0), 7: ("5", 4)}, "5"
        if distance == 4:
            return root, "major", {0: ("R", 0), 4: ("3", 2)}, "(no5)"
        if distance == 3:
            return root, "minor", {0: ("R", 0), 3: ("3", 2)}, "m(no5)"
    return None


def read_chord(pitches: Iterable[int], key: Key | None = None) -> ChordReading | None:
    """Reads a chord: None if there are no notes."""
    sounding = sorted(set(pitches))
    if not sounding:
        return None
    bass_midi = sounding[0]
    bass_class = bass_midi % 12
    classes = sorted({pitch % 12 for pitch in sounding})

    if len(classes) == 1:
        bass = spell_pitch(bass_midi, key)
        spelled = tuple(spell_pitch(pitch, key) for pitch in sounding)
        return ChordReading(bass.pitch_class_name(), "note", bass, bass, 0, ("R",), spelled, None,
                            ("R",) * len(spelled))

    if len(classes) == 2:
        pair = _two_class_roots(classes)
        if pair is None:
            return _read_interval(sounding, key)
        root_class, quality, roles, suffix = pair
        allowed_doubles = 0
    else:
        offsets_by_root = {root: frozenset((pitch_class - root) % 12 for pitch_class in classes) for root in classes}
        analyses = {root: _analyze_root(offsets) for root, offsets in offsets_by_root.items()}
        root_class = min(analyses, key=lambda root: (analyses[root].unexplained, analyses[root].third_rank,
                                                     root != bass_class, analyses[root].extension_count,
                                                     (root - bass_class) % 12))
        chosen = analyses[root_class]
        roles, suffix, quality = chosen.roles, chosen.suffix, chosen.quality
        allowed_doubles = chosen.allowed_doubles

    tones = _spell_chord_tones(root_class, roles, key, allowed_doubles)
    spelled = tuple(make_spelled_note(pitch, *tones[pitch % 12]) for pitch in sounding)
    root_midi = next(pitch for pitch in sounding if pitch % 12 == root_class)
    root = make_spelled_note(root_midi, *tones[root_class])
    bass = make_spelled_note(bass_midi, *tones[bass_class])
    symbol = root.pitch_class_name() + suffix
    if bass_class != root_class and quality != "power":
        symbol += "/" + bass.pitch_class_name()
    degree_labels = sorted(roles.items(), key=lambda entry: (_degree_number(entry[1][0]), entry[0]))
    return ChordReading(symbol, quality, root, bass, _inversion(roles, (bass_class - root_class) % 12),
                        tuple(label for _, (label, _) in degree_labels), spelled, None,
                        tuple(roles.get((pitch - root_class) % 12, ("", 0))[0] for pitch in sounding))


def chord_symbol(root: int, offsets: Iterable[int], bass: int | None = None, key: Key | None = None) -> str:
    """The symbol of a chord whose root is already known (a decoded chord, not read from notes): `offsets` are its
    tones in semitones above the root and `bass` the pitch class in the bass (None or the root: no inversion). It
    follows the same rules and spelling as `read_chord`, so `Am7`, `C/E` and `Am9` come out the same from both."""
    root_class = root % 12
    analysis = _analyze_root(frozenset(offset % 12 for offset in offsets) | {0})
    tones = _spell_chord_tones(root_class, analysis.roles, key, analysis.allowed_doubles)
    letter, alter = tones[root_class]
    symbol = f"{letter}{format_accidental(alter)}{analysis.suffix}"
    if bass is None or bass % 12 == root_class or analysis.quality == "power":
        return symbol
    letter, alter = tones.get(bass % 12, preferred_spelling(bass % 12, key))
    return f"{symbol}/{letter}{format_accidental(alter)}"


def _read_interval(sounding: list[int], key: Key | None) -> ChordReading:
    spelled = tuple(spell_pitch(pitch, key) for pitch in sounding)
    bass = spelled[0]
    other = next(note for note in spelled if note.midi % 12 != bass.midi % 12)
    name = INTERVAL_NAMES[(other.midi - bass.midi) % 12]
    return ChordReading(f"{bass.pitch_class_name()} {other.pitch_class_name()}", "interval", None, bass, -1, (),
                        spelled, name, ("",) * len(spelled))


# --- Chords as a symbol: Roman numerals, simplified and suggested capo ---------------------------------

@dataclass(frozen=True)
class ChordParts:
    """A chord symbol (`Am7`, `C/E`, `F#m7b5`) split into its root, its suffix and its bass, with its quality (the same
    ones as `ChordReading.quality`)."""

    root: int
    suffix: str
    bass: int | None
    quality: str


def _name_length(text: str) -> int:
    """Length of the note name (letter and alterations) that `text` starts with."""
    length = 1
    while length < len(text) and text[length] in "#b":
        length += 1
    return length


def _pitch_class_of_name(name: str) -> int:
    return (NATURAL_PITCH_CLASS[name[0]] + name[1:].count("#") - name[1:].count("b")) % 12


def _suffix_quality(suffix: str) -> str:
    if suffix.startswith("dim"):
        return "diminished"
    if suffix.startswith("m7b5"):
        return "half-diminished"
    if suffix.startswith("m") and not suffix.startswith("maj"):
        return "minor"
    if suffix.startswith("aug") or "#5" in suffix:
        return "augmented"
    if suffix.startswith("sus"):
        return "suspended"
    if suffix == "(no3)":
        return "power"
    if suffix[:1].isdigit() and suffix[0] != "6":
        return "dominant"
    return "major"


def parse_chord_symbol(symbol: str) -> ChordParts | None:
    """Splits a symbol like the ones `read_chord` builds; None if it does not start with a note."""
    if not symbol or symbol[0] not in LETTERS:
        return None
    root_length = _name_length(symbol)
    rest = symbol[root_length:]
    bass: int | None = None
    slash = rest.rfind("/")
    if slash >= 0 and rest[slash + 1:slash
                           + 2] in tuple(LETTERS) and _name_length(rest[slash + 1:]) == len(rest) - slash - 1:
        bass = _pitch_class_of_name(rest[slash + 1:])
        rest = rest[:slash]
    return ChordParts(_pitch_class_of_name(symbol[:root_length]), rest, bass, _suffix_quality(rest))


def spell_root(pitch_class: int, key: Key | None) -> str:
    letter, alter = preferred_spelling(pitch_class % 12, key)
    return f"{letter}{format_accidental(alter)}"


def simplified_symbol(symbol: str, key: Key | None = None) -> str:
    """The chord reduced to a major or minor triad, without bass: Cmaj7 and G7 become C and G; Am7, Bdim and Bm7b5
    become Am and Bm."""
    parts = parse_chord_symbol(symbol)
    if parts is None:
        return symbol
    is_minor = parts.quality in ("minor", "diminished", "half-diminished")
    return spell_root(parts.root, key) + ("m" if is_minor else "")


def transpose_symbol(symbol: str, semitones: int, key: Key | None = None) -> str:
    """The same chord `semitones` higher (negative, lower); the spelling follows `key`, the destination one."""
    parts = parse_chord_symbol(symbol)
    if parts is None:
        return symbol
    text = spell_root(parts.root + semitones, key) + parts.suffix
    return text if parts.bass is None else f"{text}/{spell_root(parts.bass + semitones, key)}"


ROMAN_NUMERALS = ("I", "II", "III", "IV", "V", "VI", "VII")
# Distance in semitones from the tonic -> (degree 0 to 6, alteration). In major the reference is the major scale; in
# minor, the natural minor, and the leading tone (11) is written without alteration: "vii°" and not "#vii°".
MAJOR_DEGREES = ((0, 0), (1, -1), (1, 0), (2, -1), (2, 0), (3, 0), (3, 1), (4, 0), (5, -1), (5, 0), (6, -1), (6, 0))
MINOR_DEGREES = ((0, 0), (1, -1), (1, 0), (2, 0), (2, 1), (3, 0), (3, 1), (4, 0), (5, 0), (5, 1), (6, 0), (6, 0))
MAJOR_SCALE = frozenset({0, 2, 4, 5, 7, 9, 11})
MINOR_SCALE = frozenset({0, 2, 3, 5, 7, 8, 10})
# Degrees whose triad is major in the scale (in minor, with the V of the harmonic): on the others, a major or dominant
# chord is secondary.
MAJOR_SCALE_MAJOR_DEGREES = frozenset({0, 5, 7})
MINOR_SCALE_MAJOR_DEGREES = frozenset({3, 7, 8, 10})
# In minor, the major chord on the tonic (Picardy) and on the IV (Dorian) are borrowings, not secondary dominants.
MINOR_BORROWED_MAJORS = frozenset({0, 5})
# Figured bass of the bass according to whether the chord is a triad or a seventh: first, second and third inversion.
TRIAD_FIGURES = ("6", "64")
SEVENTH_FIGURES = ("65", "43", "42")
# Suffixes that are figured and the sign they leave next to the numeral (the 7 is replaced by the figure).
FIGURED_SIGNS = {"": "", "m": "", "dim": "°", "aug": "+", "7": "", "m7": "", "m7b5": "ø", "dim7": "°"}
SEVENTH_SUFFIXES = frozenset({"7", "m7", "m7b5", "dim7"})
# Distances from the bass to the root of each inversion: third, fifth and seventh in the bass.
INVERSION_DISTANCES = ((3, 4), (6, 7, 8), (9, 10, 11))


def _roman_name(offset: int, mode: str, is_lower: bool) -> str:
    degree, alter = (MINOR_DEGREES if mode == "minor" else MAJOR_DEGREES)[offset % 12]
    numeral = ROMAN_NUMERALS[degree]
    return format_accidental(alter) + (numeral.lower() if is_lower else numeral)


def _roman_suffix(parts: ChordParts) -> str:
    """What follows the numeral: the symbol's suffix without the minor `m`, with ° (diminished), ø (half-diminished) and
    +."""
    suffix = parts.suffix
    if parts.quality == "diminished":
        return "°" + suffix[3:]
    if parts.quality == "half-diminished":
        return "ø7" + suffix[4:]
    if parts.quality == "augmented" and suffix.startswith("aug"):
        return "+" + suffix[3:]
    if parts.quality == "minor":
        return suffix[1:]
    return suffix


def _secondary_target(parts: ChordParts, offset: int, mode: str) -> int | None:
    """The distance from the tonic of the degree `parts` is the dominant of (a scale degree that is not the tonic), or
    None if it is not a secondary dominant."""
    if parts.quality not in ("major", "dominant"):
        return None
    scale = MINOR_SCALE if mode == "minor" else MAJOR_SCALE
    major_degrees = MINOR_SCALE_MAJOR_DEGREES if mode == "minor" else MAJOR_SCALE_MAJOR_DEGREES
    target = (offset + 5) % 12
    if target == 0 or target not in scale:
        return None
    if parts.quality == "dominant":
        return None if offset == 7 else target
    if offset not in scale or offset in major_degrees or (mode == "minor" and offset in MINOR_BORROWED_MAJORS):
        return None
    return target


def _bass_figure(parts: ChordParts) -> str | None:
    """The inversion figure (6, 64, 65, 43, 42) of a chord whose bass is one of its notes; None if the chord is not
    figured (extensions) or the bass is not one of its notes."""
    if parts.bass is None or parts.suffix not in FIGURED_SIGNS:
        return None
    distance = (parts.bass - parts.root) % 12
    is_seventh = parts.suffix in SEVENTH_SUFFIXES
    figures = SEVENTH_FIGURES if is_seventh else TRIAD_FIGURES
    groups = INVERSION_DISTANCES[:len(figures)]
    return next((figure for figure, group in zip(figures, groups, strict=True) if distance in group), None)


def roman_degree(symbol: str, key: Key | None) -> str:
    """The chord's degree in the key: `ii`, `V7`, `bVII`, `vii°`, `V7/V`. Uppercase for majors and dominants,
    lowercase for minors and diminished; a borrowing carries its alteration and a dominant of another degree, its
    target. Inversions are figured (`V65`, `I64`); a bass foreign to the chord follows after a slash. Without a key or
    without a readable symbol it returns the symbol as is."""
    parts = parse_chord_symbol(symbol)
    if parts is None or key is None:
        return symbol
    mode = key.mode
    tonic = key.tonic_pitch_class()
    offset = (parts.root - tonic) % 12
    major_degrees = MINOR_SCALE_MAJOR_DEGREES if mode == "minor" else MAJOR_SCALE_MAJOR_DEGREES
    target = _secondary_target(parts, offset, mode)
    if target is not None:
        destination = _roman_name(target, mode, target not in major_degrees)
        return f"V{_roman_suffix(parts)}/{destination}"
    is_lower = parts.quality in ("minor", "diminished", "half-diminished")
    numeral = _roman_name(offset, mode, is_lower)
    figure = _bass_figure(parts)
    if figure is not None:
        return numeral + FIGURED_SIGNS[parts.suffix] + figure
    text = numeral + _roman_suffix(parts)
    if parts.bass is not None and parts.bass != parts.root:
        text += "/" + _roman_name((parts.bass - tonic) % 12, mode, False)
    return text


@dataclass(frozen=True)
class CapoSuggestion:
    """The capo that leaves the most chords in open shape: the fret, the shapes that result (without repeats, in order
    of appearance) and how many of the counted chords come out open."""

    fret: int
    shapes: tuple[str, ...]
    open_count: int
    total_count: int


# Open guitar and ukulele shapes by chord family: roots (C = 0) that are played without a capo.
OPEN_SHAPES: dict[str, frozenset[int]] = {
    "": frozenset({0, 2, 4, 7, 9}),
    "m": frozenset({2, 4, 9}),
    "7": frozenset({0, 2, 4, 7, 9, 11}),
    "maj7": frozenset({0, 2, 5, 7, 9}),
    "m7": frozenset({2, 4, 9}),
    "sus2": frozenset({2, 9}),
    "sus4": frozenset({2, 4, 9}),
}
MAX_CAPO_FRET = 7


def is_open_shape(parts: ChordParts, capo: int) -> bool:
    """Whether the chord, played with the capo at `capo`, comes out in an open shape (the family is the exact suffix: a
    `G9` or a `Cadd9` do not count)."""
    return parts.suffix in OPEN_SHAPES and (parts.root - capo) % 12 in OPEN_SHAPES[parts.suffix]


def suggest_capo(symbols: Sequence[str], key: Key | None = None,
                 max_fret: int = MAX_CAPO_FRET) -> CapoSuggestion | None:
    """The capo fret (0 to `max_fret`) with the most chords of `symbols` in open shape; on a tie, the lowest. The
    symbols are repeated as many times as they sound: what sounds most weighs more. None if there is no readable
    chord."""
    chords = [parts for symbol in symbols if (parts := parse_chord_symbol(symbol)) is not None]
    if not chords:
        return None
    best_fret = max(range(max_fret + 1), key=lambda fret: (sum(is_open_shape(parts, fret) for parts in chords), -fret))
    shape_key = None if key is None else find_key(f"{spell_root(key.tonic_pitch_class() - best_fret, None)} {key.mode}")
    shapes: list[str] = []
    for symbol in symbols:
        shape = transpose_symbol(symbol, -best_fret, shape_key)
        if shape not in shapes:
            shapes.append(shape)
    open_count = sum(is_open_shape(parts, best_fret) for parts in chords)
    return CapoSuggestion(best_fret, tuple(shapes), open_count, len(chords))


CHORD_STYLES = ("names", "degrees", "both")


def chord_label(symbol: str, key: Key | None, style: str = "names", is_simplified: bool = False) -> str:
    """The text of a chord on the chord line: `style` is "names", "degrees" or "both" (`Am · vi`); simplified first
    reduces the chord to its triad."""
    text = simplified_symbol(symbol, key) if is_simplified else symbol
    if style == "degrees":
        return roman_degree(text, key)
    if style == "both":
        degree = roman_degree(text, key)
        return text if degree == text else f"{text} · {degree}"
    return text
