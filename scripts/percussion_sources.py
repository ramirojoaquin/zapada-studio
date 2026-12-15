"""One-shot banks of the percussion sound sources, for scripts/train-percussion-classifier.py and
scripts/evaluate-percussion.py.

A bank is every one-shot of a source with its class of `percussion_sounds.toml`, OTHER (percussion the table has no
class for: vibraslap, ratchet, cuica, effects; a hit, but of no named lane) or LEAKAGE (pitched instruments that leak
into a separated drums track: not a percussion hit). Each source has a role: TRAIN sources teach the classifier and
HELD_OUT ones are never trained on, only measured. Only sources whose license lets the trained weights be
GPL-3.0-or-later train (CC0, CC-BY-4.0, MIT, GPL-2.0-or-later); the rest are held out. BRID's solo tracks
(`brid_recordings`, CC-BY-4.0) can train too, by player. Licenses as the Debian
`copyright` files of the packages (`avldrums.lv2-soundfont`: sf2 CC-BY-SA-3.0; `hydrogen-drumkits`) and the
libraries' own license files say.

Besides the one-shots, whole recorded performances with every hit annotated train too: the Groove MIDI Dataset
(Gillick et al. 2019, CC-BY-4.0), drummers playing a Roland TD-11 with its audio aligned to the MIDI
(`groove_recordings`; its train split trains, its validation split validates, its test split is never used).

Banks are cached as `<cache>/bank-<source>.npz` (clips at 44.1 kHz, float16, concatenated, with their offsets); the
renders are made in a temporary folder inside `<cache>`.
"""
from __future__ import annotations

import csv
import io
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import librosa
import numpy as np
import soundfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from zapada.instruments.percussion_sounds import sound_classes

SAMPLE_RATE = 44100
MAX_SECONDS = 1.5
SILENT_DB = -60.0
OTHER = "other"
LEAKAGE = "leakage"
TRAIN = "train"
HELD_OUT = "held-out"
CLASSES = tuple(sound_classes())
LABELS = (*CLASSES, OTHER, LEAKAGE)

SOUNDS = Path.home() / "infra" / "models"
HYDROGEN = Path("/usr/share/hydrogen/data/drumkits")
# The FreePats percussion instruments (https://github.com/freepats, CC0-1.0), their repositories as cloned.
FREEPATS = Path(os.environ.get("ZAPADA_FREEPATS", SOUNDS / "freepats"))
# The DrumGizmo kits (https://drumgizmo.org/wiki/doku.php?id=kits, CC-BY-4.0), their zips as downloaded.
DRUMGIZMO = Path(os.environ.get("ZAPADA_DRUMGIZMO_KITS", SOUNDS / "drumgizmo"))
DRUMGIZMO_LAYERS = 16


@dataclass(frozen=True)
class Source:
    """A sound source: how to read it, where, its license and whether it trains or is only measured."""

    name: str
    kind: str  # vcsl, vsco2, soundfont, drum-soundfont, sfz, hydrogen, drumgizmo, freepats
    path: Path
    license: str
    role: str


