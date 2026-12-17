"""Names that come from the data (catalog sheets, curation heads, tunings) in the interface language.

The data stores its name in English and its id: that is what stays in the works' JSON files and does not change.
Here lives the name of each id, the source of the translation (zapada_es.ts, context "DataNames"), and the
functions that return the name in the current language. An id with no name here (new data not yet translated) is
shown with its stored name; tests/test_data_names.py checks that the catalog and the heads are complete and
translated. The wind fingering tables store their labels and doubts in English: FINGERING_TEXTS marks them for
translation and `fingering_text` shows them in the current language.
"""
from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from zapada.app import i18n
from zapada.audio.track_tree import (
    DRUM_KIT_NAME_KEY,
    DRUM_PIECE_NAMES,
    DRUMS_DOUBTFUL_NAME_KEY,
    GROUP_KIND_NAMES,
    PERCUSSION_NAME_KEY,
    STEM_NAMES,
    NameKind,
    NodeName,
)
from zapada.audio.track_tree import unit_name as tree_unit_name
from zapada.instruments.percussion_sounds import UNKNOWN_LANE_PREFIX, PercussionLane, PercussionStroke
from zapada.separation.curated_tracks import CuratedUnit, DiscardedHead, FoldedHead, instrument_for_name
from zapada.separation.curation import AMBIGUOUS, QUESTION_AMBIGUOUS, QUESTION_TEXT, QUESTION_UNHEARD, TAXONOMY
from zapada.separation.stem_curation import DRUMS_DOUBT_NAME, QUESTION_DRUMS_KIND, QUESTION_STEM_HEARD_KIND
from zapada.separation.stems import OTHERS_STEM
from zapada.transcription.track_notes import UNIT_SEPARATOR

CONTEXT = "DataNames"

# Catalog sheet (id from src/zapada/instruments/data) -> English name.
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
    "percussion": QT_TRANSLATE_NOOP("DataNames", "Percussion"),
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
    "recorder-sopranino": QT_TRANSLATE_NOOP("DataNames", "Sopranino recorder"),
    "recorder-alto": QT_TRANSLATE_NOOP("DataNames", "Alto recorder"),
    "recorder-tenor": QT_TRANSLATE_NOOP("DataNames", "Tenor recorder"),
    "alto-flute": QT_TRANSLATE_NOOP("DataNames", "Alto flute"),
    "bass-flute": QT_TRANSLATE_NOOP("DataNames", "Bass flute"),
    "quena": QT_TRANSLATE_NOOP("DataNames", "Quena"),
    "clarinet-bb": QT_TRANSLATE_NOOP("DataNames", "Clarinet in B flat"),
    "clarinet-a": QT_TRANSLATE_NOOP("DataNames", "Clarinet in A"),
    "clarinet-eb": QT_TRANSLATE_NOOP("DataNames", "Clarinet in E flat"),
    "bass-clarinet": QT_TRANSLATE_NOOP("DataNames", "Bass clarinet"),
    "oboe": QT_TRANSLATE_NOOP("DataNames", "Oboe"),
    "english-horn": QT_TRANSLATE_NOOP("DataNames", "English horn"),
    "bassoon": QT_TRANSLATE_NOOP("DataNames", "Bassoon"),
    "contrabassoon": QT_TRANSLATE_NOOP("DataNames", "Contrabassoon"),
    "soprano-sax": QT_TRANSLATE_NOOP("DataNames", "Soprano saxophone"),
    "alto-sax": QT_TRANSLATE_NOOP("DataNames", "Alto saxophone"),
    "tenor-sax": QT_TRANSLATE_NOOP("DataNames", "Tenor saxophone"),
    "baritone-sax": QT_TRANSLATE_NOOP("DataNames", "Baritone saxophone"),
}

# Curation model head (key of curation.TAXONOMY) -> English name.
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

# Tuning (its stored name, the one the viewer options use) -> English name.
TUNING_NAMES = {
    "Standard": QT_TRANSLATE_NOOP("DataNames", "Standard"),
    "Drop D": QT_TRANSLATE_NOOP("DataNames", "Drop D"),
    "Linear": QT_TRANSLATE_NOOP("DataNames", "Linear"),
    "Fifths": QT_TRANSLATE_NOOP("DataNames", "Fifths"),
    "Re-entrant": QT_TRANSLATE_NOOP("DataNames", "Re-entrant"),
}

