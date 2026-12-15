"""Phrase banks of the instrument sound sources, for scripts/train-track-classifier.py and
scripts/evaluate-track-classifier.py.

A bank is a list of phrases of a source (a few seconds of one instrument playing, mono at the classifier's rate,
`zapada.separation.track_classifier.SAMPLE_RATE`) with their label: a head of the taxonomy (an instrument, or a family
for an ensemble: a string section is `bowed_strings`, a brass section `brass`, a recorder `woodwind`) or a sound the
classifier must not name (NOT_NAMED: voices, drums, mallets, plucked strings it has no class for).

Each source has a role, like the percussion ones (scripts/percussion_sources.py, whose `Source`, `Bank` and renderer
these reuse): TRAIN sources teach the classifier, and only sources whose license lets the trained weights be
GPL-3.0-or-later train (CC0, CC-BY-4.0, MIT, GPL-2.0-or-later, and our own synthesis); HELD_OUT ones are never trained
on, only measured. A TRAIN source is built twice: its training bank and a validation bank (other phrases, or other
recordings where the source has them: TinySOL's fold 0, GuitarSet's player 05, vocadito's last 8 tracks), on which
the thresholds are set.

Rendered sources (General MIDI soundfonts through FluidSynth, SFZ libraries through sfizz) play random phrases
(`phrase_notes`): melodies, chords, arpeggios, strums, bass lines or pads, in the range of each instrument.

Banks are cached as `<cache>/bank-<source>.npz` and `<cache>/bank-<source>-validation.npz`.
"""
from __future__ import annotations

import csv
import os
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import signal

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import librosa
from percussion_sources import Bank, Source, render_events

from zapada.separation.track_classifier import SAMPLE_RATE

TRAIN = "train"
HELD_OUT = "held-out"
NOT_NAMED = "not-named"
PHRASE_SECONDS = 6.0
# Rendered phrases start this far apart, so each one's release dies before the next.
PHRASE_SPACING = 8.0
PHRASES = 16
VALIDATION_PHRASES = 4
SILENT_DB = -50.0

SOUNDS = Path.home() / "infra" / "models"
DATASETS = Path(os.environ.get("ZAPADA_TRACK_DATASETS", Path.home() / "scratch" / "zapada-dev" / "datasets"))
DOWNLOADS = Path(os.environ.get("ZAPADA_TRACK_DOWNLOADS",
                                Path.home() / "scratch" / "zapada-dev" / "n-track-names-classifier-tmp" / "downloads"))
PERCUSSION_BANKS = Path(os.environ.get("ZAPADA_PERCUSSION_BANKS",
                                       Path.home() / "scratch" / "zapada-dev" / "n-percussion-tmp" / "banks"))
VSCO2 = SOUNDS / "orchestra" / "vsco2-ce"
VCSL = SOUNDS / "orchestra" / "vcsl"

# Playing styles of the phrases.
MELODY, CHORDS, ARPEGGIO, STRUM, BASS_LINE, PAD = "melody", "chords", "arpeggio", "strum", "bass", "pad"


@dataclass(frozen=True)
class Voice:
    """How a label is played: its range (sounding MIDI notes) and its styles."""

    low: int
    high: int
    styles: tuple[str, ...]


KEYS_STYLES = (MELODY, CHORDS, ARPEGGIO, CHORDS)
VOICES = {
    "piano": Voice(28, 100, KEYS_STYLES), "digital-piano": Voice(36, 91, KEYS_STYLES),
    "harpsichord": Voice(36, 89, (MELODY, ARPEGGIO, CHORDS)), "organ": Voice(36, 91, (CHORDS, PAD, MELODY)),
    "keys": Voice(36, 91, KEYS_STYLES), "synth": Voice(36, 96, (MELODY, PAD, ARPEGGIO, BASS_LINE)),
    "accordion": Voice(48, 84, (MELODY, CHORDS, MELODY)), "harmonica": Voice(60, 89, (MELODY, MELODY, CHORDS)),
    "acoustic-guitar": Voice(40, 81, (STRUM, ARPEGGIO, MELODY)),
    "electric-guitar": Voice(40, 88, (STRUM, MELODY, ARPEGGIO, MELODY)), "bass": Voice(28, 60, (BASS_LINE,)),
    "double-bass": Voice(28, 60, (BASS_LINE, MELODY)), "harp": Voice(28, 100, (ARPEGGIO, MELODY, CHORDS)),
    "violin": Voice(55, 96, (MELODY,)), "viola": Voice(48, 81, (MELODY,)), "cello": Voice(36, 72, (MELODY,)),
    "bowed_strings": Voice(36, 91, (PAD, CHORDS, MELODY)), "flute": Voice(60, 96, (MELODY,)),
    "clarinet": Voice(50, 86, (MELODY,)), "oboe": Voice(58, 89, (MELODY,)), "bassoon": Voice(34, 70, (MELODY,)),
    "saxophone": Voice(44, 80, (MELODY,)), "woodwind": Voice(60, 93, (MELODY,)), "trumpet": Voice(54, 82, (MELODY,)),
    "trombone": Voice(40, 70, (MELODY,)), "french-horn": Voice(41, 74, (MELODY,)), "tuba": Voice(28, 55, (MELODY,)),
    "brass": Voice(40, 80, (CHORDS, MELODY)), NOT_NAMED: Voice(48, 84, (MELODY, ARPEGGIO)),
}