SOURCES = (
    Source("vcsl", "vcsl", SOUNDS / "orchestra" / "vcsl", "CC0-1.0", TRAIN),
    Source("vsco2", "vsco2", SOUNDS / "orchestra" / "vsco2-ce", "CC0-1.0", TRAIN),
    Source("fluidr3", "soundfont", Path("/usr/share/sounds/sf2/FluidR3_GM.sf2"), "MIT", TRAIN),
    Source("musescore-general", "soundfont", Path("/usr/share/sounds/sf3/MuseScore_General.sf3"), "MIT", TRAIN),
    Source("naked-drums", "sfz",
           SOUNDS / "drums" / "naked-drums" / "Wilkinson Audio" / "Naked Drums" / "User" / "Naked Drums GM.sfz",
           "CC-BY-4.0", TRAIN),
    Source("avl-black-pearl", "drum-soundfont", Path("/usr/share/sounds/sf2/Black_Pearl_4_LV2.sf2"), "CC-BY-SA-3.0",
           HELD_OUT),
    Source("avl-blonde-bop", "drum-soundfont", Path("/usr/share/sounds/sf2/Blonde_Bop_LV2.sf2"), "CC-BY-SA-3.0",
           HELD_OUT),
    Source("avl-buskmans-holiday", "drum-soundfont", Path("/usr/share/sounds/sf2/Buskmans_Holiday_LV2.sf2"),
           "CC-BY-SA-3.0", HELD_OUT),
    Source("avl-red-zeppelin", "drum-soundfont", Path("/usr/share/sounds/sf2/Red_Zeppelin_4_LV2.sf2"),
           "CC-BY-SA-3.0", HELD_OUT),
    Source("h2-electric-empire", "hydrogen", HYDROGEN / "ElectricEmpireKit", "GPL-2.0-or-later", TRAIN),
    Source("h2-hard-electro", "hydrogen", HYDROGEN / "HardElectro1", "GPL-2.0-or-later", TRAIN),
    Source("h2-varibreaks", "hydrogen", HYDROGEN / "VariBreaks", "GPL-2.0-or-later", TRAIN),
    Source("h2-colombo", "hydrogen", HYDROGEN / "ColomboAcousticDrumkit", "GPL-2.0-or-later", TRAIN),
    Source("h2-audiophob", "hydrogen", HYDROGEN / "Audiophob", "CC0-1.0", TRAIN),
    Source("fp-world-percussion", "freepats", FREEPATS / "world-percussion", "CC0-1.0", TRAIN),
    Source("fp-timpani", "freepats", FREEPATS / "timpani", "CC0-1.0", TRAIN),
    Source("fp-tubular-bells", "freepats", FREEPATS / "tubular-bells1", "CC0-1.0", TRAIN),
    Source("fp-synthesizer-percussion", "freepats", FREEPATS / "synthesizer-percussion", "CC0-1.0", TRAIN),
    Source("dg-drskit", "drumgizmo", DRUMGIZMO / "DRSKit2_1.zip", "CC-BY-4.0", TRAIN),
    Source("dg-crocell", "drumgizmo", DRUMGIZMO / "CrocellKit1_1.zip", "CC-BY-4.0", TRAIN),
    Source("dg-muldjord", "drumgizmo", DRUMGIZMO / "MuldjordKit3.zip", "CC-BY-4.0", TRAIN),
    Source("dg-aasimonster", "drumgizmo", DRUMGIZMO / "aasimonster2_1.zip", "CC-BY-4.0", TRAIN),
    Source("h2-rumpf", "hydrogen", HYDROGEN / "rumpf_kit_z01_h2", "CC-BY-3.0 or GPL (unclear)", HELD_OUT),
    Source("generaluser-gs", "soundfont", SOUNDS / "gm" / "generaluser-gs" / "GeneralUser-GS.sf2",
           "GeneralUser GS v2.0", HELD_OUT),
    Source("timgm6mb", "soundfont", Path("/usr/share/sounds/sf2/TimGM6mb.sf2"), "GPL-2.0-only", HELD_OUT),
    Source("h2-gimme-a-hand", "hydrogen", HYDROGEN / "Gimme A Hand 1.0", "GPL-2.0-only", HELD_OUT),
    Source("h2-circafrique", "hydrogen", HYDROGEN / "circAfrique v4", "CC-BY-SA-3.0", HELD_OUT),
    Source("h2-black-pearl", "hydrogen", HYDROGEN / "The Black Pearl 1.0", "GPL-2.0-only", HELD_OUT),
    Source("h2-millo", "hydrogen", HYDROGEN / "Millo_MultiLayered3", "GPL-2.0-only", HELD_OUT),
)
SOURCES_BY_NAME = {source.name: source for source in SOURCES}

# General MIDI percussion note -> label. Notes not here are left out.
GM_DRUMS = {
    35: "kick", 36: "kick", 37: "side-stick", 38: "snare", 40: "snare", 39: "clap",
    41: "tom", 43: "tom", 45: "tom", 47: "tom", 48: "tom", 50: "tom",
    42: "hihat-closed", 44: "hihat-pedal", 46: "hihat-open", 49: "crash", 57: "crash", 52: "crash", 55: "crash",
    51: "ride", 59: "ride", 53: "ride-bell", 54: "tambourine", 56: "cowbell", 60: "bongo", 61: "bongo",
    62: "conga-muted", 63: "conga-open", 64: "conga-open", 65: "timbale", 66: "timbale", 67: "agogo", 68: "agogo",
    69: "cabasa", 70: "shaker", 73: "guiro-short", 74: "guiro-long", 75: "claves", 76: "wood-block",
    77: "wood-block", 80: "triangle-muted", 81: "triangle-open",
    58: OTHER, 71: OTHER, 72: OTHER, 78: OTHER, 79: OTHER, 84: OTHER, 85: OTHER,
}
# A drum kit alone (AVL soundfonts, Naked Drums) maps only the kit pieces: other notes may play anything.
KIT_PIECE_NOTES = {note: label for note, label in GM_DRUMS.items() if note in (35, 36, 37, 38, 40, 41, 42, 43, 44, 45,
                                                                             46, 47, 48, 49, 50, 51, 53, 57, 59)}
