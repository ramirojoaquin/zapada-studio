"""Nombres que vienen de los datos (fichas del catálogo, cabezas de la curación, afinaciones) en el idioma de la
interfaz.

El dato guarda su nombre en español y su id: es lo que queda en los JSON de las obras y no cambia. Aquí vive el nombre
en inglés de cada id, la fuente de la traducción (zapada_es.ts, contexto "DataNames"), y las funciones que devuelven el
nombre en el idioma vigente. Un id sin nombre aquí (un dato nuevo todavía sin traducir) se muestra con su nombre
guardado; tests/test_data_names.py comprueba que el catálogo y las cabezas están completos y traducidos.
"""
from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from zapada.separation.curated_tracks import CuratedUnit, DiscardedHead, FoldedHead, instrument_for_name
from zapada.separation.curation import AMBIGUOUS, QUESTION_AMBIGUOUS, QUESTION_TEXT, TAXONOMY
from zapada.separation.stem_curation import DRUMS_DOUBT_NAME, QUESTION_DRUMS_KIND

CONTEXT = "DataNames"

# Ficha del catálogo (id de src/zapada/instruments/data) -> nombre en inglés.
INSTRUMENT_NAMES = {
    "violin": QT_TRANSLATE_NOOP("DataNames", "Violin"),
    "viola": QT_TRANSLATE_NOOP("DataNames", "Viola"),
    "cello": QT_TRANSLATE_NOOP("DataNames", "Cello"),
    "double-bass": QT_TRANSLATE_NOOP("DataNames", "Double bass"),
    "trumpet-bb": QT_TRANSLATE_NOOP("DataNames", "Trumpet in B flat"),
    "trumpet-c": QT_TRANSLATE_NOOP("DataNames", "Trumpet in C"),
    "flugelhorn": QT_TRANSLATE_NOOP("DataNames", "Flugelhorn"),
    "french-horn": QT_TRANSLATE_NOOP("DataNames", "French horn in F"),
    "trombone-tenor": QT_TRANSLATE_NOOP("DataNames", "Tenor trombone"),
    "bass-trombone": QT_TRANSLATE_NOOP("DataNames", "Bass trombone"),
    "euphonium": QT_TRANSLATE_NOOP("DataNames", "Euphonium"),
    "tuba": QT_TRANSLATE_NOOP("DataNames", "Tuba"),
    "guitar": QT_TRANSLATE_NOOP("DataNames", "Guitar"),
    "guitar-7-string": QT_TRANSLATE_NOOP("DataNames", "7-string guitar"),
    "guitar-12-string": QT_TRANSLATE_NOOP("DataNames", "12-string guitar"),
    "bass-4-string": QT_TRANSLATE_NOOP("DataNames", "4-string bass"),
    "bass-5-string": QT_TRANSLATE_NOOP("DataNames", "5-string bass"),
    "bass-6-string": QT_TRANSLATE_NOOP("DataNames", "6-string bass"),
    "fretless-bass": QT_TRANSLATE_NOOP("DataNames", "Fretless bass"),
    "ukulele": QT_TRANSLATE_NOOP("DataNames", "Ukulele"),
    "baritone-ukulele": QT_TRANSLATE_NOOP("DataNames", "Baritone ukulele"),
    "mandolin": QT_TRANSLATE_NOOP("DataNames", "Mandolin"),
    "banjo-5-string": QT_TRANSLATE_NOOP("DataNames", "5-string banjo"),
    "charango": QT_TRANSLATE_NOOP("DataNames", "Charango"),
    "cuatro": QT_TRANSLATE_NOOP("DataNames", "Venezuelan cuatro"),
    "irish-bouzouki": QT_TRANSLATE_NOOP("DataNames", "Irish bouzouki"),
    "cavaquinho": QT_TRANSLATE_NOOP("DataNames", "Cavaquinho"),
    "staff": QT_TRANSLATE_NOOP("DataNames", "Staff"),
    "tablature": QT_TRANSLATE_NOOP("DataNames", "Tablature"),
    "roll": QT_TRANSLATE_NOOP("DataNames", "Roll"),
    "diatonic-harmonica": QT_TRANSLATE_NOOP("DataNames", "10-hole diatonic harmonica"),
    "chromatic-harmonica-12": QT_TRANSLATE_NOOP("DataNames", "12-hole chromatic harmonica"),
    "chromatic-harmonica-16": QT_TRANSLATE_NOOP("DataNames", "16-hole chromatic harmonica"),
    "piano": QT_TRANSLATE_NOOP("DataNames", "Piano"),
    "organ": QT_TRANSLATE_NOOP("DataNames", "Organ"),
    "synthesizer": QT_TRANSLATE_NOOP("DataNames", "Synthesizer"),
    "harpsichord": QT_TRANSLATE_NOOP("DataNames", "Harpsichord"),
    "melodica": QT_TRANSLATE_NOOP("DataNames", "Melodica"),
    "piano-accordion": QT_TRANSLATE_NOOP("DataNames", "Accordion, piano side"),
    "stradella-accordion": QT_TRANSLATE_NOOP("DataNames", "Accordion, Stradella bass"),
    "button-accordion": QT_TRANSLATE_NOOP("DataNames", "Button accordion"),
    "bandoneon": QT_TRANSLATE_NOOP("DataNames", "Bandoneon"),
    "harp": QT_TRANSLATE_NOOP("DataNames", "Harp"),
    "drum-kit": QT_TRANSLATE_NOOP("DataNames", "Drum kit"),
    "congas": QT_TRANSLATE_NOOP("DataNames", "Congas"),
    "bongos": QT_TRANSLATE_NOOP("DataNames", "Bongos"),
    "timbales": QT_TRANSLATE_NOOP("DataNames", "Timbales"),
    "cajon": QT_TRANSLATE_NOOP("DataNames", "Peruvian cajon"),
    "bombo-leguero": QT_TRANSLATE_NOOP("DataNames", "Bombo legüero"),
    "guiro-maracas-claves-cowbell": QT_TRANSLATE_NOOP("DataNames", "Guiro, maracas, claves and cowbell"),
    "timpani": QT_TRANSLATE_NOOP("DataNames", "Orchestral timpani"),
    "xylophone": QT_TRANSLATE_NOOP("DataNames", "Xylophone"),
    "marimba": QT_TRANSLATE_NOOP("DataNames", "Marimba"),
    "vibraphone": QT_TRANSLATE_NOOP("DataNames", "Vibraphone"),
    "glockenspiel": QT_TRANSLATE_NOOP("DataNames", "Glockenspiel"),
    "soprano": QT_TRANSLATE_NOOP("DataNames", "Soprano"),
    "mezzo-soprano": QT_TRANSLATE_NOOP("DataNames", "Mezzo-soprano"),
    "contralto": QT_TRANSLATE_NOOP("DataNames", "Contralto"),
    "tenor": QT_TRANSLATE_NOOP("DataNames", "Tenor"),
    "baritone": QT_TRANSLATE_NOOP("DataNames", "Baritone"),
    "bass": QT_TRANSLATE_NOOP("DataNames", "Bass voice"),
    "choir": QT_TRANSLATE_NOOP("DataNames", "Choir"),
    "flute": QT_TRANSLATE_NOOP("DataNames", "Flute"),
    "piccolo": QT_TRANSLATE_NOOP("DataNames", "Piccolo"),
    "recorder-soprano": QT_TRANSLATE_NOOP("DataNames", "Soprano recorder"),
    "quena": QT_TRANSLATE_NOOP("DataNames", "Quena"),
    "clarinet-bb": QT_TRANSLATE_NOOP("DataNames", "Clarinet in B flat"),
    "bass-clarinet": QT_TRANSLATE_NOOP("DataNames", "Bass clarinet"),
    "oboe": QT_TRANSLATE_NOOP("DataNames", "Oboe"),
    "english-horn": QT_TRANSLATE_NOOP("DataNames", "English horn"),
    "bassoon": QT_TRANSLATE_NOOP("DataNames", "Bassoon"),
    "soprano-sax": QT_TRANSLATE_NOOP("DataNames", "Soprano saxophone"),
    "alto-sax": QT_TRANSLATE_NOOP("DataNames", "Alto saxophone"),
    "tenor-sax": QT_TRANSLATE_NOOP("DataNames", "Tenor saxophone"),
    "baritone-sax": QT_TRANSLATE_NOOP("DataNames", "Baritone saxophone"),
}

