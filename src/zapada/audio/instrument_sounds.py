"""What each instrument sheet's MIDI sounds with: the only place that decides it (docs/app.md, "Sound of each
instrument").

Each sheet (or, if the sheet is generic, its part's family) has a sound: a sampled instrument in SFZ, rendered with
sfizz, and as an always available fallback a General MIDI program, rendered with FluidSynth and the system soundfont.
The SFZ is searched under the sounds folder (the `sounds` location of zapada.runtime.locations), in
`<family>/<library>/<file>.sfz`: the app downloads each library there (`runtime/sound_downloads`), and a new one is
added by touching only gm()'s second argument in INSTRUMENT_SOUNDS (or FAMILY_SOUNDS). The unpitched percussion sounds
are kits (zapada.audio.percussion_kits): each note played by a stroke of its own instrument, from Naked Drums and VCSL.
Without Qt."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from zapada.audio.percussion_kits import (
    KIT_SAMPLES_DIR,
    KitError,
    KitPiece,
    PercussionKit,
    kit_sfz_text,
    link_kit_samples,
    percussion_kit,
)
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.instruments.model import FAMILIES
from zapada.instruments.percussion_sounds import playback_note
from zapada.runtime import locations, sound_downloads
from zapada.runtime.sound_downloads import SoundPack
from zapada.transcription.notes_io import BEND_RANGE_SEMITONES

PIANO_SAMPLED_SOUND = "piano/salamander-grand-piano-v3/SalamanderGrandPianoV3.sfz"


@dataclass(frozen=True)
class InstrumentSound:
    """A sheet's sound: General MIDI program (0 to 127) or the channel 10 percussion kit, and the preferred SFZ (path
    relative to the sounds folder), if one is chosen. What follows only applies to the SFZ (FluidSynth receives the
    notes as they are):

    - `note_offset`: semitones added to each note, for libraries that map the written pitch and not the sounding one (a
      bass written an octave up, a xylophone an octave down). It was measured with sfizz, not assumed.
    - `sampled_range`: the notes that sound with the SFZ, without the offset; a note outside is brought in by octaves
    (or, if it does not fit, to the nearest edge) so it is never silent.
    - `kit`: the pieces of an unpitched percussion, note by note (zapada.audio.percussion_kits); its SFZ is generated
      from them, and `sampled` is the file that says it is installed (the base of the kit, or one of its pieces).
    - `controllers`: (controller, value) pairs sent when the part starts (the microphone mix, for example).
    - `samples_dir`: samples folder (relative to the sounds one) of the Karoryfer libraries, whose SFZ expect it in the
      `$sample_dir` variable that Sforzando provides.
    - `polyphony` and `resampling_quality`: sfizz's if they are not the piano's (0 leaves the piano's). The drums
    sound the same with 64 voices and quality 1 (the subtraction against 256 and 3 is at -56 dB) and cost less than
    half."""

    gm_program: int
    is_percussion: bool = False
    sampled: str = ""
    note_offset: int = 0
    sampled_range: tuple[int, int] | None = None
    kit: PercussionKit | None = None
    controllers: tuple[tuple[int, int], ...] = ()
    samples_dir: str = ""
    polyphony: int = 0
    resampling_quality: int = 0


@dataclass(frozen=True)
class ResolvedSound:
    """The sound used on this machine: the SFZ if it is installed (`sfz`), otherwise the General MIDI program."""

    sound: InstrumentSound
    sfz: Path | None

    @property
    def is_sampled(self) -> bool:
        return self.sfz is not None

    def describe(self) -> str:
        """Stable identity of the sound, for the render cache key."""
        if self.sfz is not None:
            options = (self.sound.note_offset, self.sound.sampled_range, self.sound.kit, self.sound.controllers,
                       self.sound.samples_dir, self.sound.polyphony, self.sound.resampling_quality)
            return f"sfz:{self.sfz}" + (f":{options}" if any(options) else "")
        return f"gm:{'percussion' if self.sound.is_percussion else self.sound.gm_program}"


def gm(program: int, sampled: str = "", **sample_options) -> InstrumentSound:
    """A General MIDI sound; `program` is the standard's number counting from 1, as the MIDI Association publishes it
    (Violin is 41), and it is saved from 0. `sampled` and the options (note_offset, sampled_range, ...) are the SFZ that
    sounds in its place when it is installed: the program is the fallback."""
    return InstrumentSound(program - 1, sampled=sampled, **sample_options)


VSCO = "orchestra/vsco2-ce/"
VCSL = "orchestra/vcsl/"
NAKED_DRUMS = "drums/naked-drums/Wilkinson Audio/Naked Drums/User/Naked Drums GM.sfz"
SHINYGUITAR = "guitar/shinyguitar/Programs/main.sfz"
MTG_SAX = "winds/mtg-solosax/MTG Solo Saxophones/MTG {} Sax.sfz"
HARMONICA = VCSL + "Aerophones/Free Aerophones/Harmonica-Hohner-{}.sfz"
STRUCK_IDIOPHONES = VCSL + "Idiophones/Struck Idiophones/"
STRUCK_MEMBRANOPHONES = VCSL + "Membranophones/Struck Membranophones/"
# The strokes of VCSL each percussion note plays (the key of each one in its SFZ). VCSL calls the open stroke of a
# conga HitN and the muted one HitFM; it has no timbales, so they are snare drums with the snares off (the closest
# drums: a shell without snares, struck with sticks), nor a bombo leguero, which is its concert bass drum.
CONGA = STRUCK_MEMBRANOPHONES + "Conga.sfz"
CONGA_MUTED = KitPiece(CONGA, 60)
CONGA_OPEN = KitPiece(CONGA, 61)
TUMBA_OPEN = KitPiece(CONGA, 65)
BONGO_HIGH = KitPiece(STRUCK_MEMBRANOPHONES + "Bongos.sfz", 60)
BONGO_LOW = KitPiece(STRUCK_MEMBRANOPHONES + "Bongos.sfz", 63)
TIMBALE_HIGH = KitPiece(STRUCK_MEMBRANOPHONES + "Snare Drum, Modern 1.sfz", 60)
TIMBALE_LOW = KitPiece(STRUCK_MEMBRANOPHONES + "Snare Drum, Modern 2.sfz", 60)
HAND_DRUM = KitPiece(STRUCK_MEMBRANOPHONES + "Frame Drum.sfz", 61)
BOMBO_HEAD = KitPiece(STRUCK_MEMBRANOPHONES + "Bass Drum 1.sfz", 60)
TIMPANI_HIT = KitPiece(STRUCK_MEMBRANOPHONES + "Timpani 1 - Hit.sfz", 49)
CAJON_BASS = KitPiece(STRUCK_IDIOPHONES + "Cajon.sfz", 61)
CAJON_SLAP = KitPiece(STRUCK_IDIOPHONES + "Cajon.sfz", 60)
CLAP = KitPiece(STRUCK_IDIOPHONES + "Claps.sfz", 60)
TAMBOURINE = KitPiece(STRUCK_IDIOPHONES + "Tambourine 1.sfz", 60)
COWBELL = KitPiece(STRUCK_IDIOPHONES + "Cowbells.sfz", 60)
VIBRASLAP = KitPiece(STRUCK_IDIOPHONES + "Vibraslap.sfz", 60)
AGOGO_HIGH = KitPiece(STRUCK_IDIOPHONES + "Agogo Bells.sfz", 60)
AGOGO_LOW = KitPiece(STRUCK_IDIOPHONES + "Agogo Bells.sfz", 61)
CABASA = KitPiece(STRUCK_IDIOPHONES + "Cabasa.sfz", 60)
SHAKER = KitPiece(STRUCK_IDIOPHONES + "Shaker, Small.sfz", 62)
GUIRO_SHORT = KitPiece(STRUCK_IDIOPHONES + "Guiro.sfz", 61)
GUIRO_LONG = KitPiece(STRUCK_IDIOPHONES + "Guiro.sfz", 62)
CLAVES = KitPiece(STRUCK_IDIOPHONES + "Claves.sfz", 60)
# VCSL has one wood block: the low one is its other stroke a fourth down.
WOOD_BLOCK_HIGH = KitPiece(STRUCK_IDIOPHONES + "Woodblock.sfz", 60)
WOOD_BLOCK_LOW = KitPiece(STRUCK_IDIOPHONES + "Woodblock.sfz", 62, -5)
TRIANGLE_MUTED = KitPiece(STRUCK_IDIOPHONES + "Triangles.sfz", 61)
TRIANGLE_OPEN = KitPiece(STRUCK_IDIOPHONES + "Triangles.sfz", 60)
GONG = KitPiece(STRUCK_IDIOPHONES + "Gong 1.sfz", 61)
BELLS = KitPiece(STRUCK_IDIOPHONES + "Sleigh Bells.sfz", 60)

# The General MIDI notes Naked Drums plays at its own key: kick, snares, toms, hi-hat and cymbals.
NAKED_DRUMS_NOTES = (36, 37, 38, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 51, 52, 53, 55, 57)
# The keys of Naked Drums that General MIDI gives to other instruments, moved out of the way: its closed and half-open
# hi-hat (54 and 56, the tambourine and the cowbell), the bell of its first crash (58, the vibraslap) and its cymbal
# chokes (60 to 65, the bongos, congas and timbales).
NAKED_DRUMS_MOVED_KEYS = ("$KEY_HH_CLS", "$KEY_HH_HLF", "$KEY_CRS1_BEL", "$CHK_RD", "$CHK_CRS1", "$CHK_CRS2",
                          "$CHK_SPL1", "$CHK_CHN1")
# General MIDI notes the kit plays with another piece: the acoustic bass drum, the high tom (Naked Drums has no 50) and
# the second ride; and the shaker, jingle bell, bell tree and castanets of General MIDI 2.
KIT_ALIASES = {35: 36, 50: 48, 59: 51, 82: 70, 83: 93, 84: 93, 85: 75}
# Every percussion note the transcription writes (docs/formats.md, "Percussion notes") with its own instrument: the
# kit from Naked Drums, the Latin, hand and orchestral percussion from VCSL. The Zapada notes without a piece (mallets
# 92, steelpan 94, the unnamed lanes and the families) sound as their General MIDI stand-in.
LATIN_AND_HAND_STROKES = {
    39: CLAP, 54: TAMBOURINE, 56: COWBELL, 58: VIBRASLAP, 60: BONGO_HIGH, 61: BONGO_LOW, 62: CONGA_MUTED,
    63: CONGA_OPEN, 64: TUMBA_OPEN, 65: TIMBALE_HIGH, 66: TIMBALE_LOW, 67: AGOGO_HIGH, 68: AGOGO_LOW, 69: CABASA,
    70: SHAKER, 73: GUIRO_SHORT, 74: GUIRO_LONG, 75: CLAVES, 76: WOOD_BLOCK_HIGH, 77: WOOD_BLOCK_LOW,
    80: TRIANGLE_MUTED, 81: TRIANGLE_OPEN, 88: CAJON_BASS, 89: HAND_DRUM, 90: TIMPANI_HIT, 91: GONG, 93: BELLS,
}


def percussion_sound(anchor: str, pieces: dict[int, KitPiece], aliases: dict[int, int] | None = None,
                     moved_defines: tuple[str, ...] = ()) -> InstrumentSound:
    """An unpitched percussion: channel 10 in General MIDI, its kit in SFZ. The kits sound the same with 64 voices and
    resampling quality 1 as with the piano's 256 and 3 (measured on Naked Drums, docs/app.md, "Resources")."""
    return InstrumentSound(0, is_percussion=True, sampled=anchor, kit=percussion_kit(pieces, aliases, moved_defines),
                           polyphony=64, resampling_quality=1)


# The drum kit and every percussion together (the drums track, a percussion track and its lanes).
PERCUSSION = percussion_sound(NAKED_DRUMS, {**{note: KitPiece("", note) for note in NAKED_DRUMS_NOTES},
                                            **LATIN_AND_HAND_STROKES}, KIT_ALIASES, NAKED_DRUMS_MOVED_KEYS)
CONGAS = percussion_sound(CONGA, {62: CONGA_MUTED, 63: CONGA_OPEN, 64: TUMBA_OPEN})
BONGOS = percussion_sound(BONGO_HIGH.sfz, {60: BONGO_HIGH, 61: BONGO_LOW})
TIMBALES = percussion_sound(TIMBALE_HIGH.sfz, {65: TIMBALE_HIGH, 66: TIMBALE_LOW})
# The cajon lane writes one note (88): its bass. A kick and a snare note sound as its bass and its slap.
CAJON = percussion_sound(CAJON_BASS.sfz, {38: CAJON_SLAP, 88: CAJON_BASS}, {36: 88})
# The head and, for a rim note, the low wood block (the stick on the wooden hoop).
BOMBO_LEGUERO = percussion_sound(BOMBO_HEAD.sfz, {36: BOMBO_HEAD, 37: WOOD_BLOCK_LOW})
GUIRO_MARACAS_CLAVES_COWBELL = percussion_sound(GUIRO_SHORT.sfz, {56: COWBELL, 70: SHAKER, 73: GUIRO_SHORT,
                                                                  74: GUIRO_LONG, 75: CLAVES})

BASS_PLUCKED = gm(34, "bass/black-and-blue-basses/Programs/06-darkblack_pluck_warm.sfz", note_offset=12,
                  sampled_range=(23, 64))
GUITAR_STEEL = gm(26, SHINYGUITAR, samples_dir="guitar/shinyguitar/Samples", controllers=((100, 127),),
                  sampled_range=(33, 91))
TROMBONE = gm(58, VSCO + "TromboneSus.sfz", sampled_range=(34, 65))

# Sound of each catalog sheet (src/zapada/instruments/data). General MIDI programs 1 (the MIDI Association's numbering,
# from 1). Sheets not in GM take the closest one: the melodica and the quena, the harmonica and the reed flute; the
# charango, the cuatro and the cavaquinho, the nylon guitar. Each one's SFZ and why it was chosen is in docs/app.md
# ("Sound of each instrument"); the ranges and offsets were measured with sfizz.
INSTRUMENT_SOUNDS: dict[str, InstrumentSound] = {
    "piano": gm(1, PIANO_SAMPLED_SOUND),
    "organ": gm(17),
    "synthesizer": gm(90, "synth/caveman-cosmonaut/Programs/main.sfz", samples_dir="synth/caveman-cosmonaut/Samples",
                      controllers=((15, 0), (7, 127), (18, 127), (25, 127)),
                      sampled_range=(24, 84)),
    "harpsichord": gm(7, VCSL + "Chordophones/Zithers/Harpsichord, English - Normal.sfz", sampled_range=(34, 89)),
    "melodica": gm(23),
    "piano-accordion": gm(22),
    "stradella-accordion": gm(22),
    "button-accordion": gm(22),
    "bandoneon": gm(24),
    "harp": gm(47, VCSL + "Chordophones/Composite Chordophones/Concert Harp.sfz", sampled_range=(28, 102)),
    "guitar": GUITAR_STEEL,
    "guitar-7-string": GUITAR_STEEL,
    "guitar-12-string": GUITAR_STEEL,
    "bass-4-string": BASS_PLUCKED,
    "bass-5-string": BASS_PLUCKED,
    "bass-6-string": BASS_PLUCKED,
    "fretless-bass": gm(36),
    "ukulele": gm(25),
    "baritone-ukulele": gm(25),
    "mandolin": GUITAR_STEEL,
    "banjo-5-string": gm(106),
    "charango": gm(25),
    "cuatro": gm(25),
    "irish-bouzouki": GUITAR_STEEL,
    "cavaquinho": gm(25),
    "violin": gm(41, VSCO + "SViolinVib.sfz", sampled_range=(55, 96)),
    "viola": gm(42, VSCO + "ViolaEnsSusVib.sfz", sampled_range=(48, 86)),
    "cello": gm(43, VSCO + "CelloEnsSusVib.sfz", sampled_range=(36, 77)),
    "double-bass": gm(44, "strings/dsmolken-double-bass/d_smolken_rubner_bass_arco.sfz", sampled_range=(28, 67)),
    "flute": gm(74, VSCO + "FluteSusVib.sfz", sampled_range=(60, 96)),
    "piccolo": gm(73, VSCO + "PiccoloSus.sfz", note_offset=-12, sampled_range=(79, 103)),
    "recorder-soprano": gm(75, VCSL + "Aerophones/Edge-blown Aerophones/Baroque Soprano Recorder - Sustain.sfz",
                           sampled_range=(72, 98)),
    "recorder-sopranino": gm(75, VCSL + "Aerophones/Edge-blown Aerophones/Baroque Soprano Recorder - Sustain.sfz",
                             sampled_range=(72, 98)),
    "recorder-alto": gm(75, VCSL + "Aerophones/Edge-blown Aerophones/Baroque Alto Recorder - Sustain.sfz",
                        sampled_range=(65, 91)),
    "recorder-tenor": gm(75, VCSL + "Aerophones/Edge-blown Aerophones/Baroque Tenor Recorder - Sustain.sfz",
                         sampled_range=(60, 86)),
    "alto-flute": gm(74, VSCO + "FluteSusVib.sfz", sampled_range=(60, 96)),
    "bass-flute": gm(74, VSCO + "FluteSusVib.sfz", sampled_range=(60, 96)),
    "quena": gm(78, VSCO + "FluteSusNV.sfz", sampled_range=(60, 96)),
    "clarinet-bb": gm(72, VSCO + "ClarinetSus.sfz", sampled_range=(50, 90)),
    "clarinet-a": gm(72, VSCO + "ClarinetSus.sfz", sampled_range=(50, 90)),
    "clarinet-eb": gm(72, VSCO + "ClarinetSus.sfz", sampled_range=(50, 90)),
    "bass-clarinet": gm(72),
    "oboe": gm(69, VSCO + "OboeSusVib.sfz", sampled_range=(58, 89)),
    "english-horn": gm(70),
    "bassoon": gm(71, VSCO + "BassoonSus.sfz", sampled_range=(34, 75)),
    "contrabassoon": gm(71, VSCO + "BassoonSus.sfz", sampled_range=(34, 75)),
    "soprano-sax": gm(65, MTG_SAX.format("Soprano")),
    "alto-sax": gm(66, MTG_SAX.format("Alto")),
    "tenor-sax": gm(67, MTG_SAX.format("Tenor")),
    "baritone-sax": gm(68, MTG_SAX.format("Baritone")),
    "trumpet-bb": gm(57, VSCO + "TrumpetSus.sfz", sampled_range=(52, 84)),
    "trumpet-c": gm(57, VSCO + "TrumpetSus.sfz", sampled_range=(52, 84)),
    "flugelhorn": gm(57),
    "french-horn": gm(61, VSCO + "FHornSus.sfz", sampled_range=(35, 77)),
    "trombone-tenor": TROMBONE,
    "bass-trombone": TROMBONE,
    "euphonium": gm(59),
    "tuba": gm(59, VSCO + "TubaSus.sfz", sampled_range=(29, 62)),
    "diatonic-harmonica": gm(23, HARMONICA.format("Special20-C - Normal"), sampled_range=(60, 96)),
    "chromatic-harmonica-12": gm(23, HARMONICA.format("Super64 - Normal"), sampled_range=(48, 97)),
    "chromatic-harmonica-16": gm(23, HARMONICA.format("Super64 - Normal"), sampled_range=(48, 97)),
    "drum-kit": PERCUSSION,
    "percussion": PERCUSSION,
    "congas": CONGAS,
    "bongos": BONGOS,
    "timbales": TIMBALES,
    "cajon": CAJON,
    "bombo-leguero": BOMBO_LEGUERO,
    "guiro-maracas-claves-cowbell": GUIRO_MARACAS_CLAVES_COWBELL,
    "timpani": gm(48, VSCO + "Timpani.sfz", note_offset=12, sampled_range=(38, 48)),
    "xylophone": gm(14, STRUCK_IDIOPHONES + "Xylophone - Medium Mallets.sfz", note_offset=-12, sampled_range=(67, 108)),
    "marimba": gm(13, VSCO + "Marimba.sfz", sampled_range=(41, 90)),
    "vibraphone": gm(12, STRUCK_IDIOPHONES + "Vibraphone - Soft Mallets.sfz", sampled_range=(53, 89)),
    "glockenspiel": gm(10, VSCO + "Glockenspiel.sfz", note_offset=-12, sampled_range=(79, 108)),
    "soprano": gm(54),
    "mezzo-soprano": gm(54),
    "contralto": gm(54),
    "tenor": gm(54),
    "baritone": gm(54),
    "bass": gm(54),
    "choir": gm(53),
}

# Sound of a part with a generic sheet (staff, tablature, roll) according to the catalog family of its curated unit (a
# "Bowed strings" or some "Woodwinds" without its own sheet).
FAMILY_SOUNDS: dict[str, InstrumentSound] = {
    "keyboard": INSTRUMENT_SOUNDS["piano"],
    "fretted": INSTRUMENT_SOUNDS["guitar"],
    "bowed": gm(49, VSCO + "ViolinEnsSusVib.sfz", sampled_range=(55, 86)),
    "woodwind": INSTRUMENT_SOUNDS["flute"],
    "brass": INSTRUMENT_SOUNDS["french-horn"],
    "harmonica": INSTRUMENT_SOUNDS["diatonic-harmonica"],
    "percussion": PERCUSSION,
    "voice": INSTRUMENT_SOUNDS["choir"],
}
DEFAULT_SOUND = INSTRUMENT_SOUNDS["piano"]


def sampled_note(sound: InstrumentSound, pitch: int) -> int:
    """The note sent to the SFZ for a part's note: a percussion's kit note (its own, its alias, its stand-in or the
    closest; without a kit, its General MIDI stand-in); otherwise within the sampled range (by octaves and, if the
    range does not reach an octave, to the nearest edge) plus the library's offset."""
    if sound.is_percussion:
        return sound.kit.sampled_note(pitch) if sound.kit is not None else playback_note(pitch)
    mapped = pitch
    if sound.sampled_range is not None:
        low, high = sound.sampled_range
        while mapped < low:
            mapped += 12
        while mapped > high:
            mapped -= 12
        mapped = max(low, min(high, mapped))
    return mapped + sound.note_offset


RAM_PRELOAD_HINT = "<control>\nhint_ram_based=1\n"
# sfizz ignores the MIDI pitch bend range (RPN 0): the SFZ's bend_up and bend_down say how far the pitch wheel bends
# (200 cents by default). They are set to the range of the glides' MIDI (notes_io.BEND_RANGE_SEMITONES) on every
# header of the root SFZ, in place of the library's own.
BEND_RANGE_OPCODES = f"bend_up={BEND_RANGE_SEMITONES * 100} bend_down={-BEND_RANGE_SEMITONES * 100}"
BEND_OPCODE = re.compile(r"\bbend_(?:up|down)=\S+")
BEND_HEADER = re.compile(r"<(?:global|master|group|region)>")
logger = logging.getLogger(__name__)


def link_path(target: Path, link: Path) -> None:
    """Makes `link` show `target`: a symbolic link, or, where those are not allowed (Windows without developer mode),
    a hard-linked mirror (a copy across volumes), which is all sfizz needs to read the samples."""
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
        return
    except OSError as error:
        logger.debug("No symbolic link %s -> %s (%s): mirroring it instead", link, target, error)
    mirror_path(target, link)


def mirror_path(target: Path, mirror: Path) -> None:
    if target.is_dir():
        mirror.mkdir(exist_ok=True)
        for child in target.iterdir():
            mirror_path(child, mirror / child.name)
        return
    try:
        os.link(target, mirror)
    except OSError:
        shutil.copy2(target, mirror)


def stage_sfz(sound: ResolvedSound, scratch: Path, environ: dict[str, str] | None = None,
              is_ram_based: bool = True) -> Path:
    """The SFZ ready for sfizz, built in `scratch` with the root SFZ, its siblings (files and folders) and the
    neighboring folders of its folder linked, because SFZs include each other by paths relative to the root file and
    some look for the samples in `../<folder>`. Changes to the text:

    - `hint_ram_based=1` loads the samples whole into memory. By default sfizz only reads the start of each one (8192
      frames) and the rest in a background thread; `sfizz_render` does not wait for that thread, so with the machine
      loaded a note could be cut at 0.19 s and come out at another pitch. With the whole sample the audio does not
      depend on the clock.
    - The pitch bend range of the glides on every header (`with_bend_range`): sfizz does not read it from the MIDI.
    - The Karoryfer libraries expect the `$sample_dir` variable that Sforzando provides: it is defined as the path,
      relative to the SFZ, of their `samples_dir` linked next to the SFZ's folder. Never as an absolute path: sfizz
      ends the value of a `#define` at the first space, so a sounds folder with one (the app's own default on some
      systems, or a user name) left every sample unfound and the track silent.
    - A percussion kit is written from its pieces (zapada.audio.percussion_kits), in place of its anchor SFZ, with the
      sample folders of its pieces linked in `kit-samples`; only a kit built on a base SFZ links that one's folders.

    The live synthesizer asks for `is_ram_based=False`: it plays in real time, so it keeps sfizz's streaming (only the
    start of each sample in memory) instead of paying the whole library's RAM and loading time up front.

    Several callers can stage the same SFZ at once (the live voices load 2 at a time, and the drum kit is the sound of
    every percussion track): each builds it in a folder of its own and moves it into place whole; the one that comes
    second drops its copy and uses the first."""
    if sound.sfz is None:
        raise ValueError("the sound has no SFZ to prepare")
    key = f"{sound.sfz}:{is_ram_based}"
    staged_root = scratch / "sfz" / hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    root = staged_root / sound.sfz.parent.name / sound.sfz.name
    if root.is_file():
        return root
    staged_root.parent.mkdir(parents=True, exist_ok=True)
    building = Path(tempfile.mkdtemp(prefix=f"{staged_root.name}.", dir=staged_root.parent))
    try:
        _build_staged_sfz(sound, building, is_ram_based, environ)
        building.rename(staged_root)
    except (OSError, KitError):
        shutil.rmtree(building)
        if not root.is_file():
            raise
    return root


def _build_staged_sfz(sound: ResolvedSound, staged_root: Path, is_ram_based: bool,
                      environ: dict[str, str] | None) -> None:
    staged = staged_root / sound.sfz.parent.name
    root = staged / sound.sfz.name
    staged.mkdir()
    kit = sound.sound.kit
    if kit is None or kit.has_base:
        for neighbor in sound.sfz.parent.parent.iterdir():
            if neighbor != sound.sfz.parent:
                link_path(neighbor, staged_root / neighbor.name)
        for sibling in sound.sfz.parent.iterdir():
            if sibling != sound.sfz:
                link_path(sibling, staged / sibling.name)
    preamble = RAM_PRELOAD_HINT if is_ram_based else ""
    if sound.sound.samples_dir:
        samples = sounds_dir(environ) / sound.sound.samples_dir
        if not (staged_root / samples.name).exists():
            link_path(samples, staged_root / samples.name)
        preamble = f"#define $sample_dir ../{samples.name}\n" + preamble
    if kit is None:
        text = sound.sfz.read_text(encoding="utf-8")
    else:
        sounds = sounds_dir(environ)
        link_kit_samples(kit, sounds, staged_root / KIT_SAMPLES_DIR, link_path)
        text = kit_sfz_text(kit, sounds, sound.sfz if kit.has_base else None)
    root.write_text(preamble + with_bend_range(text), encoding="utf-8")


def with_bend_range(text: str) -> str:
    """The SFZ text with the glides' pitch bend range on each of its headers (BEND_RANGE_OPCODES)."""
    return BEND_HEADER.sub(lambda header: f"{header.group(0)} {BEND_RANGE_OPCODES}\n", BEND_OPCODE.sub("", text))


def sounds_dir(environ: dict[str, str] | None = None) -> Path:
    return locations.sounds_dir(environ)


def instrument_sound(instrument_id: str, family: str = "") -> InstrumentSound:
    """The sheet's sound; a generic or unknown sheet takes that of its part's family, and without a family, the
    piano."""
    return INSTRUMENT_SOUNDS.get(instrument_id) or FAMILY_SOUNDS.get(family) or DEFAULT_SOUND


def resolve_sound(instrument_id: str, family: str = "", has_sfizz: bool = True,
                  environ: dict[str, str] | None = None) -> ResolvedSound:
    """The sound the sheet is rendered with: its SFZ if it is installed and sfizz_render exists, otherwise the
    General MIDI program."""
    return resolve_sound_for(instrument_sound(instrument_id, family), has_sfizz, environ)


def resolve_sound_for(sound: InstrumentSound, has_sfizz: bool = True,
                      environ: dict[str, str] | None = None) -> ResolvedSound:
    """The same for an already chosen sound."""
    if not sound.sampled or not has_sfizz:
        return ResolvedSound(sound, None)
    sfz = sounds_dir(environ) / sound.sampled
    return ResolvedSound(sound, sfz if is_installed(sound, environ) else None)


def is_installed(sound: InstrumentSound, environ: dict[str, str] | None = None) -> bool:
    """Whether the sound's SFZ is in the sounds folder: its file and, for a kit, the SFZ of every piece (a pack that
    brings an SFZ brings its samples)."""
    sounds = sounds_dir(environ)
    if not (sounds / sound.sampled).is_file():
        return False
    return sound.kit is None or all((sounds / piece.sfz).is_file() for _, piece in sound.kit.flat_pieces())


def missing_sound_pack(instrument_id: str, family: str = "", environ: dict[str, str] | None = None) -> SoundPack | None:
    """The sound pack to download so the sheet sounds as itself: None if it already does, if its sound is General MIDI,
    or if its library is one the app does not download."""
    sound = instrument_sound(instrument_id, family)
    if not sound.sampled or is_installed(sound, environ):
        return None
    return sound_downloads.pack_providing(sound.sampled)


GENERIC_FAMILY = "generic"


@dataclass(frozen=True)
class SoundChoice:
    """A sound a track can be changed to: the catalog instrument whose sound it is (what the mix stores), the name to
    show, the catalog family of that instrument and whether that family is the track's own."""

    id: str
    name: str
    family: str = ""
    is_of_own_family: bool = True


def sound_choices(instrument_id: str, family: str = "") -> list[SoundChoice]:
    """The sounds a track can be changed to, one for each different sound, named after the first instrument that has
    it: first the sound the track has by default, then those of the instruments of its own catalog family (or, for a
    generic sheet, of its part's `family`), then those of every other family in the catalog's order. A pitched track
    can take any pitched sound; an unpitched percussion track (the drums and the percussion, whose notes are a drum
    map) only the percussion kits."""
    catalog = load_catalog()
    try:
        sheet_family = catalog.get(instrument_id).family
    except InstrumentNotFoundError:
        sheet_family = GENERIC_FAMILY
    if sheet_family != GENERIC_FAMILY:
        family = sheet_family
    default = instrument_sound(instrument_id, family)
    families = [family, *(other for other in FAMILIES if other != family)]
    choices: list[SoundChoice] = []
    seen: list[InstrumentSound] = []
    for candidate_family in families:
        for instrument in catalog.by_family(candidate_family):
            sound = INSTRUMENT_SOUNDS.get(instrument.id)
            if sound is None or sound in seen or sound.is_percussion != default.is_percussion:
                continue
            seen.append(sound)
            choices.append(SoundChoice(instrument.id, instrument.name, candidate_family,
                                       candidate_family == family))
    own = next((index for index, sound in enumerate(seen) if sound == default), None)
    if own is not None:
        choices.insert(0, choices.pop(own))
        choices[0] = replace(choices[0], is_of_own_family=True)
    return choices
