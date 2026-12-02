"""Silabeador español por reglas (RAE), sin dependencias, y división por palabra completa para los demás idiomas.

Se escribió propio en vez de usar pyphen: sus patrones son de guionado tipográfico (no parte hiatos ni respeta
diptongos) y su licencia es GPL/LGPL/MPL. Aquí no hay licencia de terceros que declarar.
"""
from __future__ import annotations

import re

SPANISH = "es"
STRONG = set("aeoáéó")
WEAK = set("iuüíú")
ACCENTED_WEAK = set("íú")
VOWELS = STRONG | WEAK | set("ÁÉÓÍÚ".lower())
# Grupos consonante + l/r que no se separan
INSEPARABLE = {"pl", "bl", "cl", "gl", "fl", "pr", "br", "cr", "gr", "fr", "tr", "dr", "kl", "kr"}
DIGRAPHS = {"ch", "ll", "rr"}
TOKEN = re.compile(r"^(\W*)(.*?)(\W*)$", re.UNICODE)


def is_vowel_at(word: str, index: int) -> bool:
    """Vocal, o 'y' al final de palabra (suena como i)."""
    char = word[index]
    if char in VOWELS:
        return True
    return char == "y" and index == len(word) - 1


def group_consonants(word: str) -> list[tuple[str, str]]:
    """Convierte la palabra en una lista de núcleos ("V") y consonantes ("C"), uniendo dígrafos y qu/gu."""
    units = []
    index = 0
    while index < len(word):
        char = word[index]
        pair = word[index:index + 2]
        if is_vowel_at(word, index):
            # la u muda de qu/gu + e/i ya se consumió con la consonante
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
    """Dos vocales seguidas forman hiato si son 2 fuertes o si una débil lleva tilde."""
    if left in STRONG and right in STRONG:
        return True
    if left in ACCENTED_WEAK and right in STRONG | WEAK:
        return True
    if right in ACCENTED_WEAK and left in STRONG | WEAK:
        return True
    return False


def split_cluster(cluster: list[str]) -> int:
    """Reparte un grupo de consonantes entre dos vocales: cuántas se quedan con la sílaba anterior."""
    count = len(cluster)
    if count == 1:
        return 0
    last_two = cluster[-2] + cluster[-1]
    if count == 2:
        return 0 if last_two in INSEPARABLE else 1
    # 3 o más: el par final inseparable pasa entero a la sílaba siguiente
    return count - 2 if last_two in INSEPARABLE else count - 1


def syllabify_word(word: str) -> list[str]:
    """Divide una palabra (solo letras, minúsculas o no) en sílabas, conservando el texto original."""
    lowered = word.lower()
    if not lowered:
        return []
    units = group_consonants(lowered)
    if not any(kind == "V" for kind, _ in units):
        return [word]
    # posiciones de corte (índice de unidad donde empieza una sílaba nueva)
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
    # los cortes están en unidades: se pasan a posiciones de carácter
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
    """Sílabas de un token con puntuación pegada: la puntuación inicial va a la primera sílaba y la final a la última."""
    match = TOKEN.match(token)
    leading, core, trailing = match.groups()
    pieces = syllabify_word(core) if core else [core]
    if not pieces:
        return [token]
    pieces[0] = leading + pieces[0]
    pieces[-1] = pieces[-1] + trailing
    return pieces


def syllabify_for_language(token: str, language: str) -> list[str]:
    """Sílabas de un token en el idioma dado: silabeo propio en español; en los demás idiomas, la palabra entera es
    una sílaba (no hay reglas de silabeo para ellos todavía)."""
    if language == SPANISH:
        return syllabify_token(token)
    return [token]
