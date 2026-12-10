"""Armonía sin Qt: tonalidades, ortografía de las notas (sostenidos y bemoles), estimación de la tonalidad con los
perfiles de Krumhansl-Kessler y lectura de acordes (símbolo, calidad, inversión y grados).

La lectura trabaja sobre el conjunto de clases de altura: las duplicaciones de octava no cambian el resultado.
Con 3 o más clases de altura se prueba cada una como raíz y gana la lectura con menos notas sin explicar, con
tercera real (antes que suspendida), con la raíz en el bajo y con menos extensiones."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

import numpy as np

LETTERS = "CDEFGAB"
# Clase de altura de cada letra natural.
NATURAL_PITCH_CLASS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
# Nombres sin tonalidad, y los de las tonalidades con sostenidos o con bemoles.
DEFAULT_NAMES = ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
SHARP_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
FLAT_NAMES = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
# Orden en que aparecen los sostenidos y los bemoles en la armadura.
SHARP_LETTER_ORDER = "FCGDAEB"
FLAT_LETTER_ORDER = "BEADGCF"
# Perfiles de Krumhansl-Kessler (tonalidad mayor y menor), indexados por grado cromático desde la tónica.
MAJOR_PROFILE = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
MINOR_PROFILE = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
# Nombres de los intervalos entre dos notas, por semitonos desde la nota grave (en inglés; la interfaz traduce).
INTERVAL_NAMES = {
    1: "minor second", 2: "major second", 3: "minor third", 4: "major third", 5: "perfect fourth",
    6: "tritone", 7: "perfect fifth", 8: "minor sixth", 9: "major sixth", 10: "minor seventh", 11: "major seventh",
}
# Alteraciones en el orden en que se agregan al símbolo.
ALTERATION_ORDER = ("b5", "b9", "#9", "#11", "b13")
# Etiquetas que cuentan como extensión al elegir la raíz.
EXTENSION_LABELS = frozenset({"b9", "9", "#9", "11", "#11", "b13", "13", "6"})


def format_accidental(alter: int) -> str:
    return "#" * alter if alter > 0 else "b" * -alter


def alter_between(pitch_class: int, letter: str) -> int:
    """Alteración que necesita la letra para sonar en esa clase de altura (de -6 a 5)."""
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
    # La octava se cuenta sobre la letra natural: Cb4 = 59 y B#3 = 60.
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
    """Tonalidad más probable del pasaje; `weights` son las duraciones. None sin notas o sin peso."""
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
    """Letra y alteración con que se escribe una clase de altura: la de la escala de la tonalidad si pertenece a
    ella (en menor también la sensible), y si no los nombres con sostenidos o bemoles según la armadura."""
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
    # Papel de cada nota de `spelled` (misma posición): "R", "3", "7", "#11"... Una nota sola es "R" en todas sus
    # octavas; un intervalo sin raíz ("interval") y una nota que el acorde no explica quedan con "".
    roles: tuple[str, ...]


# Papel de cada distancia en semitones desde la raíz: etiqueta del grado y letras que se avanzan desde la raíz.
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
    one) and the alterations in ALTERATION_ORDER."""
    suffix, absorbed_sixth = _build_suffix(third, fifth, seventh, extensions.has_sixth)
    extras: list[str] = []
    highest = 13 if extensions.has_thirteen else 11 if extensions.has_eleven else 9 if extensions.has_nine else 0
    if highest and seventh in ("b7", "maj7"):
        suffix = suffix.replace("7", str(highest), 1)
    else:
        if absorbed_sixth and extensions.has_nine:
            suffix += "/9"
        elif extensions.has_nine:
            extras.append("add9")
        if extensions.has_eleven:
            extras.append("add11")
        if extensions.has_thirteen:
            extras.append("add13")
    if extensions.has_sixth and not absorbed_sixth:
        extras.append("add6")
    return suffix + "".join(extras) + "".join(name for name in ALTERATION_ORDER if name in extensions.alterations)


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
    """Ortografía de cada clase de altura del acorde, contada desde la raíz por grado. Si la raíz obliga a más
    dobles alteraciones de las que el acorde pide, se reescribe la raíz enarmónicamente."""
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
    """Raíz, calidad, papeles y sufijo de un par de clases de altura que forman quinta, tercera mayor o menor."""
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
    """Lee un acorde: None si no hay notas."""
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