# Doubtful heads (curation.AMBIGUOUS): the name with "(doubtful)" and the question, in English.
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
# The name of a head that the model cannot tell apart from others (the ambiguous one has its own in DOUBT_NAMES).
DOUBTFUL_NAME = QT_TRANSLATE_NOOP("DataNames", "{name} (doubtful)")
# The sentences of the questions built from data: the head the model cannot tell apart and the ones that heard the same
# thing.
INDISTINGUISHABLE_QUESTION = QT_TRANSLATE_NOOP("DataNames", "The model cannot tell {name} from other instruments. "
                                                            "Which one is it?")
UNHEARD_QUESTION = QT_TRANSLATE_NOOP("DataNames", "The model does not hear {name} here, but something else. Which "
                                                  "instrument is it?")
STEM_HEARD_QUESTION = QT_TRANSLATE_NOOP("DataNames", "The model hears {heard} in this track, not {name}. Which "
                                                     "instrument is it?")
MIXED_HEADS_SENTENCE = QT_TRANSLATE_NOOP("DataNames",
                                         "The same sound was detected by heads of other families: {names}.")
# Candidates of the questions that are not a catalog sheet (their stored name).
EXTRA_CANDIDATE_NAMES = {
    "Concertina": QT_TRANSLATE_NOOP("DataNames", "Concertina"),
}
# The question of the drums track when EfficientAT is not sure (stem_curation.QUESTION_DRUMS_KIND).
DRUMS_DOUBT_LABEL = QT_TRANSLATE_NOOP("DataNames", "Drum kit or percussion (doubtful)")
DRUMS_QUESTION = QT_TRANSLATE_NOOP("DataNames", "Is the drums track a drum kit or percussion (congas, shakers, "
                                                "timpani, hand drums)? A drum kit is split into its pieces; "
                                                "percussion stays whole, with every sound in its own lane.")
# The lanes of the percussion viewer (zapada.instruments.percussion_sounds), and those no class names.
PERCUSSION_LANE_NAMES = {
    "crash": QT_TRANSLATE_NOOP("DataNames", "Crash cymbal"),
    "ride": QT_TRANSLATE_NOOP("DataNames", "Ride"),
    "hihat": QT_TRANSLATE_NOOP("DataNames", "Hi-hat"),
    "triangle": QT_TRANSLATE_NOOP("DataNames", "Triangle"),
    "bells": QT_TRANSLATE_NOOP("DataNames", "Bells"),
    "tambourine": QT_TRANSLATE_NOOP("DataNames", "Tambourine"),
    "shaker": QT_TRANSLATE_NOOP("DataNames", "Shaker"),
    "cabasa": QT_TRANSLATE_NOOP("DataNames", "Cabasa"),
    "guiro": QT_TRANSLATE_NOOP("DataNames", "Guiro"),
    "claves": QT_TRANSLATE_NOOP("DataNames", "Claves"),
    "wood-block": QT_TRANSLATE_NOOP("DataNames", "Wood block"),
    "cowbell": QT_TRANSLATE_NOOP("DataNames", "Cowbell"),
    "agogo": QT_TRANSLATE_NOOP("DataNames", "Agogo"),
    "mallets": QT_TRANSLATE_NOOP("DataNames", "Mallets"),
    "steelpan": QT_TRANSLATE_NOOP("DataNames", "Steelpan"),
    "clap": QT_TRANSLATE_NOOP("DataNames", "Clap"),
    "side-stick": QT_TRANSLATE_NOOP("DataNames", "Rim"),
    "snare": QT_TRANSLATE_NOOP("DataNames", "Snare"),
    "timbales": QT_TRANSLATE_NOOP("DataNames", "Timbales"),
    "bongos": QT_TRANSLATE_NOOP("DataNames", "Bongos"),
    "congas": QT_TRANSLATE_NOOP("DataNames", "Congas"),
    "hand-drum": QT_TRANSLATE_NOOP("DataNames", "Hand drum"),
    "cajon": QT_TRANSLATE_NOOP("DataNames", "Cajon"),
    "toms": QT_TRANSLATE_NOOP("DataNames", "Toms"),
    "timpani": QT_TRANSLATE_NOOP("DataNames", "Timpani"),
    "gong": QT_TRANSLATE_NOOP("DataNames", "Gong"),
    "kick": QT_TRANSLATE_NOOP("DataNames", "Bass drum"),
    "shakers": QT_TRANSLATE_NOOP("DataNames", "Shakers or tambourine"),
    "claves-wood-block": QT_TRANSLATE_NOOP("DataNames", "Claves or wood block"),
    "cowbell-agogo": QT_TRANSLATE_NOOP("DataNames", "Cowbell or agogo"),
    "hand-drums": QT_TRANSLATE_NOOP("DataNames", "Hand drums"),
    "kick-low-tom": QT_TRANSLATE_NOOP("DataNames", "Bass drum or low tom"),
}
UNKNOWN_PERCUSSION_LANE = QT_TRANSLATE_NOOP("DataNames", "Percussion {number}")