# Cabeza del modelo de curación (clave de curation.TAXONOMY) -> nombre en inglés.
HEAD_NAMES = {
    "strings": QT_TRANSLATE_NOOP("DataNames", "Strings"),
    "bowed_strings": QT_TRANSLATE_NOOP("DataNames", "Bowed strings"),
    "violin": QT_TRANSLATE_NOOP("DataNames", "Violin"),
    "viola": QT_TRANSLATE_NOOP("DataNames", "Viola"),
    "cello": QT_TRANSLATE_NOOP("DataNames", "Cello"),
    "double-bass": QT_TRANSLATE_NOOP("DataNames", "Double bass"),
    "guitar": QT_TRANSLATE_NOOP("DataNames", "Guitars"),
    "acoustic-guitar": QT_TRANSLATE_NOOP("DataNames", "Acoustic guitar"),
    "electric-guitar": QT_TRANSLATE_NOOP("DataNames", "Electric guitar"),
    "dobro": QT_TRANSLATE_NOOP("DataNames", "Dobro"),
    "mandolin": QT_TRANSLATE_NOOP("DataNames", "Mandolin"),
    "banjo": QT_TRANSLATE_NOOP("DataNames", "Banjo"),
    "ukulele": QT_TRANSLATE_NOOP("DataNames", "Ukulele"),
    "sitar": QT_TRANSLATE_NOOP("DataNames", "Sitar"),
    "harp": QT_TRANSLATE_NOOP("DataNames", "Harp"),
    "bass": QT_TRANSLATE_NOOP("DataNames", "Bass"),
    "keys": QT_TRANSLATE_NOOP("DataNames", "Keyboards"),
    "piano": QT_TRANSLATE_NOOP("DataNames", "Piano"),
    "digital-piano": QT_TRANSLATE_NOOP("DataNames", "Digital piano"),
    "organ": QT_TRANSLATE_NOOP("DataNames", "Organ"),
    "harpsichord": QT_TRANSLATE_NOOP("DataNames", "Harpsichord"),
    "synth": QT_TRANSLATE_NOOP("DataNames", "Synthesizer"),
    "accordion": QT_TRANSLATE_NOOP("DataNames", "Accordion or bandoneon"),
    "harmonica": QT_TRANSLATE_NOOP("DataNames", "Harmonica"),
    "wind": QT_TRANSLATE_NOOP("DataNames", "Winds"),
    "woodwind": QT_TRANSLATE_NOOP("DataNames", "Woodwinds"),
    "flute": QT_TRANSLATE_NOOP("DataNames", "Flute"),
    "clarinet": QT_TRANSLATE_NOOP("DataNames", "Clarinet"),
    "oboe": QT_TRANSLATE_NOOP("DataNames", "Oboe"),
    "bassoon": QT_TRANSLATE_NOOP("DataNames", "Bassoon"),
    "saxophone": QT_TRANSLATE_NOOP("DataNames", "Saxophone"),
    "brass": QT_TRANSLATE_NOOP("DataNames", "Brass"),
    "trumpet": QT_TRANSLATE_NOOP("DataNames", "Trumpet"),
    "trombone": QT_TRANSLATE_NOOP("DataNames", "Trombone"),
    "french-horn": QT_TRANSLATE_NOOP("DataNames", "French horn"),
    "tuba": QT_TRANSLATE_NOOP("DataNames", "Tuba"),
    "drums": QT_TRANSLATE_NOOP("DataNames", "Drums"),
    "kick": QT_TRANSLATE_NOOP("DataNames", "Kick"),
    "snare": QT_TRANSLATE_NOOP("DataNames", "Snare"),
    "hh": QT_TRANSLATE_NOOP("DataNames", "Hi-hat"),
    "toms": QT_TRANSLATE_NOOP("DataNames", "Toms"),
    "percussion": QT_TRANSLATE_NOOP("DataNames", "Percussion"),
    "congas": QT_TRANSLATE_NOOP("DataNames", "Congas"),
    "tambourine": QT_TRANSLATE_NOOP("DataNames", "Tambourine"),
    "triangle": QT_TRANSLATE_NOOP("DataNames", "Triangle"),
    "timpani": QT_TRANSLATE_NOOP("DataNames", "Orchestral timpani"),
    "bells": QT_TRANSLATE_NOOP("DataNames", "Bells"),
    "glockenspiel": QT_TRANSLATE_NOOP("DataNames", "Glockenspiel"),
    "marimba": QT_TRANSLATE_NOOP("DataNames", "Marimba"),
    "wind-chimes": QT_TRANSLATE_NOOP("DataNames", "Wind chimes"),
    "vocal": QT_TRANSLATE_NOOP("DataNames", "Vocals"),
    "lead-vocal": QT_TRANSLATE_NOOP("DataNames", "Lead vocal"),
    "back-vocal": QT_TRANSLATE_NOOP("DataNames", "Backing vocals"),
}