def _read_interval(sounding: list[int], key: Key | None) -> ChordReading:
    spelled = tuple(spell_pitch(pitch, key) for pitch in sounding)
    bass = spelled[0]
    other = next(note for note in spelled if note.midi % 12 != bass.midi % 12)
    name = INTERVAL_NAMES[(other.midi - bass.midi) % 12]
    return ChordReading(f"{bass.pitch_class_name()} {other.pitch_class_name()}", "interval", None, bass, -1, (),
                        spelled, name, ("",) * len(spelled))


# --- Acordes como símbolo: grados romanos, simplificados y cejilla sugerida (COMP-12) ---------------------------

@dataclass(frozen=True)
class ChordParts:
    """Un símbolo de acorde (`Am7`, `C/E`, `F#m7b5`) partido en su raíz, su sufijo y su bajo, con su calidad (las
    mismas de `ChordReading.quality`)."""

    root: int
    suffix: str
    bass: int | None
    quality: str


def _name_length(text: str) -> int:
    """Largo del nombre de nota (letra y alteraciones) con que empieza `text`."""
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
    """Parte un símbolo como los que arma `read_chord`; None si no empieza con una nota."""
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
    """El acorde reducido a tríada mayor o menor, sin bajo: Cmaj7 y G7 pasan a C y G; Am7, Bdim y Bm7b5 a Am y Bm."""
    parts = parse_chord_symbol(symbol)
    if parts is None:
        return symbol
    is_minor = parts.quality in ("minor", "diminished", "half-diminished")
    return spell_root(parts.root, key) + ("m" if is_minor else "")


def transpose_symbol(symbol: str, semitones: int, key: Key | None = None) -> str:
    """El mismo acorde `semitones` más arriba (negativo, más abajo); la ortografía sigue a `key`, la de llegada."""
    parts = parse_chord_symbol(symbol)
    if parts is None:
        return symbol
    text = spell_root(parts.root + semitones, key) + parts.suffix
    return text if parts.bass is None else f"{text}/{spell_root(parts.bass + semitones, key)}"


ROMAN_NUMERALS = ("I", "II", "III", "IV", "V", "VI", "VII")
# Distancia en semitonos desde la tónica -> (grado de 0 a 6, alteración). En mayor la referencia es la escala mayor;
# en menor, la menor natural, y la sensible (11) se escribe sin alteración: "vii°" y no "#vii°".
MAJOR_DEGREES = ((0, 0), (1, -1), (1, 0), (2, -1), (2, 0), (3, 0), (3, 1), (4, 0), (5, -1), (5, 0), (6, -1), (6, 0))
MINOR_DEGREES = ((0, 0), (1, -1), (1, 0), (2, 0), (2, 1), (3, 0), (3, 1), (4, 0), (5, 0), (5, 1), (6, 0), (6, 0))
MAJOR_SCALE = frozenset({0, 2, 4, 5, 7, 9, 11})
MINOR_SCALE = frozenset({0, 2, 3, 5, 7, 8, 10})
# Grados cuya tríada es mayor en la escala (en menor, con el V de la armónica): sobre los otros, un acorde mayor o
# dominante es secundario.
MAJOR_SCALE_MAJOR_DEGREES = frozenset({0, 5, 7})
MINOR_SCALE_MAJOR_DEGREES = frozenset({3, 7, 8, 10})
# En menor, el acorde mayor sobre la tónica (picarda) y sobre el IV (dórico) son préstamos, no dominantes secundarias.
MINOR_BORROWED_MAJORS = frozenset({0, 5})
# Cifrado del bajo según el acorde sea tríada o de séptima: primera, segunda y tercera inversión.
TRIAD_FIGURES = ("6", "64")
SEVENTH_FIGURES = ("65", "43", "42")
# Sufijos que se cifran y el signo que dejan junto al numeral (el 7 lo reemplaza la cifra).
FIGURED_SIGNS = {"": "", "m": "", "dim": "°", "aug": "+", "7": "", "m7": "", "m7b5": "ø", "dim7": "°"}
SEVENTH_SUFFIXES = frozenset({"7", "m7", "m7b5", "dim7"})
# Distancias del bajo a la raíz de cada inversión: tercera, quinta y séptima en el bajo.
INVERSION_DISTANCES = ((3, 4), (6, 7, 8), (9, 10, 11))