# General MIDI program -> (label, its own range if it is not the label's).
GM_PROGRAMS: dict[int, tuple[str, tuple[int, int] | None]] = {
    0: ("piano", None), 1: ("piano", None), 2: ("piano", None), 3: ("piano", None), 4: ("digital-piano", None),
    5: ("digital-piano", None), 6: ("harpsichord", None), 7: ("keys", None),
    8: (NOT_NAMED, (60, 96)), 9: (NOT_NAMED, (72, 96)), 11: (NOT_NAMED, (53, 89)), 12: (NOT_NAMED, (48, 96)),
    13: (NOT_NAMED, (65, 96)), 15: (NOT_NAMED, (48, 84)),
    16: ("organ", None), 17: ("organ", None), 18: ("organ", None), 19: ("organ", None), 20: ("organ", None),
    21: ("accordion", None), 22: ("harmonica", None), 23: ("accordion", None),
    24: ("acoustic-guitar", None), 25: ("acoustic-guitar", None), 26: ("electric-guitar", None),
    27: ("electric-guitar", None), 28: ("electric-guitar", None), 29: ("electric-guitar", None),
    30: ("electric-guitar", None), 32: ("double-bass", None), 33: ("bass", None), 34: ("bass", None),
    35: ("bass", None), 36: ("bass", None), 37: ("bass", None), 38: ("synth", (28, 55)), 39: ("synth", (28, 55)),
    40: ("violin", None), 41: ("viola", None), 42: ("cello", None), 43: ("double-bass", None),
    44: ("bowed_strings", None), 45: ("bowed_strings", None), 46: ("harp", None), 48: ("bowed_strings", None),
    49: ("bowed_strings", None), 50: ("synth", None), 51: ("synth", None), 52: (NOT_NAMED, (48, 79)),
    53: (NOT_NAMED, (48, 79)), 54: (NOT_NAMED, (48, 79)),
    56: ("trumpet", None), 57: ("trombone", None), 58: ("tuba", None), 59: ("trumpet", None),
    60: ("french-horn", None), 61: ("brass", None), 62: ("synth", None), 63: ("synth", None),
    64: ("saxophone", (56, 87)), 65: ("saxophone", (49, 80)), 66: ("saxophone", (44, 75)),
    67: ("saxophone", (36, 68)), 68: ("oboe", None), 69: ("oboe", (52, 81)), 70: ("bassoon", None),
    71: ("clarinet", None), 72: ("flute", (74, 102)), 73: ("flute", None), 74: ("woodwind", None),
    75: ("woodwind", None), 80: ("synth", None), 81: ("synth", None), 82: ("synth", None), 83: ("synth", None),
    84: ("synth", None), 85: ("synth", None), 86: ("synth", None), 87: ("synth", None), 88: ("synth", None),
    89: ("synth", None), 90: ("synth", None), 91: ("synth", None), 92: ("synth", None), 93: ("synth", None),
    94: ("synth", None), 95: ("synth", None), 104: (NOT_NAMED, (48, 84)), 105: (NOT_NAMED, (48, 84)),
    106: (NOT_NAMED, (48, 84)), 107: (NOT_NAMED, (48, 84)), 108: (NOT_NAMED, (60, 84)), 110: ("violin", None),
    114: (NOT_NAMED, (60, 84)),
}

