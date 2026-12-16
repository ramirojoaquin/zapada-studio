"""What each instrument sheet's MIDI sounds with: the only place that decides it (docs/app.md, "Sound of each
instrument").

Each sheet (or, if the sheet is generic, its part's family) has a sound: a sampled instrument in SFZ, rendered with
sfizz, and as an always available fallback a General MIDI program, rendered with FluidSynth and the system soundfont.
The SFZ is searched under the sounds folder (the `sounds` location of zapada.runtime.locations), in
`<family>/<library>/<file>.sfz`: the app downloads each library there (`runtime/sound_downloads`), and a new one is
added by touching only gm()'s second argument in INSTRUMENT_SOUNDS (or FAMILY_SOUNDS). Without Qt."""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.runtime import locations, sound_downloads
from zapada.runtime.sound_downloads import SoundPack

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
    - `note_map`: (note, SFZ note) pairs for a percussion whose map lacks some General MIDI note.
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
    note_map: tuple[tuple[int, int], ...] = ()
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
            options = (self.sound.note_offset, self.sound.sampled_range, self.sound.note_map, self.sound.controllers,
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
# Naked Drums does not have General MIDI's note 50 (high tom): the tom of note 48 sounds.
PERCUSSION = InstrumentSound(0, is_percussion=True, sampled=NAKED_DRUMS, note_map=((50, 48),),
                         polyphony=64, resampling_quality=1)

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
    "congas": PERCUSSION,
    "bongos": PERCUSSION,
    "timbales": PERCUSSION,
    "cajon": PERCUSSION,
    "bombo-leguero": PERCUSSION,
    "guiro-maracas-claves-cowbell": PERCUSSION,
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
    """The note sent to the SFZ for a part's note: within the sampled range (by octaves and, if the range does not
    reach an octave, to the nearest edge), then the percussion map and the library's offset."""
    mapped = dict(sound.note_map).get(pitch, pitch)
    if sound.sampled_range is not None:
        low, high = sound.sampled_range
        while mapped < low:
            mapped += 12
        while mapped > high:
            mapped -= 12
        mapped = max(low, min(high, mapped))
    return mapped + sound.note_offset


RAM_PRELOAD_HINT = "<control>\nhint_ram_based=1\n"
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
    some look for the samples in `../<folder>`. Two changes to the text:

    - `hint_ram_based=1` loads the samples whole into memory. By default sfizz only reads the start of each one (8192
      frames) and the rest in a background thread; `sfizz_render` does not wait for that thread, so with the machine
      loaded a note could be cut at 0.19 s and come out at another pitch. With the whole sample the audio does not
      depend on the clock.
    - The Karoryfer libraries expect the `$sample_dir` variable that Sforzando provides: it is defined with their
      `samples_dir`.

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
    except OSError:
        shutil.rmtree(building)
        if not root.is_file():
            raise
    return root


def _build_staged_sfz(sound: ResolvedSound, staged_root: Path, is_ram_based: bool,
                      environ: dict[str, str] | None) -> None:
    staged = staged_root / sound.sfz.parent.name
    root = staged / sound.sfz.name
    staged.mkdir()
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
        preamble = f"#define $sample_dir {samples}\n" + preamble
    root.write_text(preamble + sound.sfz.read_text(encoding="utf-8"), encoding="utf-8")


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
    return ResolvedSound(sound, sfz if sfz.is_file() else None)


def missing_sound_pack(instrument_id: str, family: str = "", environ: dict[str, str] | None = None) -> SoundPack | None:
    """The sound pack to download so the sheet sounds as itself: None if it already does, if its sound is General MIDI,
    or if its library is one the app does not download."""
    sampled = instrument_sound(instrument_id, family).sampled
    if not sampled or (sounds_dir(environ) / sampled).is_file():
        return None
    return sound_downloads.pack_providing(sampled)


GENERIC_FAMILY = "generic"


@dataclass(frozen=True)
class SoundChoice:
    """A sound a track can be changed to: the catalog instrument whose sound it is (what the mix stores) and the name
    to show."""

    id: str
    name: str


def sound_choices(instrument_id: str, family: str = "") -> list[SoundChoice]:
    """The sounds of the instruments of the same catalog family as the track's instrument (or, for a generic sheet,
    as its part's `family`), one for each different sound, named after the first instrument that has it. The sound the
    track has by default comes first."""
    catalog = load_catalog()
    try:
        sheet_family = catalog.get(instrument_id).family
    except InstrumentNotFoundError:
        sheet_family = GENERIC_FAMILY
    if sheet_family != GENERIC_FAMILY:
        family = sheet_family
    default = instrument_sound(instrument_id, family)
    choices: list[SoundChoice] = []
    seen: list[InstrumentSound] = []
    for instrument in catalog.by_family(family):
        sound = INSTRUMENT_SOUNDS.get(instrument.id)
        if sound is None or sound in seen:
            continue
        seen.append(sound)
        choices.append(SoundChoice(instrument.id, instrument.name))
    own = next((index for index, sound in enumerate(seen) if sound == default), None)
    if own is not None:
        choices.insert(0, choices.pop(own))
    return choices