def _roman_name(offset: int, mode: str, is_lower: bool) -> str:
    degree, alter = (MINOR_DEGREES if mode == "minor" else MAJOR_DEGREES)[offset % 12]
    numeral = ROMAN_NUMERALS[degree]
    return format_accidental(alter) + (numeral.lower() if is_lower else numeral)


def _roman_suffix(parts: ChordParts) -> str:
    """Lo que sigue al numeral: el sufijo del símbolo sin la `m` de menor, con ° (disminuido), ø (semidisminuido) y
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
    """La distancia desde la tónica del grado al que `parts` es dominante (un grado de la escala que no es la
    tónica), o None si no es una dominante secundaria."""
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
    """La cifra de la inversión (6, 64, 65, 43, 42) de un acorde cuyo bajo es una de sus notas; None si el acorde
    no se cifra (extensiones) o el bajo no es una nota suya."""
    if parts.bass is None or parts.suffix not in FIGURED_SIGNS:
        return None
    distance = (parts.bass - parts.root) % 12
    is_seventh = parts.suffix in SEVENTH_SUFFIXES
    figures = SEVENTH_FIGURES if is_seventh else TRIAD_FIGURES
    groups = INVERSION_DISTANCES[:len(figures)]
    return next((figure for figure, group in zip(figures, groups, strict=True) if distance in group), None)


def roman_degree(symbol: str, key: Key | None) -> str:
    """El grado del acorde en la tonalidad: `ii`, `V7`, `bVII`, `vii°`, `V7/V`. Mayúscula para los mayores y los
    dominantes, minúscula para los menores y disminuidos; un préstamo lleva su alteración y una dominante de otro
    grado, su destino. Las inversiones se cifran (`V65`, `I64`); el bajo ajeno al acorde sigue después de una barra.
    Sin tonalidad o sin símbolo legible devuelve el símbolo tal cual."""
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
    """La cejilla que deja más acordes en forma abierta: el traste, las formas que quedan (sin repetir, en orden de
    aparición) y cuántos acordes salen abiertos de los que se contaron."""

    fret: int
    shapes: tuple[str, ...]
    open_count: int
    total_count: int


# Formas abiertas de guitarra y ukelele por familia de acorde: raíces (C = 0) que se tocan sin cejilla.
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
    """Si el acorde, tocado con la cejilla en `capo`, sale en una forma abierta (la familia es el sufijo exacto: un
    `G9` o un `Cadd9` no se cuentan)."""
    return parts.suffix in OPEN_SHAPES and (parts.root - capo) % 12 in OPEN_SHAPES[parts.suffix]


def suggest_capo(symbols: Sequence[str], key: Key | None = None,
                 max_fret: int = MAX_CAPO_FRET) -> CapoSuggestion | None:
    """El traste de cejilla (0 a `max_fret`) con más acordes de `symbols` en forma abierta; a igualdad, el más bajo.
    Los símbolos se repiten tantas veces como suenan: lo que más suena pesa más. None si no hay un acorde legible."""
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
    """El texto de un acorde en la línea de acordes: `style` es "names", "degrees" o "both" (`Am · vi`);
    simplificado reduce primero el acorde a su tríada."""
    text = simplified_symbol(symbol, key) if is_simplified else symbol
    if style == "degrees":
        return roman_degree(text, key)
    if style == "both":
        degree = roman_degree(text, key)
        return text if degree == text else f"{text} · {degree}"
    return text