# SFZ instruments: (path, label, its own range or None). Keyswitch, effect and roll programs are left out.
VSCO2_PROGRAMS = (
    ("BassoonSus.sfz", "bassoon"), ("BassoonStac.sfz", "bassoon"), ("BassoonVib.sfz", "bassoon"),
    ("CelloEnsSusVib.sfz", "bowed_strings"), ("CelloEnsPizz.sfz", "bowed_strings"),
    ("ClarinetSus.sfz", "clarinet"), ("ClarinetStac.sfz", "clarinet"),
    ("ContrabassSusVB.sfz", "double-bass"), ("ContrabassPizz.sfz", "double-bass"),
    ("ContrabassSpic.sfz", "double-bass"),
    ("FHornSus.sfz", "french-horn"), ("FHornStac.sfz", "french-horn"), ("FHornMute.sfz", "french-horn"),
    ("FluteSusVib.sfz", "flute"), ("FluteSusNV.sfz", "flute"), ("FluteStac.sfz", "flute"), ("FluteExpVib.sfz", "flute"),
    ("PiccoloSus.sfz", "flute"), ("Harp.sfz", "harp"), ("Marimba.sfz", NOT_NAMED), ("Xylophone.sfz", NOT_NAMED),
    ("Glockenspiel.sfz", NOT_NAMED), ("OboeSusVib.sfz", "oboe"), ("OboeSusNV.sfz", "oboe"), ("OboeStac.sfz", "oboe"),
    ("OrganLoud.sfz", "organ"), ("OrganQuiet.sfz", "organ"),
    ("SViolinVib.sfz", "violin"), ("SViolinSpic.sfz", "violin"), ("SViolinPizz.sfz", "violin"),
    ("SViolinTrem.sfz", "violin"), ("TromboneSus.sfz", "trombone"), ("TromboneStac.sfz", "trombone"),
    ("TromboneVib.sfz", "trombone"), ("TrumpetSus.sfz", "trumpet"), ("TrumpetSusVib.sfz", "trumpet"),
    ("TrumpetStac.sfz", "trumpet"), ("TrumpetHarmonMuteSus.sfz", "trumpet"), ("TrumpetStraightMuteSus.sfz", "trumpet"),
    ("TubaSus.sfz", "tuba"), ("TubaStac.sfz", "tuba"), ("UprightPiano.sfz", "piano"), ("VSUpright1.sfz", "piano"),
    ("ViolaEnsSusVib.sfz", "bowed_strings"), ("ViolinEnsSusVib.sfz", "bowed_strings"),
    ("ViolinEnsPizz.sfz", "bowed_strings"), ("ViolinEnsTrem.sfz", "bowed_strings"),
)
VCSL_PROGRAMS = (
    ("Aerophones/Edge-blown Aerophones/Pipe Organ - Loud.sfz", "organ"),
    ("Aerophones/Edge-blown Aerophones/Pipe Organ - Quiet.sfz", "organ"),
    ("Aerophones/Edge-blown Aerophones/Renaissance Organ - Full.sfz", "organ"),
    ("Aerophones/Edge-blown Aerophones/Renaissance Organ - 8'.sfz", "organ"),
    ("Aerophones/Edge-blown Aerophones/Baroque Alto Recorder - Sustain.sfz", "woodwind"),
    ("Aerophones/Edge-blown Aerophones/Baroque Tenor Recorder - SusVib.sfz", "woodwind"),
    ("Aerophones/Edge-blown Aerophones/Baroque Soprano Recorder - Sustain.sfz", "woodwind"),
    ("Aerophones/Free Aerophones/Harmonica-Hohner-Special20-C - Normal.sfz", "harmonica"),
    ("Aerophones/Free Aerophones/Harmonica-Hohner-Special20-F - Vib.sfz", "harmonica"),
    ("Aerophones/Free Aerophones/Harmonica-Hohner-Super64 - Normal.sfz", "harmonica"),
    ("Aerophones/Reed Aerophones/Tenor Saxophone - Vibrato.sfz", "saxophone"),
    ("Aerophones/Reed Aerophones/Tenor Saxophone - Non-Vibrato.sfz", "saxophone"),
    ("Aerophones/Reed Aerophones/Tenor Saxophone - Staccato.sfz", "saxophone"),
    ("Aerophones/Reed Aerophones/Saxello - Vibrato.sfz", "saxophone"),
    ("Aerophones/Reed Aerophones/Saxello - Non-Vibrato.sfz", "saxophone"),
    ("Chordophones/Zithers/Grand Piano, Kawai.sfz", "piano"),
    ("Chordophones/Zithers/Grand Piano, Steinway B.sfz", "piano"),
    ("Chordophones/Zithers/Upright Piano, Knight.sfz", "piano"),
    ("Chordophones/Zithers/Upright Piano, Yamaha.sfz", "piano"),
    ("Chordophones/Zithers/Harpsichord, English - Normal.sfz", "harpsichord"),
    ("Chordophones/Zithers/Harpsichord, Flemish - Full.sfz", "harpsichord"),
    ("Chordophones/Zithers/Harpsichord, French.sfz", "harpsichord"),
    ("Chordophones/Zithers/Harpsichord, Italian.sfz", "harpsichord"),
    ("Chordophones/Zithers/Dan Tranh - Normal.sfz", NOT_NAMED),
    ("Chordophones/Composite Chordophones/Concert Harp.sfz", "harp"),
    ("Chordophones/Composite Chordophones/Folk Harp.sfz", "harp"),
    ("Electrophones/TX81Z - FM Piano.sfz", "digital-piano"), ("Electrophones/TX81Z - Piano 1.sfz", "digital-piano"),
    ("Electrophones/TX81Z - Clavisynth.sfz", "synth"),
)
MTG_SAX = SOUNDS / "winds" / "mtg-solosax" / "MTG Solo Saxophones"
KARORYFER_PROGRAMS = (
    (MTG_SAX / "MTG Alto Sax.sfz", "saxophone", (49, 80)), (MTG_SAX / "MTG Tenor Sax.sfz", "saxophone", (44, 75)),
    (MTG_SAX / "MTG Soprano Sax.sfz", "saxophone", (56, 87)), (MTG_SAX / "MTG Baritone Sax.sfz", "saxophone", (36, 68)),
    (SOUNDS / "bass" / "black-and-blue-basses" / "Programs" / "03-babyblue_all.sfz", "bass", None),
    (SOUNDS / "bass" / "black-and-blue-basses" / "Programs" / "05-darkblack_pluck.sfz", "bass", None),
    (SOUNDS / "bass" / "black-and-blue-basses" / "Programs" / "09-darkblack_stac.sfz", "bass", None),
    (SOUNDS / "guitar" / "black-and-green-guitars" / "Programs" / "04-green_twang.sfz", "electric-guitar", None),
    (SOUNDS / "guitar" / "black-and-green-guitars" / "Programs" / "07-black_twang.sfz", "electric-guitar", None),
    (SOUNDS / "guitar" / "black-and-green-guitars" / "Programs" / "10-combo_twang.sfz", "electric-guitar", None),
    (SOUNDS / "guitar" / "shinyguitar" / "Programs" / "acoustic.sfz", "acoustic-guitar", None),
    (SOUNDS / "guitar" / "shinyguitar" / "Programs" / "electric_one.sfz", "electric-guitar", None),
    (SOUNDS / "strings" / "bigcat-cello" / "Programs" / "01- Bowed (velocity layer).sfz", "cello", None),
    (SOUNDS / "strings" / "bigcat-cello" / "Programs" / "03- Plucked.sfz", "cello", None),
    (SOUNDS / "strings" / "dsmolken-double-bass" / "d_smolken_rubner_bass_arco.sfz", "double-bass", None),
    (SOUNDS / "strings" / "dsmolken-double-bass" / "d_smolken_rubner_bass_pizz.sfz", "double-bass", None),
    (SOUNDS / "synth" / "caveman-cosmonaut" / "Programs" / "main.sfz", "synth", None),
)
GOOD_SOUNDS_LABELS = {"flute": "flute", "piccolo": "flute", "clarinet": "clarinet", "oboe": "oboe",
                      "trumpet": "trumpet",
                      "violin": "violin", "cello": "cello", "sax_alto": "saxophone", "sax_tenor": "saxophone",
                      "sax_soprano": "saxophone", "sax_baritone": "saxophone"}