# The orchestra kit (preset 48) plays timpani on 41 to 53 and concert cymbals.
ORCHESTRA_KIT = {**GM_DRUMS, **{note: "timpani" for note in range(41, 54)}, 49: "crash", 57: "crash", 59: "crash"}
DRUM_KITS = {0: GM_DRUMS, 8: GM_DRUMS, 16: GM_DRUMS, 24: GM_DRUMS, 25: GM_DRUMS, 32: GM_DRUMS, 40: GM_DRUMS,
             48: ORCHESTRA_KIT}
# General MIDI programs -> label and the pitches rendered.
GM_PROGRAMS = {
    47: ("timpani", range(40, 56, 3)), 13: ("mallets", range(65, 90, 4)), 12: ("mallets", range(48, 80, 5)),
    9: ("mallets", range(72, 96, 5)), 11: ("mallets", range(55, 85, 5)), 8: ("mallets", range(72, 90, 6)),
    14: ("bells", range(60, 77, 4)), 112: ("bells", range(72, 90, 6)), 113: ("agogo", range(60, 80, 6)),
    114: ("steelpan", range(60, 84, 4)), 115: ("wood-block", range(60, 80, 6)), 116: ("hand-drum", range(36, 52, 5)),
    117: ("tom", range(40, 60, 5)), 118: ("tom", range(40, 64, 6)), 119: (OTHER, range(60, 72, 6)),
    0: (LEAKAGE, range(40, 90, 7)), 4: (LEAKAGE, range(48, 84, 9)), 25: (LEAKAGE, range(40, 76, 7)),
    27: (LEAKAGE, range(45, 80, 8)), 33: (LEAKAGE, range(28, 52, 5)), 38: (LEAKAGE, range(28, 52, 6)),
    81: (LEAKAGE, range(48, 80, 8)), 61: (LEAKAGE, range(50, 80, 9)),
}
VELOCITIES = (40, 75, 110)
# Rules: (path fragment, file name pattern, label); the first that matches wins; label None leaves the file out.
VCSL_RULES = (
    ("Struck Membranophones/Conga", r"FM|Mute|Slap", "conga-muted"), ("Struck Membranophones/Conga", r"", "conga-open"),
    ("Struck Membranophones/Bongos", r"Roll", None), ("Struck Membranophones/Bongos", r"", "bongo"),
    ("Struck Membranophones/Bass Drum", r"[Rr]oll", None), ("Struck Membranophones/Bass Drum", r"", "kick"),
    ("Struck Membranophones/Legacy Snares", r"[Rr]oll", None), ("Struck Membranophones/Legacy Snares", r"", "snare"),
    ("Struck Membranophones/Snare Drum", r"[Rr]oll|Buzz", None),
    ("Struck Membranophones/Snare Drum", r"[Rr]im", "side-stick"), ("Struck Membranophones/Snare Drum", r"", "snare"),
    ("Struck Membranophones/Legacy Toms", r"", "tom"), ("Struck Membranophones/Tom ", r"[Rr]oll", None),
    ("Struck Membranophones/Tom ", r"", "tom"),
    ("Struck Membranophones/Timpani", r"[Rr]oll", None), ("Struck Membranophones/Timpani", r"", "timpani"),
    ("Struck Membranophones/Darbuka", r"", "hand-drum"), ("Struck Membranophones/Frame Drum", r"", "hand-drum"),
    ("Struck Idiophones/Cajon", r"", "cajon"), ("Struck Idiophones/Claps", r"", "clap"),
    ("Struck Idiophones/Agogo", r"", "agogo"), ("Struck Idiophones/Cabasa", r"", "cabasa"),
    ("Struck Idiophones/Claves", r"", "claves"), ("Struck Idiophones/Cowbells", r"", "cowbell"),
    ("Struck Idiophones/Guiro", r"[Ss]hort|Hit|Fast", "guiro-short"), ("Struck Idiophones/Guiro", r"", "guiro-long"),
    ("Struck Idiophones/Hi-Hat", r"HitO|Loose|OC", "hihat-open"),
    ("Struck Idiophones/Hi-Hat", r"Close|Pedal|Foot", "hihat-pedal"), ("Struck Idiophones/Hi-Hat", r"", "hihat-closed"),
    ("Struck Idiophones/Clash Cymbals", r"", "crash"), ("Struck Idiophones/Suspended Cymbal", r"[Rr]oll|Swell", None),
    ("Struck Idiophones/Suspended Cymbal", r"", "crash"), ("Struck Idiophones/Finger Cymbals", r"", "bells"),
    ("Struck Idiophones/Gong", r"", "gong"), ("Struck Idiophones/Shaker", r"Roll", None),
    ("Struck Idiophones/Shaker", r"", "shaker"), ("Struck Idiophones/Sleigh Bells", r"", "tambourine"),
    ("Struck Idiophones/Tambourine", r"[Rr]oll|Shake", None), ("Struck Idiophones/Tambourine", r"", "tambourine"),
    ("Struck Idiophones/Triangles", r"[Rr]oll", None),
    ("Struck Idiophones/Triangles", r"M|[Mm]ute|Choke", "triangle-muted"),
    ("Struck Idiophones/Triangles", r"", "triangle-open"),
    ("Struck Idiophones/Woodblock", r"", "wood-block"), ("Struck Idiophones/Slit Drum", r"", "wood-block"),
    ("Struck Idiophones/Xylophone", r"", "mallets"), ("Struck Idiophones/Marimba", r"", "mallets"),
    ("Struck Idiophones/Vibraphone/Bowed", r"", None), ("Struck Idiophones/Vibraphone", r"", "mallets"),
    ("Struck Idiophones/Glockenspiel", r"", "mallets"), ("Struck Idiophones/Balafon", r"", "mallets"),
    ("Struck Idiophones/Tubular", r"", "bells"), ("Struck Idiophones/Hand Chimes", r"", "bells"),
    ("Struck Idiophones/Bell Tree", r"", "bells"), ("Struck Idiophones/Mark Trees", r"", "bells"),
    ("Struck Idiophones/Hand Bells", r"", "bells"),
    ("Struck Idiophones/", r"[Rr]oll|[Ss]wirl|[Ss]crape", None), ("Struck Idiophones/", r"", OTHER),
    ("Other Membranophones/", r"", OTHER), ("Chordophones/", r"", LEAKAGE), ("Plucked Idiophones/", r"", LEAKAGE),
    ("Electrophones/", r"", LEAKAGE), ("Reed Aerophones/", r"", LEAKAGE),
)
VSCO2_RULES = (
    (r"[Rr]oll|[Ss]crape|cresc|bow|_FX|shake|Shake|Crank|Fast_|Slow_|chimes|swell|rub", None),
    (r"congo/muted|Conga-Tap|Quinto-Tap|Tumba-Tap", "conga-muted"), (r"Conga|congo|Quinto|Tumba", "conga-open"),
    (r"Bongo", "bongo"), (r"BDrum|bdrum|bassdrum", "kick"), (r"rimshot|_rim|snare_rim", "side-stick"),
    (r"[Ss]nare", "snare"), (r"tenor", "tom"), (r"[Tt]impani|timp", "timpani"), (r"gong", "gong"),
    (r"[Cc]ymb|crash|susp_hit|susCymb", "crash"), (r"[Tt]riangle.*(M_|muted|HitM)", "triangle-muted"),
    (r"[Tt]riangle", "triangle-open"), (r"[Cc]laves", "claves"), (r"[Cc]owbell", "cowbell"), (r"agogo", "agogo"),
    (r"[Gg]uiro-Hit|guiro_short", "guiro-short"), (r"[Gg]uiro|gurio", "guiro-long"), (r"cabasa", "cabasa"),
    (r"[Ss]haker|maraca", "shaker"), (r"[Tt]amb", "tambourine"), (r"[Ss]leigh", "tambourine"),
    (r"Glock|Xylo|Marimba|vibra", "mallets"), (r"BellTree|Fing_Cymb", "bells"),
    (r"[Ll]og[Dd]rum|slitdrum|wood_click", "wood-block"), (r"EthnicLarge", "hand-drum"),
    (r"Anvil|Brake|brake|alien|zap|flexatone|slapstick|vibraslap|ratchet|TB_hit", OTHER),
)
HYDROGEN_RULES = (
    (r"^$|^\d+$|^ *-? *$|sample:", None), (r"zap|fx|waterglass|snap|click|drum [12]", OTHER),
    (r"cajon", "cajon"), (r"djembe", "hand-drum"), (r"(sangban|dununba|kenkeni).*bell", "cowbell|agogo"),
    (r"sangban|dununba|kenkeni", "hand-drum|tom|kick|timpani"),
    (r"kick|bass ?drum|bassdrum", "kick"), (r"snare.*(rim|stick)|stick|redo", "side-stick"), (r"snare", "snare"),
    (r"clap", "clap"), (r"(hh|hat).*(open|op\b|ohh|ring)|open hh|side ohh", "hihat-open"),
    (r"(hh|hat).*(pedal|pd\b|foot)|pedal", "hihat-pedal"), (r"hh|hat", "hihat-closed"), (r"tom", "tom"),
    (r"ride.*(bell|cup)|ride bell|ride-cup", "ride-bell"), (r"ride", "ride"), (r"crash|china|splash|cymbal", "crash"),
    (r"cowbell", "cowbell"), (r"conga", "conga-open"), (r"bongo", "bongo"), (r"tamb", "tambourine"),
    (r"maraca|shaker", "shaker"), (r"clave", "claves"), (r"woodblock", "wood-block"),
)