# The rows of the percussion viewer in instrument mode: a stroke of an instrument. "{name}" is the instrument's name.
PERCUSSION_ARTICULATIONS = {
    "bell": QT_TRANSLATE_NOOP("DataNames", "bell"),
    "closed": QT_TRANSLATE_NOOP("DataNames", "closed"),
    "long": QT_TRANSLATE_NOOP("DataNames", "long"),
    "muted": QT_TRANSLATE_NOOP("DataNames", "muted"),
    "open": QT_TRANSLATE_NOOP("DataNames", "open"),
    "pedal": QT_TRANSLATE_NOOP("DataNames", "pedal"),
    "short": QT_TRANSLATE_NOOP("DataNames", "short"),
}
STROKE_WITH_DRUM = QT_TRANSLATE_NOOP("DataNames", "{name} {number}")
STROKE_WITH_ARTICULATION = QT_TRANSLATE_NOOP("DataNames", "{name}, {articulation}")
STROKE_WITH_DRUM_AND_ARTICULATION = QT_TRANSLATE_NOOP("DataNames", "{name} {number}, {articulation}")


def _translate(source: str) -> str:
    return QCoreApplication.translate(CONTEXT, source)


def instrument_name(instrument_id: str, stored_name: str = "") -> str:
    """The name of a catalog sheet in the current language; the stored one (or the id) if the id has no name."""
    source = INSTRUMENT_NAMES.get(instrument_id)
    return _translate(source) if source else stored_name or instrument_id


def percussion_lane_text(lane_id: str, stored_name: str, number: int) -> str:
    """The name of a percussion instrument in the current language: "Percussion 3" for an unnamed one (`number`)."""
    if lane_id.startswith(UNKNOWN_LANE_PREFIX):
        return _translate(UNKNOWN_PERCUSSION_LANE).format(number=number)
    source = PERCUSSION_LANE_NAMES.get(lane_id)
    return _translate(source) if source else stored_name


def percussion_lane_name(lane: PercussionLane | PercussionStroke) -> str:
    """The name of a lane of the percussion viewer in the current language: "Percussion 3" for an unnamed one, and,
    for a stroke (instrument mode), the instrument with its drum and articulation: "Congas 1, muted"."""
    if isinstance(lane, PercussionStroke):
        return percussion_stroke_name(lane)
    return percussion_lane_text(lane.id, lane.name, lane.number)


def percussion_stroke_name(stroke: PercussionStroke) -> str:
    """The row of a stroke in the current language."""
    name = percussion_lane_name(PercussionLane(stroke.lane_id, stroke.name, stroke.kit_lane))
    articulation = PERCUSSION_ARTICULATIONS.get(stroke.articulation)
    if stroke.drum and articulation:
        return _translate(STROKE_WITH_DRUM_AND_ARTICULATION).format(
            name=name, number=stroke.drum, articulation=_translate(articulation))
    if stroke.drum:
        return _translate(STROKE_WITH_DRUM).format(name=name, number=stroke.drum)
    if articulation:
        return _translate(STROKE_WITH_ARTICULATION).format(name=name, articulation=_translate(articulation))
    return name


def head_name(head: str, stored_name: str = "") -> str:
    """The name of a curation model head in the current language."""
    source = HEAD_NAMES.get(head)
    return _translate(source) if source else stored_name or head


