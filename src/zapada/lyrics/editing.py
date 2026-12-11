"""Corregir la letra a mano (COMP-17): cambiar el texto de un verso, mover su tiempo o el de una palabra, unir y partir
versos, con deshacer. Opera sobre el documento de `lyrics.json` (docs/formats.md, "Letra") sin Qt ni WhisperX.

El texto nuevo de un verso conserva el tiempo de sus palabras si tiene las mismas; si no, las reparte en el lapso del
verso por cantidad de letras y marca el verso `needs_realign`, hasta que el motor lo alinea con la voz (`realign_window`
y `apply_realigned_words`). Cada cambio marca el documento `is_edited`: la etapa `lyrics` pregunta antes de pisarlo.
"""
from __future__ import annotations

import copy
from collections.abc import Callable

from zapada.lyrics.document import fill_verse_syllables, first_known, last_known
from zapada.lyrics.provided import REALIGN_PADDING_SECONDS, build_verse_entry

MIN_VERSE_SECONDS = 0.2
MIN_WORD_SECONDS = 0.05
UNTIMED_VERSE_SECONDS = 3.0
MAX_UNDO_STEPS = 200


def verse_text(verse: dict) -> str:
    """El texto del verso: sus palabras con un espacio."""
    return " ".join(str(word["text"]) for word in verse.get("words", []))


def map_verse_times(verse: dict, convert: Callable[[float], float]) -> None:
    """Aplica `convert` a cada tiempo conocido del verso, sus palabras y sus sílabas."""
    def convert_key(entry: dict, key: str) -> None:
        if entry.get(key) is not None:
            entry[key] = round(convert(entry[key]), 3)

    for key in ("start", "end"):
        convert_key(verse, key)
    for word in verse.get("words", []):
        for key in ("start", "end"):
            convert_key(word, key)
        for syllable in word.get("syllables", []):
            for key in ("start", "end"):
                convert_key(syllable, key)


def linear_map(old_start: float, old_end: float, new_start: float, new_end: float) -> Callable[[float], float]:
    """La función que lleva el lapso viejo al nuevo, proporcional; con un lapso viejo vacío, solo corre."""
    old_length = old_end - old_start
    if old_length <= 0:
        return lambda seconds: seconds - old_start + new_start
    scale = (new_end - new_start) / old_length
    return lambda seconds: new_start + (seconds - old_start) * scale


def refresh_verse_span(verse: dict) -> None:
    """El verso va de la primera a la última palabra con tiempo."""
    words = verse.get("words", [])
    start = first_known([word.get("start") for word in words])
    end = last_known([word.get("end") for word in words])
    if start is not None and end is not None:
        verse["start"], verse["end"] = start, end