# Afinación (su nombre guardado, que es el que usan las opciones de los visores) -> nombre en inglés.
TUNING_NAMES = {
    "Estándar": QT_TRANSLATE_NOOP("DataNames", "Standard"),
    "Drop D": QT_TRANSLATE_NOOP("DataNames", "Drop D"),
    "Lineal": QT_TRANSLATE_NOOP("DataNames", "Linear"),
    "Quintas": QT_TRANSLATE_NOOP("DataNames", "Fifths"),
    "Reentrante": QT_TRANSLATE_NOOP("DataNames", "Re-entrant"),
}

# Cabezas dudosas (curation.AMBIGUOUS): el nombre con "(dudoso)" y la pregunta, en inglés.
DOUBT_NAMES = {
    "accordion": QT_TRANSLATE_NOOP("DataNames", "Accordion or bandoneon (doubtful)"),
    "bass": QT_TRANSLATE_NOOP("DataNames", "Bass or double bass (doubtful)"),
    "harpsichord": QT_TRANSLATE_NOOP("DataNames", "Harpsichord (doubtful)"),
    "viola": QT_TRANSLATE_NOOP("DataNames", "Viola or violin (doubtful)"),
    "oboe": QT_TRANSLATE_NOOP("DataNames", "Oboe or English horn (doubtful)"),
    "harmonica": QT_TRANSLATE_NOOP("DataNames", "Harmonica or melodica (doubtful)"),
}
DOUBT_QUESTIONS = {
    "accordion": QT_TRANSLATE_NOOP("DataNames", "Is it a bandoneon, an accordion or a concertina? They sound alike "
                                                "with bandoneon voices."),
    "bass": QT_TRANSLATE_NOOP("DataNames", "Is it an electric bass or a double bass?"),
    "harpsichord": QT_TRANSLATE_NOOP("DataNames", "Is it a harpsichord or a plucked-sounding keyboard (piano, guitar "
                                                  "or harp)?"),
    "viola": QT_TRANSLATE_NOOP("DataNames", "Is it a viola or a violin playing low?"),
    "oboe": QT_TRANSLATE_NOOP("DataNames", "Is it an oboe or an English horn?"),
    "harmonica": QT_TRANSLATE_NOOP("DataNames", "Is it a harmonica or a melodica?"),
}
# El nombre de una cabeza que el modelo no distingue de otras (la ambigua tiene el suyo en DOUBT_NAMES).
DOUBTFUL_NAME = QT_TRANSLATE_NOOP("DataNames", "{name} (doubtful)")
# Las frases de las preguntas que se arman con datos: la cabeza que el modelo no distingue y las que oyeron lo mismo.
INDISTINGUISHABLE_QUESTION = QT_TRANSLATE_NOOP("DataNames", "The model cannot tell {name} from other instruments. "
                                                            "Which one is it?")