# FreePats sample paths (inside samples/) -> label, the first that matches.
FREEPATS_RULES = (
    (r"castanet", OTHER), (r"bongo", "bongo"), (r"cajon", "cajon"), (r"clave", "claves"),
    (r"muted.*conga", "conga-muted"), (r"conga", "conga-open"), (r"darbuka", "hand-drum"),
    (r"shaker|maraca", "shaker"), (r"clap", "clap"), (r"tambourine", "tambourine"),
    (r"closedhihat", "hihat-closed"), (r"openhihat", "hihat-open"), (r"cymbal", "crash"), (r"tom", "tom"),
    (r"kick", "kick"), (r"snare", "snare"), (r"timpani", "timpani"), (r"tubular|bells", "bells"),
)

# DrumGizmo instrument names the Hydrogen rules would miss or misread.
DRUMGIZMO_RULES = ((r"rim ?shot", "snare"), (r"kdrum", "kick"), (r"zilbel|trigger", OTHER))

# Roland TD-11 notes of the Groove MIDI Dataset (its paper, table 2) -> label.
GROOVE_NOTES = {36: "kick", 38: "snare", 40: "snare", 37: "side-stick", 48: "tom", 50: "tom", 45: "tom", 47: "tom",
                43: "tom", 58: "tom", 46: "hihat-open", 26: "hihat-open", 42: "hihat-closed", 22: "hihat-closed",
                44: "hihat-pedal", 49: "crash", 55: "crash", 57: "crash", 52: "crash", 51: "ride", 59: "ride",
                53: "ride-bell"}


