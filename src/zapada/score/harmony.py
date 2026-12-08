"""Armonía sin Qt: tonalidades, ortografía de las notas (sostenidos y bemoles), estimación de la tonalidad con los
perfiles de Krumhansl-Kessler y lectura de acordes (símbolo, calidad, inversión y grados).

La lectura trabaja sobre el conjunto de clases de altura: las duplicaciones de octava no cambian el resultado.
Con 3 o más clases de altura se prueba cada una como raíz y gana la lectura con menos notas sin explicar, con
tercera real (antes que suspendida), con la raíz en el bajo y con menos extensiones."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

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


def _analyze_root(offsets: frozenset[int]) -> _Analysis:
    has = offsets.__contains__
    roles: dict[int, _Role] = {0: ("R", 0)}
    unexplained = 0
    alterations: set[str] = set()

    if has(4):
        third = "M"
        roles[4] = ("3", 2)
    elif has(3):
        third = "m"
        roles[3] = ("3", 2)
    elif has(5):
        third = "sus4"
        roles[5] = ("4", 3)
    elif has(2):
        third = "sus2"
        roles[2] = ("2", 1)
    else:
        third = ""
    third_rank = 0 if third in ("M", "m") else 1 if third else 2

    seventh = ""
    if has(10):
        seventh = "b7"
        roles[10] = ("7", 6)
        if has(11):
            unexplained += 1
            roles[11] = ("maj7", 6)
    elif has(11):
        seventh = "maj7"
        roles[11] = ("7", 6)

    fifth = ""
    if has(7):
        fifth = "P"
        roles[7] = ("5", 4)
    elif third == "m" and has(6):
        fifth = "dim"
        roles[6] = ("b5", 4)
    elif third == "M" and has(8):
        fifth = "aug"
        roles[8] = ("#5", 4)
    if fifth == "dim" and has(9) and not seventh:
        seventh = "dim7"
        roles[9] = ("7", 6)

    has_nine = has_eleven = has_thirteen = has_sixth = False
    if has(1):
        roles[1] = ("b9", 1)
        alterations.add("b9")
    if has(2) and third != "sus2":
        roles[2] = ("9", 1)
        has_nine = True
    if has(3) and third == "M":
        roles[3] = ("#9", 1)
        alterations.add("#9")
    if has(5) and third in ("M", "m"):
        roles[5] = ("11", 3)
        has_eleven = True
    if has(6) and fifth != "dim":
        if fifth == "P":
            roles[6] = ("#11", 3)
            alterations.add("#11")
        else:
            roles[6] = ("b5", 4)
            alterations.add("b5")
    if has(8) and fifth != "aug":
        roles[8] = ("b13", 5)
        alterations.add("b13")
        if fifth != "P" and third != "M":
            unexplained += 1
    if has(9) and seventh != "dim7":
        if seventh:
            roles[9] = ("13", 5)
            has_thirteen = True
        else:
            roles[9] = ("6", 5)
            has_sixth = True

    suffix, absorbed_sixth = _build_suffix(third, fifth, seventh, has_sixth)
    extras: list[str] = []
    highest = 13 if has_thirteen else 11 if has_eleven else 9 if has_nine else 0
    if highest and seventh in ("b7", "maj7"):
        suffix = suffix.replace("7", str(highest), 1)
    else:
        if absorbed_sixth and has_nine:
            suffix += "/9"
        elif has_nine:
            extras.append("add9")
        if has_eleven:
            extras.append("add11")
        if has_thirteen:
            extras.append("add13")
    if has_sixth and not absorbed_sixth:
        extras.append("add6")
    text = suffix + "".join(extras) + "".join(name for name in ALTERATION_ORDER if name in alterations)

    extension_count = sum(1 for label, _ in roles.values() if label in EXTENSION_LABELS)
    extension_count += 1 if "b5" in alterations else 0
    return _Analysis(roles, text, _classify(third, fifth, seventh), unexplained, third_rank, extension_count,
                     1 if seventh == "dim7" else 0)


def _build_suffix(third: str, fifth: str, seventh: str, has_sixth: bool) -> tuple[str, bool]:
    """Sufijo base del símbolo y si ya incluye la sexta."""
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