# Separated track (stems.json) -> English name, context "Tracks": the single table of the tracks' names, used by every
# selector (mixer, Play along, Part menu, multitrack, Export audio and MIDI, job labels).
TRACK_CONTEXT = "Tracks"
# The English names of the tracks come from the track tree (`STEM_NAMES`, `DRUM_PIECE_NAMES`, and the percussion
# verdict's name). These markers exist only so that update-translations extracts them: test_track_names checks they
# are exactly the tree's names.
TRACK_NAME_STRINGS = (
    QT_TRANSLATE_NOOP("Tracks", "Vocals"),
    QT_TRANSLATE_NOOP("Tracks", "Lead vocals"),
    QT_TRANSLATE_NOOP("Tracks", "Backing vocals"),
    QT_TRANSLATE_NOOP("Tracks", "Drums"),
    QT_TRANSLATE_NOOP("Tracks", "Kick"),
    QT_TRANSLATE_NOOP("Tracks", "Snare"),
    QT_TRANSLATE_NOOP("Tracks", "Toms"),
    QT_TRANSLATE_NOOP("Tracks", "Hi-hat"),
    QT_TRANSLATE_NOOP("Tracks", "Ride cymbal"),
    QT_TRANSLATE_NOOP("Tracks", "Crash cymbal"),
    QT_TRANSLATE_NOOP("Tracks", "Bass"),
    QT_TRANSLATE_NOOP("Tracks", "Guitar"),
    QT_TRANSLATE_NOOP("Tracks", "Piano"),
    QT_TRANSLATE_NOOP("Tracks", "Percussion"),
)
TRACK_NAMES = {**STEM_NAMES, **DRUM_PIECE_NAMES, PERCUSSION_NAME_KEY: GROUP_KIND_NAMES[PERCUSSION_NAME_KEY]}
# What the separation's `other` stem holds beyond the instruments named from it: not a track, so it only appears in
# sentences ("Sounds inside the background mix"), and when it holds no instrument at all it is one track of this name.
BACKGROUND_MIX_NAME = QT_TRANSLATE_NOOP("DataNames", "the background mix")
UNIDENTIFIED_NAME = QT_TRANSLATE_NOOP("DataNames", "Unidentified instruments")
# A DrumSep track of percussion drums that no instrument names, alone or numbered among several.
UNIDENTIFIED_PERCUSSION = QT_TRANSLATE_NOOP("DataNames", "Unidentified percussion")
UNIDENTIFIED_PERCUSSION_NUMBERED = QT_TRANSLATE_NOOP("DataNames", "Unidentified percussion {number}")
# A DrumSep track of percussion drums named after 2 instruments: "Cowbell or agogo and Snare".
PERCUSSION_PAIR = QT_TRANSLATE_NOOP("DataNames", "{first} and {second}")
# The languages whose names keep their capital in the middle of a sentence: English writes names in title case and
# German capitalizes every noun. In the rest the second name of a pair reads in sentence case ("Claves y cencerro").
CAPITALIZED_NAME_LANGUAGES = frozenset({"en", "de"})


def track_name(track: str) -> str:
    """The name of a track in the current language: a separated track of stems.json, a curated unit of Other by its
    key ("other/saxophone", the name of its head), a model head or a catalog sheet. Never the raw identifier: with no
    known name, the id with spaces and the first letter capitalized."""
    if track in TRACK_NAMES:
        return QCoreApplication.translate(TRACK_CONTEXT, TRACK_NAMES[track])
    if track == OTHERS_STEM:
        return _translate(BACKGROUND_MIX_NAME)
    stem, separator, head = track.partition(UNIT_SEPARATOR)
    if separator and stem == OTHERS_STEM:
        return track_name(head)
    if track in HEAD_NAMES:
        return head_name(track)
    if track in INSTRUMENT_NAMES:
        return instrument_name(track)
    return track.replace("_", " ").capitalize()


NOTE_SOURCE_NAMES = {
    "piano-stem": QT_TRANSLATE_NOOP("DataNames", "Separated piano"),
    "notation": QT_TRANSLATE_NOOP("DataNames", "Score (notation)"),
    "omr": QT_TRANSLATE_NOOP("DataNames", "Score (OMR)"),
    "midi": QT_TRANSLATE_NOOP("DataNames", "MIDI file"),
}


def note_source_name(source: str) -> str:
    """The name of a note source (separated piano, score, MIDI) in the current language; a separated track
    uses the name from `track_name`. Never the raw identifier."""
    if source in NOTE_SOURCE_NAMES:
        return _translate(NOTE_SOURCE_NAMES[source])
    return track_name(source)


def tuning_name(stored_name: str) -> str:
    source = TUNING_NAMES.get(stored_name)
    return _translate(source) if source else stored_name


def candidate_name(stored_name: str) -> str:
    """The name of a curation question candidate (a catalog sheet, almost always)."""
    instrument_id = instrument_for_name(stored_name)
    if instrument_id is not None:
        return instrument_name(instrument_id, stored_name)
    head = next((key for key, entry in TAXONOMY.items() if entry.name == stored_name), None)
    if head is not None:
        return head_name(head, stored_name)
    source = EXTRA_CANDIDATE_NAMES.get(stored_name)
    return _translate(source) if source else stored_name