TINYSOL_LABELS = {"Accordion": "accordion", "Sax_Alto": "saxophone", "Bass_Tuba": "tuba", "Bassoon": "bassoon",
                  "Clarinet_Bb": "clarinet", "Contrabass": "double-bass", "Flute": "flute", "Horn": "french-horn",
                  "Oboe": "oboe", "Trombone": "trombone", "Trumpet_C": "trumpet", "Viola": "viola", "Violin": "violin",
                  "Violoncello": "cello"}

SOURCES = (
    Source("fluidr3", "soundfont", Path("/usr/share/sounds/sf2/FluidR3_GM.sf2"), "MIT", TRAIN),
    Source("musescore-general", "soundfont", Path("/usr/share/sounds/sf3/MuseScore_General.sf3"), "MIT", TRAIN),
    Source("vsco2", "vsco2", VSCO2, "CC0-1.0", TRAIN),
    Source("vcsl", "vcsl", VCSL, "CC0-1.0", TRAIN),
    Source("sfz-libraries", "sfz-libraries", SOUNDS, "CC0-1.0 and CC-BY-4.0 (MTG SoloSax)", TRAIN),
    Source("tinysol", "tinysol", DOWNLOADS / "tinysol", "CC-BY-4.0", TRAIN),
    Source("good-sounds", "good-sounds", DOWNLOADS / "good-sounds", "CC-BY-4.0", TRAIN),
    Source("expressive-violin", "expressive-violin", DOWNLOADS / "expressive-violin", "CC-BY-4.0", TRAIN),
    Source("guitarset", "guitarset", DOWNLOADS / "guitarset" / "audio", "CC-BY-4.0", TRAIN),
    Source("guitar-techs", "guitar-techs", DATASETS / "guitar-techs" / "extracted", "CC-BY-4.0", TRAIN),
    Source("vocadito", "vocadito", DATASETS / "vocadito" / "Audio", "CC-BY-4.0", TRAIN),
    Source("synthesis", "synthesis", Path("."), "GPL-3.0-or-later (ours)", TRAIN),
    Source("drums", "drums", PERCUSSION_BANKS, "the TRAIN sources of scripts/percussion_sources.py", TRAIN),
    Source("generaluser-gs", "soundfont", SOUNDS / "gm" / "generaluser-gs" / "GeneralUser-GS.sf2",
           "GeneralUser GS v2.0", HELD_OUT),
    Source("timgm6mb", "soundfont", Path("/usr/share/sounds/sf2/TimGM6mb.sf2"), "GPL-2.0-only", HELD_OUT),
    Source("guitar-techs-music", "guitar-techs-music", DATASETS / "guitar-techs" / "extracted", "CC-BY-4.0", HELD_OUT),
    Source("drums-held-out", "drums", PERCUSSION_BANKS, "the HELD_OUT sources of scripts/percussion_sources.py",
           HELD_OUT),
    Source("salamander", "salamander", SOUNDS / "piano" / "salamander-grand-piano-v3" / "SalamanderGrandPianoV3.sfz",
           "CC-BY-3.0", HELD_OUT),
)
SOURCES_BY_NAME = {source.name: source for source in SOURCES}


# ---------------------------------------------------------------- phrases