@dataclass(frozen=True)
class Recording:
    """A recorded performance: its audio file and every hit (time in seconds, label)."""

    path: Path
    seconds: float
    events: tuple[tuple[float, str], ...]


def groove_recordings(folder: Path, split: str) -> list[Recording]:
    """The performances of a split of the Groove MIDI Dataset (`folder` holds its info.csv) that have audio."""
    import pretty_midi

    recordings = []
    with (folder / "info.csv").open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if row["split"] != split or not row["audio_filename"]:
                continue
            midi = pretty_midi.PrettyMIDI(str(folder / row["midi_filename"]))
            events = sorted((float(note.start), GROOVE_NOTES[note.pitch]) for instrument in midi.instruments
                            for note in instrument.notes if note.pitch in GROOVE_NOTES)
            recordings.append(Recording(folder / row["audio_filename"], float(row["duration"]), tuple(events)))
    return recordings


# BRID solo instruments -> label of their hits (one player at a time, so every onset of a solo track is that
# instrument; the cuica, the repique and the tamborim have no class of their own: OTHER). One class each, not
# alternatives: a label "a|b" teaches both at once and the instrument would get 2 lanes. BRID_TRAINING players are
# trained on; the rest (BRID_EVALUATION) are only measured.
BRID_LABELS = {"Agogo": "agogo", "Caixa": "snare", "Cuica": OTHER, "Pandeiro": "tambourine", "Reco-reco": "guiro-short",
               "Repique": OTHER, "Shaker": "shaker", "Surdo": "kick", "Tamborim": OTHER, "Tanta": "hand-drum"}