def unit_name(unit: CuratedUnit) -> str:
    """The name of a curated track in the current language: that of its head, of the doubt or of the answer the person
    gave (a catalog sheet or a name of their own), the same `track_label` gives its node (`track_tree.unit_name`)."""
    return name_text(tree_unit_name(unit))


def stored_unit_name(head: str, name: str) -> str:
    """`unit_name` from the two stored fields of a unit (its head and its name), for what only carries those."""
    if name == DRUMS_DOUBT_NAME:
        return _translate(DRUMS_DOUBT_LABEL)
    ambiguity = AMBIGUOUS.get(head)
    if ambiguity is not None and name == ambiguity["name"]:
        return _translate(DOUBT_NAMES[head])
    entry = TAXONOMY.get(head)
    if entry is not None and name == entry.name:
        return head_name(head, name)
    if entry is not None and name == f"{entry.name} (doubtful)":
        return _translate(DOUBTFUL_NAME).format(name=head_name(head))
    return candidate_name(name)


def name_text(name: NodeName) -> str:
    """A node's name (`track_tree.name_of`) in the current language: the one place that turns the tree's names into
    text. `track_visuals.track_label` is its entry for the interface."""
    kind = name.kind
    if kind == NameKind.STEM or kind == NameKind.DRUM_PIECE:
        return track_name(name.key)
    if kind == NameKind.HEAD:
        return stored_unit_name(name.key, name.text)
    if kind == NameKind.CATALOG:
        return instrument_name(name.key, name.text)
    if kind == NameKind.ANSWER:
        return candidate_name(name.text)
    if kind == NameKind.LINE:
        section = name_text(name.section) if name.section is not None else name.text
        return f"{section} {name.number}"
    if kind == NameKind.PERCUSSION_LANE:
        return percussion_lane_text(name.key, name.text, name.number)
    if kind == NameKind.PERCUSSION_PAIR:
        first, second = (name_text(part) for part in name.parts)
        return _translate(PERCUSSION_PAIR).format(first=first, second=second_in_pair(second))
    if kind == NameKind.UNIDENTIFIED_PERCUSSION:
        if name.number:
            return _translate(UNIDENTIFIED_PERCUSSION_NUMBERED).format(number=name.number)
        return _translate(UNIDENTIFIED_PERCUSSION)
    if kind == NameKind.GROUP_KIND:
        return group_kind_text(name.key)
    if kind == NameKind.TYPED:
        return name.text
    return _translate(UNIDENTIFIED_NAME)


def second_in_pair(name: str) -> str:
    """The name that follows the other in a pair, written for the current language: with its first letter lowercased
    in the languages that do not capitalize names inside a sentence. A name whose second letter is also a capital
    (an acronym) stays as it is."""
    if i18n.installed_language in CAPITALIZED_NAME_LANGUAGES:
        return name
    if len(name) > 1 and name[1].isupper():
        return name
    return name[:1].lower() + name[1:]


def group_kind_text(key: str) -> str:
    """The name the drums verdict gives its node: drum kit, percussion, or the doubtful one."""
    if key == DRUM_KIT_NAME_KEY:
        return instrument_name("drum-kit")
    if key == PERCUSSION_NAME_KEY:
        return head_name("percussion")
    if key == DRUMS_DOUBTFUL_NAME_KEY:
        return _translate(DRUMS_DOUBT_LABEL)
    raise ValueError(f"unknown group kind name {key!r}")


def unit_question(unit: CuratedUnit) -> str:
    """The question of a doubtful track in the current language, built from the question's data and the translated
    names of its heads; a stored sentence that was not recognized is shown as is."""
    question = unit.question
    if question is None:
        return ""
    if question.kind == QUESTION_TEXT:
        return question.text
    if question.kind == QUESTION_DRUMS_KIND:
        return _translate(DRUMS_QUESTION)
    if question.kind == QUESTION_STEM_HEARD_KIND:
        return _translate(STEM_HEARD_QUESTION).format(heard=head_name(question.mixed_with[0]).lower(),
                                                      name=head_name(question.head).lower())
    if question.kind == QUESTION_AMBIGUOUS:
        text = _translate(DOUBT_QUESTIONS[question.head])
    elif question.kind == QUESTION_UNHEARD:
        text = _translate(UNHEARD_QUESTION).format(name=head_name(question.head).lower())
    else:
        text = _translate(INDISTINGUISHABLE_QUESTION).format(name=head_name(question.head).lower())
    if question.mixed_with:
        names = ", ".join(head_name(head) for head in question.mixed_with)
        text += " " + _translate(MIXED_HEADS_SENTENCE).format(names=names)
    return text