MIXED_HEADS_SENTENCE = QT_TRANSLATE_NOOP("DataNames", "The same sound was detected by heads of other families: {names}.")
# Candidatos de las preguntas que no son una ficha del catálogo (su nombre guardado).
EXTRA_CANDIDATE_NAMES = {
    "Concertina": QT_TRANSLATE_NOOP("DataNames", "Concertina"),
    "Percusión": QT_TRANSLATE_NOOP("DataNames", "Orchestral percussion"),
}
# The question of the drums track when EfficientAT is not sure (stem_curation.QUESTION_DRUMS_KIND).
DRUMS_DOUBT_LABEL = QT_TRANSLATE_NOOP("DataNames", "Drum kit or percussion (doubtful)")
DRUMS_QUESTION = QT_TRANSLATE_NOOP("DataNames", "Is the drums track a drum kit or orchestral percussion (timpani, "
                                                "bass drum, cymbals)? A drum kit is split into its pieces; "
                                                "percussion stays whole.")


def _translate(source: str) -> str:
    return QCoreApplication.translate(CONTEXT, source)


def instrument_name(instrument_id: str, stored_name: str = "") -> str:
    """El nombre de una ficha del catálogo en el idioma vigente; el guardado (o el id) si el id no tiene nombre."""
    source = INSTRUMENT_NAMES.get(instrument_id)
    return _translate(source) if source else stored_name or instrument_id