BRID_TRAINING = (1, 2)
BRID_EVALUATION = (3,)


def brid_recordings(folder: Path, instrumentalists: tuple[int, ...]) -> list[Recording]:
    """The solo tracks of BRID (`folder` holds Data/) played by `instrumentalists`, each onset the app finds labeled
    with the instrument (BRID annotates the beats, not the hits)."""
    from zapada.transcription import percussion_hits

    recordings = []
    for number in instrumentalists:
        for path in sorted((folder / "Data" / "Solo Tracks" / f"Instrumentalist #{number}").glob("*/*.wav")):
            audio = read_audio(path)
            frames, _strengths = percussion_hits.find_onsets(percussion_hits.mel_power(audio))
            times = frames * percussion_hits.HOP_LENGTH / SAMPLE_RATE
            label = BRID_LABELS[path.parent.name]
            recordings.append(Recording(path, audio.size / SAMPLE_RATE, tuple((float(time), label) for time in times)))
    return recordings


@dataclass
class Bank:
    """The one-shots of a source and their labels (a label may list alternatives: "hand-drum|tom")."""

    source: str
    clips: list[np.ndarray] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)

    def add(self, audio: np.ndarray | None, label: str) -> None:
        clip = trim(audio) if audio is not None else None
        if clip is not None:
            self.clips.append(clip)
            self.labels.append(label)

    def save(self, path: Path) -> None:
        offsets = np.cumsum([0, *(clip.size for clip in self.clips)])
        np.savez(path, audio=np.concatenate(self.clips).astype(np.float16), offsets=offsets,
                 labels=np.array(self.labels))

    @classmethod
    def load(cls, source: str, path: Path) -> Bank:
        with np.load(path) as stored:
            audio, offsets = stored["audio"], stored["offsets"]  # float16: half the memory of every worker
            labels = [str(label) for label in stored["labels"]]
        clips = [audio[offsets[index]:offsets[index + 1]] for index in range(len(labels))]
        return cls(source, clips, labels)