class LyricsEditSession:
    """El documento en edición y su pila de deshacer: cada operación guarda el documento anterior."""

    def __init__(self, document: dict) -> None:
        self.document = copy.deepcopy(document)
        self._undo: list[dict] = []

    @property
    def language(self) -> str:
        return str(self.document.get("language") or "")

    @property
    def verses(self) -> list[dict]:
        return self.document["verses"]

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def is_edited(self) -> bool:
        return self.document.get("is_edited") is True

    def _remember(self) -> None:
        self._undo.append(copy.deepcopy(self.document))
        del self._undo[:-MAX_UNDO_STEPS]

    def _finish(self) -> None:
        self.document["is_edited"] = True

    def undo(self) -> bool:
        if not self._undo:
            return False
        self.document = self._undo.pop()
        return True

    def replace_document(self, document: dict) -> None:
        """Toma un documento nuevo (el que dejó el motor al realinear), con el anterior para deshacer."""
        self._remember()
        self.document = copy.deepcopy(document)
        self._finish()

    def verse_span(self, index: int) -> tuple[float, float]:
        """Inicio y fin del verso; uno sin tiempo toma el fin del anterior y dura UNTIMED_VERSE_SECONDS."""
        verse = self.verses[index]
        previous_end = self.verses[index - 1].get("end") if index else None
        start = verse["start"] if verse.get("start") is not None else (previous_end or 0.0)
        end = verse["end"] if verse.get("end") is not None else start + UNTIMED_VERSE_SECONDS
        return start, max(end, start)

    def set_verse_text(self, index: int, text: str) -> bool:
        """Cambia el texto del verso; con texto vacío lo borra. False si no cambió nada."""
        tokens = text.split()
        verse = self.verses[index]
        if tokens == [str(word["text"]) for word in verse.get("words", [])]:
            return False
        self._remember()
        if not tokens:
            del self.verses[index]
            self._finish()
            return True
        start, end = self.verse_span(index)
        old_words = verse.get("words", [])
        if len(tokens) == len(old_words):
            words = [word if word["text"] == token else self._retimed_word(token, word["start"], word["end"])
                     for word, token in zip(old_words, tokens, strict=True)]
        else:
            words = self._spread_words(tokens, start, end)
        self.verses[index] = {"start": start, "end": end, "words": words, "needs_realign": True}
        self._finish()
        return True

    def _retimed_word(self, text: str, start: float | None, end: float | None) -> dict:
        return build_verse_entry([{"text": text, "start": start, "end": end, "score": None, "chars": []}],
                                            self.language)["words"][0]

    def _spread_words(self, tokens: list[str], start: float, end: float) -> list[dict]:
        total = sum(len(token) for token in tokens)
        words, cursor = [], 0
        for token in tokens:
            word_start = start + (end - start) * cursor / total
            cursor += len(token)
            words.append({"text": token, "start": round(word_start, 3),
                          "end": round(start + (end - start) * cursor / total, 3), "score": None, "chars": []})
        return build_verse_entry(words, self.language)["words"]

    def move_verse(self, index: int, new_start: float) -> bool:
        """Corre el verso entero (palabras y sílabas) para que empiece en `new_start`; nunca antes de 0."""
        start, end = self.verse_span(index)
        new_start = max(new_start, 0.0)
        if abs(new_start - start) < 1e-6:
            return False
        self._remember()
        self._set_span(index, new_start, new_start + (end - start))
        self._finish()
        return True

    def resize_verse(self, index: int, new_start: float, new_end: float) -> bool:
        """Lleva el verso a otro lapso, estirando sus palabras en proporción (al menos MIN_VERSE_SECONDS)."""
        start, end = self.verse_span(index)
        new_start = max(new_start, 0.0)
        new_end = max(new_end, new_start + MIN_VERSE_SECONDS)
        if abs(new_start - start) < 1e-6 and abs(new_end - end) < 1e-6:
            return False
        self._remember()
        self._set_span(index, new_start, new_end)
        self._finish()
        return True

    def _set_span(self, index: int, new_start: float, new_end: float) -> None:
        verse = self.verses[index]
        start, end = self.verse_span(index)
        if verse.get("start") is None or verse.get("end") is None:
            verse["start"], verse["end"] = start, end
        map_verse_times(verse, linear_map(start, end, new_start, new_end))

    def move_word(self, verse_index: int, word_index: int, new_start: float, new_end: float | None = None) -> bool:
        """Lleva una palabra a otro lapso (sin `new_end`, conserva su duración); sus sílabas se reparten en proporción y
        el verso se ajusta a sus palabras. Una palabra sin tiempo toma el lapso de su verso."""
        verse = self.verses[verse_index]
        word = verse["words"][word_index]
        verse_start, verse_end = self.verse_span(verse_index)
        old_start = word["start"] if word.get("start") is not None else verse_start
        old_end = word["end"] if word.get("end") is not None else verse_end
        new_start = max(new_start, 0.0)
        new_end = max(new_start + (old_end - old_start) if new_end is None else new_end, new_start + MIN_WORD_SECONDS)
        if abs(new_start - old_start) < 1e-6 and abs(new_end - old_end) < 1e-6:
            return False
        self._remember()
        convert = linear_map(old_start, old_end, new_start, new_end)
        for syllable in word.get("syllables", []):
            for key in ("start", "end"):
                if syllable.get(key) is not None:
                    syllable[key] = round(convert(syllable[key]), 3)
        word["start"], word["end"] = round(new_start, 3), round(new_end, 3)
        fill_verse_syllables(verse["words"])
        refresh_verse_span(verse)
        self._finish()
        return True

    def merge_with_next(self, index: int) -> bool:
        """Une el verso con el siguiente en uno solo."""
        if index + 1 >= len(self.verses):
            return False
        self._remember()
        first, second = self.verses[index], self.verses[index + 1]
        merged = {"start": first.get("start"),
                  "end": second.get("end") if second.get("end") is not None else first.get("end"),
                  "words": first["words"] + second["words"]}
        if first.get("needs_realign") or second.get("needs_realign"):
            merged["needs_realign"] = True
        self.verses[index:index + 2] = [merged]
        self._finish()
        return True

    def split_verse(self, index: int, word_index: int) -> bool:
        """Parte el verso antes de la palabra `word_index` (entre 1 y la última)."""
        words = self.verses[index].get("words", [])
        if not 0 < word_index < len(words):
            return False
        self._remember()
        verse = self.verses[index]
        first_words, second_words = words[:word_index], words[word_index:]
        first = {"start": verse.get("start"), "end": first_words[-1].get("end"), "words": first_words}
        second = {"start": second_words[0].get("start"), "end": verse.get("end"), "words": second_words}
        for part in (first, second):
            if verse.get("needs_realign"):
                part["needs_realign"] = True
        self.verses[index:index + 1] = [first, second]
        self._finish()
        return True

    def realign_window(self, index: int) -> tuple[str, float, float]:
        """El texto del verso y la ventana de la voz (con aire alrededor) donde el motor lo alinea de nuevo."""
        start, end = self.verse_span(index)
        duration = float(self.document.get("duration_seconds") or end + REALIGN_PADDING_SECONDS)
        return (verse_text(self.verses[index]), max(start - REALIGN_PADDING_SECONDS, 0.0),
                min(end + REALIGN_PADDING_SECONDS, duration))

    def apply_realigned_words(self, index: int, words: list[dict]) -> bool:
        """Pone en el verso las palabras que alineó el motor (text, start, end, score, chars). Si no quedó ninguna con
        tiempo, el verso conserva el suyo."""
        entry = build_verse_entry(words, self.language)
        if not entry["words"]:
            return False
        self._remember()
        if entry["start"] is None or entry["end"] is None:
            entry["start"], entry["end"] = self.verse_span(index)
        self.verses[index] = entry
        self._finish()
        return True


def has_pending_realign(document: dict) -> bool:
    """Si algún verso cambió de texto y todavía no se alineó con la voz."""
    return any(verse.get("needs_realign") for verse in document.get("verses", []))