def discarded_name(head: DiscardedHead | FoldedHead) -> str:
    """The name of a discarded or folded head: the head is what follows "/" in its key ("other/violin")."""
    return head_name(head.key.split("/", 1)[-1], head.name)


# Labels and doubts of the wind fingering tables (src/zapada/instruments/data/fingerings), stored in English.
FINGERING_TEXTS = (
    QT_TRANSLATE_NOOP("DataNames", "E with the right little finger"),
    QT_TRANSLATE_NOOP("DataNames", "F with the left little finger"),
    QT_TRANSLATE_NOOP("DataNames", "Forked Eb"),
    QT_TRANSLATE_NOOP("DataNames", "Throat Bb with side keys"),
    QT_TRANSLATE_NOOP("DataNames", "Bb one and one"),
    QT_TRANSLATE_NOOP("DataNames", "Lever Bb"),
    QT_TRANSLATE_NOOP("DataNames", "Left Eb"),
    QT_TRANSLATE_NOOP("DataNames", "Forked F"),
    QT_TRANSLATE_NOOP("DataNames", "Left F"),
    QT_TRANSLATE_NOOP("DataNames", "Side Bb"),
    QT_TRANSLATE_NOOP("DataNames", "Side C"),
    QT_TRANSLATE_NOOP("DataNames", "The low Eb key is played with the right thumb or with a little "
                      "finger, depending on the model."),
    QT_TRANSLATE_NOOP("DataNames", "Which low left-thumb keys are held together depends on the bassoon."),
    QT_TRANSLATE_NOOP("DataNames", "Which finger plays the C# key is still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "Which finger plays the Eb key is still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "The key and the fingers are still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "Left hand open and right hand covered, still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "The high A key is pressed at the attack; still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "Whether a key is added at the attack is still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "The key at the attack is still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "Still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "Not every Boehm clarinet has the F/C key for the left little finger."),
    QT_TRANSLATE_NOOP("DataNames", "Forked with the right middle finger; some tables give a side key."),
    QT_TRANSLATE_NOOP("DataNames", "The C#/G# key sits in a different place depending on the model."),
    QT_TRANSLATE_NOOP("DataNames", "Which side keys are added depends on the school."),
    QT_TRANSLATE_NOOP("DataNames", "Some tables give another left-hand combination."),
    QT_TRANSLATE_NOOP("DataNames", "The little finger goes to low C or to C# depending on the flute."),
    QT_TRANSLATE_NOOP("DataNames", "Fingering at the top of the range, still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "Forked F: with an F resonance key the right Eb key is not needed."),
    QT_TRANSLATE_NOOP("DataNames", "Left F: which right-hand fingers go down is still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "Whether it takes the right ring finger or the right middle finger is "
                      "still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "Some oboes have their own Bb key; the usual fingering is still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "Which left-hand fingers go down is still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "Still to be confirmed; several oboes add resonance keys."),
    QT_TRANSLATE_NOOP("DataNames", "Piccolo B6: without a C foot the little finger stays on Eb; the high "
                      "fingerings change between models."),
    QT_TRANSLATE_NOOP("DataNames", "It is also played forked (left thumb, middle and ring fingers)."),
    QT_TRANSLATE_NOOP("DataNames", "Many quena players use the G4 fingering and blow harder."),
    QT_TRANSLATE_NOOP("DataNames", "High register (fourth harmonic of G4), still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "High register (fourth harmonic of G#4), still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "High register (fourth harmonic of A4), still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "Some tables add the right index and middle fingers to tune it."),
    QT_TRANSLATE_NOOP("DataNames", "Whether the right little finger is added is still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "High forked fingering, still to be confirmed."),
    QT_TRANSLATE_NOOP("DataNames", "Some models also need the side E key; many sopranos have no high F# key."),
)


def fingering_text(stored_text: str) -> str:
    """A label or a doubt of a fingering table in the current language; a text not in FINGERING_TEXTS stays as is."""
    return _translate(stored_text) if stored_text in FINGERING_TEXTS else stored_text