def phrase_notes(rng: np.random.Generator, style: str, low: int, high: int,
                 seconds: float = PHRASE_SECONDS) -> list[tuple[int, float, float, int]]:
    """A random phrase: (pitch, start, end, velocity) of each note, within `seconds`, in a major or minor scale."""
    tonic = int(rng.integers(0, 12))
    steps = (0, 2, 4, 5, 7, 9, 11) if rng.random() < 0.6 else (0, 2, 3, 5, 7, 8, 10)
    scale = [pitch for pitch in range(low, high + 1) if (pitch - tonic) % 12 in steps]
    beat = rng.uniform(0.3, 0.75)
    velocity = int(rng.integers(50, 115))
    notes: list[tuple[int, float, float, int]] = []
    time = rng.uniform(0, 0.2)

    def add(pitch: int, start: float, length: float, accent: int = 0) -> None:
        if start < seconds and low <= pitch <= high:
            end = min(seconds, start + length)
            notes.append((pitch, start, end, int(np.clip(velocity + accent + rng.integers(-12, 13), 20, 127))))

    def chord_at(root_index: int) -> list[int]:
        return [scale[min(len(scale) - 1, root_index + offset)] for offset in (0, 2, 4, 6)[:int(rng.integers(3, 5))]]

    middle = len(scale) // 2
    if style in (MELODY, BASS_LINE):
        index = int(rng.integers(len(scale) // 4, max(len(scale) // 4 + 1, 3 * len(scale) // 4)))
        if style == BASS_LINE:
            index = int(rng.integers(0, max(1, len(scale) // 3)))
        lengths = (0.25, 0.5, 0.5, 1, 1, 1.5, 2) if style == MELODY else (0.5, 1, 1, 2)
        legato = rng.uniform(0.6, 1.05)
        while time < seconds:
            length = beat * float(rng.choice(lengths))
            if rng.random() < 0.12:
                time += length
                continue
            add(scale[index], time, length * legato, 10 if rng.random() < 0.2 else 0)
            time += length
            jump = int(rng.choice((-4, -2, -1, -1, 0, 1, 1, 2, 4))) if style == MELODY else int(rng.integers(-4, 5))
            index = int(np.clip(index + jump, 0, len(scale) - 1))
    elif style in (CHORDS, PAD, STRUM):
        root = int(rng.integers(max(0, middle - 6), max(1, middle)))
        length = beat * (4 if style == PAD else float(rng.choice((1, 2))))
        while time < seconds:
            spread = 0.0 if style != STRUM else rng.uniform(0.008, 0.03)
            down = rng.random() < 0.7
            pitches = chord_at(root)
            for position, pitch in enumerate(pitches if down else pitches[::-1]):
                add(pitch, time + position * spread, length * rng.uniform(0.5, 1.0) if style != PAD else length)
            if style != PAD and rng.random() < 0.5:
                add(scale[max(0, root - 7)], time, length)
            time += length
            root = int(np.clip(root + rng.choice((-3, -2, 2, 3, 4)), 0, len(scale) - 1))
    else:  # ARPEGGIO
        root = int(rng.integers(max(0, middle - 7), max(1, middle)))
        step = beat / float(rng.choice((2, 3, 4)))
        while time < seconds:
            pitches = chord_at(root)
            for pitch in pitches + pitches[1:-1][::-1]:
                add(pitch, time, step * rng.uniform(1.0, 3.0))
                time += step
            root = int(np.clip(root + rng.choice((-3, -2, 2, 3)), 0, len(scale) - 1))
    return notes


def render_phrases(source: Source, program_path: Path | None, program: int, label: str,
                   own_range: tuple[int, int] | None, count: int, seed: int, scratch: Path) -> list[np.ndarray]:
    """`count` phrases of an instrument (a General MIDI program of the source's soundfont, or an SFZ file), rendered in
    one MIDI file PHRASE_SPACING apart and cut; the silent ones are dropped."""
    import pretty_midi

    voice = VOICES[label]
    low, high = own_range or (voice.low, voice.high)
    rng = np.random.default_rng([seed, program, sum(map(ord, label)), sum(map(ord, str(program_path)))])
    midi = pretty_midi.PrettyMIDI()
    instrument = pretty_midi.Instrument(program=program)
    for index in range(count):
        style = voice.styles[int(rng.integers(len(voice.styles)))]
        for pitch, start, end, velocity in phrase_notes(rng, style, low, high):
            offset = 0.5 + index * PHRASE_SPACING
            instrument.notes.append(pretty_midi.Note(velocity=velocity, pitch=pitch, start=offset + start,
                                                     end=offset + end))
    midi.instruments.append(instrument)
    rendering = Source(source.name, "sfz" if program_path is not None else "soundfont", program_path or source.path,
                       source.license, source.role)
    with tempfile.TemporaryDirectory(dir=scratch) as folder:
        midi_path, audio_path = Path(folder) / "phrases.mid", Path(folder) / "phrases.wav"
        midi.write(str(midi_path))
        audio = librosa.resample(render_events(midi_path, audio_path, rendering), orig_sr=44100,
                                 target_sr=SAMPLE_RATE)
    phrases = []
    for index in range(count):
        first = int((0.5 + index * PHRASE_SPACING) * SAMPLE_RATE)
        phrase = audio[first:first + int((PHRASE_SECONDS + 0.5) * SAMPLE_RATE)]
        if sounds(phrase):
            phrases.append(phrase)
    return phrases


def sounds(phrase: np.ndarray) -> bool:
    """A phrase with at least 2 s above SILENT_DB under its peak (an SFZ without samples in part of the range plays
    nothing there)."""
    if not phrase.size:
        return False
    peak = float(np.abs(phrase).max())
    if peak < 1e-4:
        return False
    frames = librosa.feature.rms(y=phrase, frame_length=2048, hop_length=512)[0]
    return float((frames > peak * 10 ** (SILENT_DB / 20)).mean()) * phrase.size / SAMPLE_RATE >= 2.0


def normalized(audio: np.ndarray) -> np.ndarray:
    return (audio / (np.abs(audio).max() + 1e-9) * 0.5).astype(np.float32)


# ---------------------------------------------------------------- banks

BankPair = tuple[Bank, Bank]


def add_phrases(bank: Bank, phrases: list[np.ndarray], label: str) -> None:
    for phrase in phrases:
        bank.clips.append(normalized(phrase))
        bank.labels.append(label)


def soundfont_banks(source: Source, scratch: Path) -> BankPair:
    """Every program of GM_PROGRAMS, PHRASES phrases for training and VALIDATION_PHRASES others for validation."""
    banks = (Bank(source.name), Bank(f"{source.name}-validation"))
    for program, (label, own_range) in GM_PROGRAMS.items():
        for bank, count, seed in ((banks[0], PHRASES, 1), (banks[1], VALIDATION_PHRASES, 2)):
            add_phrases(bank, render_phrases(source, None, program, label, own_range, count, seed, scratch), label)
    return banks


def sfz_banks(source: Source, scratch: Path, programs: list[tuple[Path, str, tuple[int, int] | None]]) -> BankPair:
    banks = (Bank(source.name), Bank(f"{source.name}-validation"))
    for path, label, own_range in programs:
        for bank, count, seed in ((banks[0], PHRASES, 1), (banks[1], VALIDATION_PHRASES, 2)):
            add_phrases(bank, render_phrases(source, path, 0, label, own_range, count, seed, scratch), label)
    return banks


def vsco2_banks(source: Source, scratch: Path) -> BankPair:
    return sfz_banks(source, scratch, [(source.path / name, label, None) for name, label in VSCO2_PROGRAMS])


def vcsl_banks(source: Source, scratch: Path) -> BankPair:
    return sfz_banks(source, scratch, [(source.path / name, label, None) for name, label in VCSL_PROGRAMS])


def sfz_library_banks(source: Source, scratch: Path) -> BankPair:
    return sfz_banks(source, scratch, list(KARORYFER_PROGRAMS))


def salamander_banks(source: Source, scratch: Path) -> BankPair:
    return sfz_banks(source, scratch, [(source.path, "piano", None)])


def read_mono(path: Path) -> np.ndarray:
    return librosa.load(str(path), sr=SAMPLE_RATE, mono=True)[0]


def note_phrases(notes: list[np.ndarray], count: int, rng: np.random.Generator) -> list[np.ndarray]:
    """Phrases made of recorded single notes of one instrument: 3 to 9 of them, each cut to 0.25 to 1.5 s (from its
    attack, or from its middle for a legato join) with 20 ms fades, one after another with small gaps or overlaps."""
    fade = int(0.02 * SAMPLE_RATE)
    phrases = []
    for _ in range(count):
        phrase = np.zeros(int(PHRASE_SECONDS * SAMPLE_RATE), np.float32)
        time = int(rng.uniform(0, 0.2) * SAMPLE_RATE)
        while time < phrase.size - fade:
            note = notes[int(rng.integers(len(notes)))]
            length = min(note.size, int(rng.uniform(0.25, 1.5) * SAMPLE_RATE))
            start = 0 if rng.random() < 0.6 or note.size <= length else int(rng.integers(0, note.size - length))
            piece = note[start:start + length].copy()
            if piece.size <= 2 * fade:
                break
            piece[:fade] *= np.linspace(0, 1, fade, dtype=np.float32) if start else 1.0
            piece[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
            piece = piece / (np.abs(piece).max() + 1e-9) * rng.uniform(0.4, 1.0)
            end = min(phrase.size, time + piece.size)
            phrase[time:end] += piece[:end - time]
            time = end + int(rng.uniform(-0.03, 0.15) * SAMPLE_RATE)
        phrases.append(phrase)
    return phrases


def tinysol_banks(source: Source, scratch: Path) -> BankPair:
    """TinySOL's ordinario notes (14 instruments, IRCAM), assembled into phrases; fold 0 for validation."""
    by_split: dict[tuple[str, bool], list[np.ndarray]] = {}
    with (source.path / "TinySOL_metadata.csv").open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            folder = row["Path"].split("/")[1]
            by_split.setdefault((TINYSOL_LABELS[folder], row["Fold"] == "0"), []).append(
                read_mono(source.path / row["Path"]))
    banks = (Bank(source.name), Bank(f"{source.name}-validation"))
    rng = np.random.default_rng(5)
    for (label, is_validation), notes in sorted(by_split.items(), key=lambda pair: pair[0]):
        add_phrases(banks[is_validation], note_phrases(notes, 12 if is_validation else 48, rng), label)
    return banks


def chunks(audio: np.ndarray, count: int, rng: np.random.Generator) -> list[np.ndarray]:
    """Up to `count` pieces of PHRASE_SECONDS of a recording that sound, at random places."""
    length = int(PHRASE_SECONDS * SAMPLE_RATE)
    if audio.size < length:
        return [audio] if sounds(audio) else []
    starts = rng.choice(audio.size - length + 1, size=min(count * 3, audio.size - length + 1), replace=False)
    return [piece for piece in (audio[start:start + length] for start in starts) if sounds(piece)][:count]


def recording_banks(source: Source, files: list[tuple[Path, bool]], label: str, per_file: int) -> BankPair:
    banks = (Bank(source.name), Bank(f"{source.name}-validation"))
    rng = np.random.default_rng(7)
    for path, is_validation in files:
        add_phrases(banks[is_validation], chunks(read_mono(path), per_file, rng), label)
    return banks


def good_sounds_banks(source: Source, scratch: Path) -> BankPair:
    """Good-sounds (MTG, UPF): notes and scales of professional players recorded in a studio, one microphone per sound
    (the Neumann, else the AKG). Its notes are assembled into phrases like TinySOL's; its scales are cut like a
    recording. Every fifth sound validates. Its `bass` packs are left out (their description does not say which
    bass)."""
    import json

    sounds = json.loads((source.path / "sounds.json").read_text(encoding="utf-8"))
    takes: dict[int, dict[str, str]] = {}
    for take in json.loads((source.path / "takes.json").read_text(encoding="utf-8")).values():
        takes.setdefault(take["sound_id"], {})[take["microphone"]] = take["filename"]
    notes: dict[tuple[str, bool], list[np.ndarray]] = {}
    scales: dict[tuple[str, bool], list[np.ndarray]] = {}
    for sound in sounds.values():
        label = GOOD_SOUNDS_LABELS.get(sound["instrument"])
        files = takes.get(sound["id"], {})
        name = files.get("neumann") or files.get("akg")
        if label is None or name is None or not (source.path / name).is_file():
            continue
        group = scales if str(sound["klass"] or "").startswith("scale") else notes
        group.setdefault((label, sound["id"] % 5 == 0), []).append(read_mono(source.path / name))
    banks = (Bank(source.name), Bank(f"{source.name}-validation"))
    rng = np.random.default_rng(9)
    for (label, is_validation), group in sorted(notes.items(), key=lambda pair: pair[0]):
        add_phrases(banks[is_validation], note_phrases(group, 12 if is_validation else 48, rng), label)
    for (label, is_validation), group in sorted(scales.items(), key=lambda pair: pair[0]):
        add_phrases(banks[is_validation], [phrase for audio in group for phrase in chunks(audio, 1, rng)], label)
    return banks


def expressive_violin_banks(source: Source, scratch: Path) -> BankPair:
    """Expressive Solo Violin (Muneratti Ortega): 9 excerpts played 3 ways, the close microphone; excerpt 09
    validates."""
    files = [(path, path.name.startswith("09_")) for path in sorted(source.path.glob("*_1.wav"))]
    return recording_banks(source, files, "violin", 8)


def guitarset_banks(source: Source, scratch: Path) -> BankPair:
    """GuitarSet's microphone recordings (acoustic guitar, 6 players); player 05 for validation."""
    files = [(path, path.name.startswith("05_")) for path in sorted(source.path.glob("*_mic.wav"))]
    return recording_banks(source, files, "acoustic-guitar", 2)


def guitar_techs_banks(source: Source, scratch: Path) -> BankPair:
    """Guitar-TECHS electric guitar, players 1 and 2 (chords, scales, techniques; amplifier microphone and direct
    input); its music excerpts (P3) are never trained on. The scales of player 2 validate."""
    files = [(path, folder.name == "P2_scales") for folder in sorted(source.path.glob("P[12]_*"))
             for path in sorted((folder / "audio").glob("*/*.wav"))]
    return recording_banks(source, files, "electric-guitar", 6)


def guitar_techs_music_banks(source: Source, scratch: Path) -> BankPair:
    """Guitar-TECHS's music excerpts (P3, amplifier microphone), held out (both banks only measure)."""
    paths = sorted((source.path / "P3_music" / "audio" / "micamp").glob("*.wav"))
    files = [(path, index >= len(paths) - 2) for index, path in enumerate(paths)]
    return recording_banks(source, files, "electric-guitar", 4)


def vocadito_banks(source: Source, scratch: Path) -> BankPair:
    """Solo singing (a voice is never named); its last 8 tracks validate."""
    paths = sorted(source.path.glob("*.wav"))
    return recording_banks(source, [(path, index >= len(paths) - 8) for index, path in enumerate(paths)], NOT_NAMED, 4)


def drums_banks(source: Source, scratch: Path) -> BankPair:
    """Grooves of the percussion classifier's one-shots (scripts/percussion_patterns.py) of the sources with the same
    role (its training sources train, its held-out ones are only measured): drums are never named."""
    from percussion_patterns import Library, make_clip
    from percussion_sources import HELD_OUT as PERCUSSION_HELD_OUT
    from percussion_sources import SOURCES as PERCUSSION_SOURCES
    from percussion_sources import TRAIN as PERCUSSION_TRAIN

    role = PERCUSSION_TRAIN if source.role == TRAIN else PERCUSSION_HELD_OUT
    library = Library([Bank.load(item.name, source.path / f"bank-{item.name}.npz") for item in PERCUSSION_SOURCES
                       if item.role == role and (source.path / f"bank-{item.name}.npz").is_file()])
    banks = (Bank(source.name), Bank(f"{source.name}-validation"))
    rng = np.random.default_rng(3)
    for bank, count in ((banks[0], 240), (banks[1], 40)):
        clips = [make_clip(library, rng, PHRASE_SECONDS).audio for _ in range(count)]
        add_phrases(bank, [librosa.resample(clip, orig_sr=44100, target_sr=SAMPLE_RATE) for clip in clips], NOT_NAMED)
    return banks


def synthesized_phrase(rng: np.random.Generator) -> np.ndarray:
    """A subtractive synthesizer phrase (our own sound): 1 to 3 detuned oscillators (saw, square, pulse, triangle or
    sine), a resonant low-pass whose cutoff follows an envelope, an amplitude envelope and some vibrato."""
    style = str(rng.choice((MELODY, PAD, ARPEGGIO, BASS_LINE)))
    low, high = (28, 55) if style == BASS_LINE else (40, 96)
    shape = str(rng.choice(("saw", "square", "pulse", "triangle", "sine")))
    voices = int(rng.integers(1, 4))
    detune = rng.uniform(0.0, 0.25)
    attack, release = rng.uniform(0.002, 0.4 if style == PAD else 0.05), rng.uniform(0.05, 0.6)
    cutoff, resonance, sweep = rng.uniform(500, 6000), rng.uniform(0.5, 6.0), rng.uniform(0, 4)
    vibrato = rng.uniform(0, 0.3) if rng.random() < 0.4 else 0.0
    phrase = np.zeros(int(PHRASE_SECONDS * SAMPLE_RATE), np.float32)
    for pitch, start, end, velocity in phrase_notes(rng, style, low, high):
        length = int((end - start + release) * SAMPLE_RATE)
        times = np.arange(length) / SAMPLE_RATE
        frequency = 440.0 * 2 ** ((pitch - 69) / 12) * (1 + 0.006 * vibrato * np.sin(2 * np.pi * 5.5 * times))
        tone = np.zeros(length, np.float32)
        for voice in range(voices):
            cents = (voice - (voices - 1) / 2) * detune * 100 / max(1, voices - 1) if voices > 1 else 0.0
            phase = np.cumsum(frequency * 2 ** (cents / 1200)) / SAMPLE_RATE + rng.random()
            fraction = phase % 1.0
            tone += {"saw": 2 * fraction - 1, "square": np.sign(fraction - 0.5),
                     "pulse": np.where(fraction < 0.2, 1.0, -0.25), "triangle": 2 * np.abs(2 * fraction - 1) - 1,
                     "sine": np.sin(2 * np.pi * phase)}[shape].astype(np.float32)
        held = (end - start) * SAMPLE_RATE
        samples = np.arange(length)
        decay = np.exp(-(samples - held) / (release * SAMPLE_RATE / 5))
        envelope = np.minimum(1.0, times / attack) * np.where(samples < held, 1.0, decay)
        tone *= envelope.astype(np.float32)
        for block in range(0, length, 1024):
            moment = block / SAMPLE_RATE
            corner = min(0.45 * SAMPLE_RATE, cutoff * (1 + sweep * np.exp(-moment * 4)))
            sos = signal.butter(2, corner, btype="low", fs=SAMPLE_RATE, output="sos")
            sos[0, :3] *= 1 + 0.1 * resonance
            tone[block:block + 1024] = signal.sosfilt(sos, tone[block:block + 1024])
        first = int(start * SAMPLE_RATE)
        end_sample = min(phrase.size, first + length)
        phrase[first:end_sample] += tone[:end_sample - first] * velocity / 127
    return phrase


def synthesis_banks(source: Source, scratch: Path) -> BankPair:
    rng = np.random.default_rng(13)
    banks = (Bank(source.name), Bank(f"{source.name}-validation"))
    for bank, count in ((banks[0], 240), (banks[1], 48)):
        add_phrases(bank, [phrase for phrase in (synthesized_phrase(rng) for _ in range(count)) if sounds(phrase)],
                    "synth")
    return banks


BUILDERS: dict[str, Callable[[Source, Path], BankPair]] = {
    "soundfont": soundfont_banks, "vsco2": vsco2_banks, "vcsl": vcsl_banks, "sfz-libraries": sfz_library_banks,
    "tinysol": tinysol_banks, "guitarset": guitarset_banks, "guitar-techs": guitar_techs_banks,
    "vocadito": vocadito_banks, "drums": drums_banks, "guitar-techs-music": guitar_techs_music_banks,
    "synthesis": synthesis_banks, "salamander": salamander_banks, "good-sounds": good_sounds_banks,
    "expressive-violin": expressive_violin_banks,
}


def bank_paths(source: Source, cache: Path) -> tuple[Path, Path]:
    return cache / f"bank-{source.name}.npz", cache / f"bank-{source.name}-validation.npz"


def load_banks(source: Source, cache: Path) -> BankPair:
    """The source's training and validation banks, built the first time and then read from the cache."""
    paths = bank_paths(source, cache)
    if not all(path.is_file() for path in paths):
        cache.mkdir(parents=True, exist_ok=True)
        for bank, path in zip(BUILDERS[source.kind](source, cache), paths, strict=True):
            bank.save(path)
    return Bank.load(source.name, paths[0]), Bank.load(source.name, paths[1])


def summarize(bank: Bank) -> str:
    counts: dict[str, int] = {}
    for label in bank.labels:
        counts[label] = counts.get(label, 0) + 1
    seconds = sum(clip.size for clip in bank.clips) / SAMPLE_RATE
    return f"{bank.source}: {len(bank.labels)} phrases, {seconds / 60:.0f} min, " + ", ".join(
        f"{key} {value}" for key, value in sorted(counts.items()))


def build(name: str, cache: Path) -> str:
    started = time.time()
    training, validation = load_banks(SOURCES_BY_NAME[name], cache)
    return f"{summarize(training)}\n  validation {summarize(validation)}\n  {time.time() - started:.0f} s"


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor

    cache = Path(sys.argv[1])
    names = sys.argv[2:] or [source.name for source in SOURCES]
    with ProcessPoolExecutor(int(os.environ.get("ZAPADA_BANK_WORKERS", "6"))) as pool:
        for report in pool.map(build, names, [cache] * len(names)):
            print(report, flush=True)
