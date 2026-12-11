"""Rule-based Spanish syllabifier (RAE), without dependencies, and whole-word division for the other languages.

It was written in-house instead of using pyphen: its patterns are typographic hyphenation (it does not split hiatus
or respect diphthongs) and its license is GPL/LGPL/MPL. Here there is no third-party license to declare.
"""
from __future__ import annotations

import re

SPANISH = "es"
STRONG = set("aeoáéó")
WEAK = set("iuüíú")
ACCENTED_WEAK = set("íú")
VOWELS = STRONG | WEAK | set("ÁÉÓÍÚ".lower())
# Consonant + l/r clusters that are not separated
INSEPARABLE = {"pl", "bl", "cl", "gl", "fl", "pr", "br", "cr", "gr", "fr", "tr", "dr", "kl", "kr"}
DIGRAPHS = {"ch", "ll", "rr"}
TOKEN = re.compile(r"^(\W*)(.*?)(\W*)$", re.UNICODE)


def is_vowel_at(word: str, index: int) -> bool:
    """Vowel, or 'y' at the end of a word (it sounds like i)."""
    char = word[index]
    if char in VOWELS:
        return True
    return char == "y" and index == len(word) - 1


def group_consonants(word: str) -> list[tuple[str, str]]:
    """Turns the word into a list of nuclei ("V") and consonants ("C"), joining digraphs and qu/gu."""
    units = []
    index = 0
    while index < len(word):
        char = word[index]
        pair = word[index:index + 2]
        if is_vowel_at(word, index):
            # the silent u of qu/gu + e/i was already consumed with the consonant
            units.append(("V", char))
            index += 1
        elif pair in DIGRAPHS:
            units.append(("C", pair))
            index += 2
        elif char in "qg" and word[index + 1:index + 2] == "u" and word[index + 2:index + 3] in ("e", "i", "é", "í"):
            units.append(("C", char + "u"))
            index += 2
        else:
            units.append(("C", char))
            index += 1
    return units


def is_hiatus(left: str, right: str) -> bool:
    """Two consecutive vowels form a hiatus if they are 2 strong ones or if a weak one carries an accent mark."""
    if left in STRONG and right in STRONG:
        return True
    if left in ACCENTED_WEAK and right in STRONG | WEAK:
        return True
    return bool(right in ACCENTED_WEAK and left in STRONG | WEAK)


def split_cluster(cluster: list[str]) -> int:
    """Splits a consonant cluster between two vowels: how many stay with the previous syllable."""
    count = len(cluster)
    if count == 1:
        return 0
    last_two = cluster[-2] + cluster[-1]
    if count == 2:
        return 0 if last_two in INSEPARABLE else 1
    # 3 or more: the final inseparable pair goes whole to the next syllable
    return count - 2 if last_two in INSEPARABLE else count - 1


def syllabify_word(word: str) -> list[str]:
    """Divides a word (letters only, lowercase or not) into syllables, keeping the original text."""
    lowered = word.lower()
    if not lowered:
        return []
    units = group_consonants(lowered)
    if not any(kind == "V" for kind, _ in units):
        return [word]
    # cut positions (unit index where a new syllable starts)
    cuts = []
    previous_vowel = None
    for index, (kind, value) in enumerate(units):
        if kind != "V":
            continue
        if previous_vowel is not None and previous_vowel == index - 1:
            if is_hiatus(units[previous_vowel][1], value):
                cuts.append(index)
        elif previous_vowel is not None:
            cluster = [units[position][1] for position in range(previous_vowel + 1, index)]
            cuts.append(previous_vowel + 1 + split_cluster(cluster))
        previous_vowel = index
    # the cuts are in units: they are converted to character positions
    unit_start = []
    char_position = 0
    for _, value in units:
        unit_start.append(char_position)
        char_position += len(value)
    pieces = []
    start = 0
    for cut in cuts:
        boundary = unit_start[cut]
        pieces.append(word[start:boundary])
        start = boundary
    pieces.append(word[start:])
    return pieces


def syllabify_token(token: str) -> list[str]:
    """Syllables of a token with attached punctuation: the leading punctuation goes to the first syllable and the
    trailing one to the last."""
    match = TOKEN.match(token)
    leading, core, trailing = match.groups()
    pieces = syllabify_word(core) if core else [core]
    if not pieces:
        return [token]
    pieces[0] = leading + pieces[0]
    pieces[-1] = pieces[-1] + trailing
    return pieces


def syllabify_for_language(token: str, language: str) -> list[str]:
    """Syllables of a token in the given language: own syllabification for Spanish; in the other languages, the whole
    word is one syllable (there are no syllabification rules for them yet)."""
    if language == SPANISH:
        return syllabify_token(token)
    return [token]