def head_name(head: str, stored_name: str = "") -> str:
    """El nombre de una cabeza del modelo de curación en el idioma vigente."""
    source = HEAD_NAMES.get(head)
    return _translate(source) if source else stored_name or head


def track_name(track: str) -> str:
    """El nombre de una pista separada (una cabeza del modelo o una ficha del catálogo) en el idioma vigente; nunca el
    identificador crudo: sin nombre conocido, el id con espacios y la primera letra en mayúscula."""
    if track in HEAD_NAMES:
        return head_name(track)
    if track in INSTRUMENT_NAMES:
        return instrument_name(track)
    return track.replace("_", " ").capitalize()


NOTE_SOURCE_NAMES = {
    "piano-stem": QT_TRANSLATE_NOOP("DataNames", "Separated piano"),
    "audio": QT_TRANSLATE_NOOP("DataNames", "Audio"),
    "notation": QT_TRANSLATE_NOOP("DataNames", "Score (notation)"),
    "omr": QT_TRANSLATE_NOOP("DataNames", "Score (OMR)"),
    "midi": QT_TRANSLATE_NOOP("DataNames", "MIDI file"),
}


def note_source_name(source: str) -> str:
    """El nombre de una fuente de notas (piano separado, audio, partitura, MIDI) en el idioma vigente; una pista
    separada usa el nombre de `track_name`. Nunca el identificador crudo."""
    if source in NOTE_SOURCE_NAMES:
        return _translate(NOTE_SOURCE_NAMES[source])
    return track_name(source)


def tuning_name(stored_name: str) -> str:
    source = TUNING_NAMES.get(stored_name)
    return _translate(source) if source else stored_name


def candidate_name(stored_name: str) -> str:
    """El nombre de un candidato de una pregunta de la curación (una ficha del catálogo, casi siempre)."""
    instrument_id = instrument_for_name(stored_name)
    if instrument_id is not None:
        return instrument_name(instrument_id, stored_name)
    head = next((key for key, entry in TAXONOMY.items() if entry.name == stored_name), None)
    if head is not None:
        return head_name(head, stored_name)
    source = EXTRA_CANDIDATE_NAMES.get(stored_name)
    return _translate(source) if source else stored_name


def unit_name(unit: CuratedUnit) -> str:
    """El nombre de una pista curada en el idioma vigente: el de su cabeza, el de la duda o el de la ficha que el
    usuario eligió al contestar la pregunta. Lo que no reconoce queda como se guardó."""
    if unit.name == DRUMS_DOUBT_NAME:
        return _translate(DRUMS_DOUBT_LABEL)
    ambiguity = AMBIGUOUS.get(unit.head)
    if ambiguity is not None and unit.name == ambiguity["name"]:
        return _translate(DOUBT_NAMES[unit.head])
    entry = TAXONOMY.get(unit.head)
    if entry is not None and unit.name == entry.name:
        return head_name(unit.head, unit.name)
    if entry is not None and unit.name == f"{entry.name} (dudoso)":
        return _translate(DOUBTFUL_NAME).format(name=head_name(unit.head))
    return candidate_name(unit.name)


def unit_question(unit: CuratedUnit) -> str:
    """La pregunta de una pista dudosa en el idioma vigente, armada con los datos de la pregunta y los nombres
    traducidos de sus cabezas; una oración guardada que no se reconoció se muestra tal cual."""
    question = unit.question
    if question is None:
        return ""
    if question.kind == QUESTION_TEXT:
        return question.text
    if question.kind == QUESTION_DRUMS_KIND:
        return _translate(DRUMS_QUESTION)
    if question.kind == QUESTION_AMBIGUOUS:
        text = _translate(DOUBT_QUESTIONS[question.head])
    else:
        text = _translate(INDISTINGUISHABLE_QUESTION).format(name=head_name(question.head).lower())
    if question.mixed_with:
        names = ", ".join(head_name(head) for head in question.mixed_with)
        text += " " + _translate(MIXED_HEADS_SENTENCE).format(names=names)
    return text


def discarded_name(head: DiscardedHead | FoldedHead) -> str:
    """El nombre de una cabeza descartada o plegada: la cabeza es lo que sigue a "/" en su clave ("other/violin")."""
    return head_name(head.key.split("/", 1)[-1], head.name)