def trim(audio: np.ndarray) -> np.ndarray | None:
    """From 5 ms before the attack (the first sample above 1 % of the peak) until it stays SILENT_DB below the peak,
    at most MAX_SECONDS, with a 10 ms fade out and the peak at 0.5."""
    audio = np.asarray(audio, dtype=np.float32)
    peak = float(np.abs(audio).max()) if audio.size else 0.0
    if peak <= 1e-5:
        return None
    start = max(0, int(np.argmax(np.abs(audio) > peak * 0.01)) - int(0.005 * SAMPLE_RATE))
    clip = audio[start:start + int(MAX_SECONDS * SAMPLE_RATE)]
    loud = np.flatnonzero(np.abs(clip) > peak * 10 ** (SILENT_DB / 20))
    clip = clip[:max(int(0.05 * SAMPLE_RATE), int(loud[-1]) + 1)].copy()
    fade = min(clip.size, int(0.01 * SAMPLE_RATE))
    clip[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
    return clip / peak * 0.5


def read_audio(path: Path) -> np.ndarray:
    return librosa.load(path, sr=SAMPLE_RATE, mono=True)[0]


def first_label(path: str, rules) -> str | None:
    for fragment, pattern, label in rules:
        if fragment in path and re.search(pattern, path.rsplit("/", 1)[-1]):
            return label
    return None


def vcsl_bank(source: Source, scratch: Path) -> Bank:
    bank = Bank(source.name)
    for path in sorted(source.path.rglob("*")):
        if path.suffix.lower() in (".wav", ".flac"):
            label = first_label(str(path.relative_to(source.path)), VCSL_RULES)
            if label == LEAKAGE and np.random.default_rng(abs(hash(path.name)) % 2**32).random() > 0.15:
                continue  # a sample of the pitched instruments is enough
            if label is not None:
                bank.add(read_audio(path), label)
    return bank


def vsco2_bank(source: Source, scratch: Path) -> Bank:
    bank = Bank(source.name)
    for folder in ("Percussion", "VSCO 1 Percussion"):
        for path in sorted((source.path / folder).rglob("*")):
            if path.suffix.lower() not in (".wav", ".flac"):
                continue
            relative = str(path.relative_to(source.path))
            label = next((label for pattern, label in VSCO2_RULES if re.search(pattern, relative)), None)
            if label is not None:
                bank.add(read_audio(path), label)
    return bank


def render_events(midi_path: Path, audio_path: Path, source: Source) -> np.ndarray:
    if source.kind == "sfz":
        subprocess.run(["sfizz_render", "--sfz", str(source.path), "--midi", str(midi_path), "--wav", str(audio_path),
                        "--samplerate", str(SAMPLE_RATE)], check=True, capture_output=True)
    else:
        subprocess.run(["fluidsynth", "-ni", "-q", "-r", str(SAMPLE_RATE), "-F", str(audio_path), str(source.path),
                        str(midi_path)], check=True, capture_output=True)
    return read_audio(audio_path)


def midi_bank(source: Source, scratch: Path) -> Bank:
    """Every labeled note of the drum kits (and, for a General MIDI soundfont, of the melodic programs) at 3
    velocities, 2 s apart, rendered with FluidSynth (or sfizz)."""
    import pretty_midi

    plans = []
    kits = {0: KIT_PIECE_NOTES} if source.kind in ("drum-soundfont", "sfz") else DRUM_KITS
    for kit, notes in kits.items():
        midi, events, time = pretty_midi.PrettyMIDI(), [], 0.5
        # The drum soundfonts of AVL hold their kit as a melodic preset (bank 0, program 0).
        drums = pretty_midi.Instrument(program=kit, is_drum=source.kind != "drum-soundfont")
        for note, label in notes.items():
            for velocity in VELOCITIES:
                drums.notes.append(pretty_midi.Note(velocity=velocity, pitch=note, start=time, end=time + 0.3))
                events.append((time, label))
                time += 2.0
        midi.instruments.append(drums)
        plans.append((f"kit{kit}", midi, events))
    if source.kind == "soundfont":
        midi, events, time = pretty_midi.PrettyMIDI(), [], 0.5
        for program, (label, pitches) in GM_PROGRAMS.items():
            instrument = pretty_midi.Instrument(program=program, name=f"p{program}")
            for pitch in pitches:
                for velocity in VELOCITIES:
                    instrument.notes.append(pretty_midi.Note(velocity=velocity, pitch=pitch, start=time,
                                                             end=time + (0.4 if label != LEAKAGE else 0.8)))
                    events.append((time, label))
                    time += 2.0
            midi.instruments.append(instrument)
        plans.append(("melodic", midi, events))
    bank = Bank(source.name)
    with tempfile.TemporaryDirectory(dir=scratch) as folder:
        for name, midi, events in plans:
            midi_path, audio_path = Path(folder) / f"{name}.mid", Path(folder) / f"{name}.wav"
            midi.write(str(midi_path))
            audio = render_events(midi_path, audio_path, source)
            for time, label in events:
                first = int((time - 0.01) * SAMPLE_RATE)
                piece = audio[first:first + int(1.9 * SAMPLE_RATE)]
                if np.abs(piece[:int(0.3 * SAMPLE_RATE)]).max(initial=0.0) > 1e-4:
                    bank.add(piece, label)
    return bank


def hydrogen_bank(source: Source, scratch: Path) -> Bank:
    root = ElementTree.parse(source.path / "drumkit.xml").getroot()
    namespace = root.tag.split("}")[0] + "}" if "}" in root.tag else ""
    bank = Bank(source.name)
    for instrument in root.iter(namespace + "instrument"):
        name = (instrument.findtext(namespace + "name") or "").strip().lower()
        name = re.sub(r"^[a-g]#?\d - ?", "", name).strip()
        label = next((label for pattern, label in HYDROGEN_RULES if re.search(pattern, name)), OTHER)
        if label is None:
            continue
        for filename in {element.text for element in instrument.iter(namespace + "filename") if element.text}:
            path = source.path / filename
            if path.is_file():
                bank.add(read_audio(path), label)
    return bank


def freepats_bank(source: Source, scratch: Path) -> Bank:
    """A FreePats instrument: every sample of its samples folder, labeled by FREEPATS_RULES on the path (with the
    repository name, so the timpani and the tubular bells say what they are)."""
    bank = Bank(source.name)
    for path in sorted((source.path / "samples").rglob("*")):
        if path.suffix.lower() in (".wav", ".flac"):
            name = f"{source.path.name}/{path.relative_to(source.path / 'samples')}".lower().replace(" ", "")
            bank.add(read_audio(path), next(label for pattern, label in FREEPATS_RULES if re.search(pattern, name)))
    return bank


def drumgizmo_bank(source: Source, scratch: Path) -> Bank:
    """A DrumGizmo kit read straight from its zip (its fullest drumkit file): per instrument (named by DRUMGIZMO_RULES,
    then HYDROGEN_RULES) DRUMGIZMO_LAYERS of its samples spread over its velocities, each the sum of every microphone
    but the trigger (the room hears the whole hit too)."""
    bank = Bank(source.name)
    with zipfile.ZipFile(source.path) as archive:
        kits = [name for name in archive.namelist() if name.count("/") == 1 and name.endswith(".xml")
                and b"<drumkit" in archive.read(name)[:4000]]
        kit_file = max(kits, key=lambda name: archive.read(name).count(b"<instrument "))
        kit = ElementTree.fromstring(archive.read(kit_file))
        for instrument in kit.iter("instrument"):
            name = re.sub(r"[_-]", " ", instrument.get("name", "")).strip().lower()
            label = next((label for pattern, label in (*DRUMGIZMO_RULES, *HYDROGEN_RULES) if re.search(pattern, name)),
                         OTHER)
            if label is None:
                continue
            instrument_file = normalized(PurePosixPath(kit_file).parent / instrument.get("file", ""))
            samples = list(ElementTree.fromstring(archive.read(instrument_file)).iter("sample"))
            chosen = np.unique(np.linspace(0, len(samples) - 1, min(DRUMGIZMO_LAYERS, len(samples))).astype(int))
            for sample in [samples[index] for index in chosen]:
                columns: dict[str, list[int]] = {}
                for element in sample.iter("audiofile"):
                    if "trigger" not in element.get("channel", "").lower():
                        wave_file = normalized(PurePosixPath(instrument_file).parent / element.get("file", ""))
                        columns.setdefault(wave_file, []).append(int(element.get("filechannel", "1")) - 1)
                mix = None
                for wave_file, indexes in columns.items():
                    audio, rate = soundfile.read(io.BytesIO(archive.read(wave_file)), dtype="float32", always_2d=True)
                    mono = librosa.resample(audio[:, indexes].sum(axis=1), orig_sr=rate, target_sr=SAMPLE_RATE)
                    mix = mono if mix is None else mix[:len(mono)] + mono[:len(mix)]
                bank.add(mix, label)
    return bank


def normalized(path: PurePosixPath) -> str:
    """A zip member path with its `..` resolved."""
    parts: list[str] = []
    for part in path.parts:
        if part == "..":
            parts.pop()
        elif part != ".":
            parts.append(part)
    return "/".join(parts)


BUILDERS = {"vcsl": vcsl_bank, "vsco2": vsco2_bank, "soundfont": midi_bank, "drum-soundfont": midi_bank,
            "sfz": midi_bank, "hydrogen": hydrogen_bank, "drumgizmo": drumgizmo_bank,
            "freepats": freepats_bank}


def load_bank(source: Source, cache: Path) -> Bank:
    """The source's bank, built the first time and then read from the cache."""
    path = cache / f"bank-{source.name}.npz"
    if not path.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        BUILDERS[source.kind](source, cache).save(path)
    return Bank.load(source.name, path)


def summarize(bank: Bank) -> str:
    counts: dict[str, int] = {}
    for label in bank.labels:
        counts[label] = counts.get(label, 0) + 1
    return f"{bank.source}: {len(bank.labels)} one-shots, " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor

    cache = Path(sys.argv[1])
    names = sys.argv[2:] or [source.name for source in SOURCES]
    with ProcessPoolExecutor(8) as pool:
        for bank in pool.map(load_bank, [SOURCES_BY_NAME[name] for name in names], [cache] * len(names)):
            print(summarize(bank), flush=True)
