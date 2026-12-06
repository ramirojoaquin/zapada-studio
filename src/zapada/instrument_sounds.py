"""Con qué suena el MIDI de cada ficha de instrumento: el único lugar que lo decide (docs/app.md, "Sonido de cada
instrumento").

Cada ficha (o, si la ficha es genérica, la familia de su parte) tiene un sonido: un instrumento muestreado en SFZ, que
se renderiza con sfizz, y como respaldo siempre disponible un programa General MIDI, que se renderiza con FluidSynth y
el soundfont del sistema. El SFZ se busca bajo la carpeta de sonidos (`ZAPADA_SOUNDS_DIR`, por omisión
`<ruta local>`), en `<familia>/<biblioteca>/<archivo>.sfz`: instalar una biblioteca es copiarla ahí, sin tocar más que el
segundo argumento de gm() en INSTRUMENT_SOUNDS (o FAMILY_SOUNDS). Sin Qt."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

SOUNDS_DIR_ENV = "ZAPADA_SOUNDS_DIR"
DEFAULT_SOUNDS_DIR = Path.home() / "zapada-data"
PIANO_SAMPLED_SOUND = "piano/salamander-grand-piano-v3/SalamanderGrandPianoV3.sfz"


@dataclass(frozen=True)
class InstrumentSound:
    """El sonido de una ficha: programa General MIDI (0 a 127) o el kit de percusión del canal 10, y el SFZ preferido
    (ruta relativa a la carpeta de sonidos), si hay uno elegido. Lo que sigue solo vale para el SFZ (FluidSynth recibe
    las notas tal cual):

    - `note_offset`: semitonos que se suman a cada nota, para las bibliotecas que mapean la altura escrita y no la que
      suena (un bajo escrito una octava arriba, un xilófono una octava abajo). Se midió con sfizz, no se supone.
    - `sampled_range`: las notas que suenan con el SFZ, ya sin el desplazamiento; una nota fuera se lleva por octavas
      adentro (o, si no cabe, al borde más cercano) para que nunca quede muda.
    - `note_map`: pares (nota, nota del SFZ) para una percusión cuyo mapa no tiene alguna nota General MIDI.
    - `controllers`: pares (controlador, valor) que se mandan al empezar la parte (la mezcla de micrófono, por ejemplo).
    - `samples_dir`: carpeta de muestras (relativa a la de sonidos) de las bibliotecas Karoryfer, cuyos SFZ la esperan
      en la variable `$sample_dir` que da Sforzando.
    - `polyphony` y `resampling_quality`: los de sfizz si no son los del piano (0 deja los del piano). La batería suena
      igual con 64 voces y calidad 1 (la resta contra 256 y 3 queda a -56 dB) y cuesta menos de la mitad."""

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
    """El sonido que se usa hoy en esta máquina: el SFZ si está instalado (`sfz`), si no el programa General MIDI."""

    sound: InstrumentSound
    sfz: Path | None

    @property
    def is_sampled(self) -> bool:
        return self.sfz is not None

    def describe(self) -> str:
        """Identidad estable del sonido, para la clave de la caché de renders."""
        if self.sfz is not None:
            options = (self.sound.note_offset, self.sound.sampled_range, self.sound.note_map, self.sound.controllers,
                       self.sound.samples_dir, self.sound.polyphony, self.sound.resampling_quality)
            return f"sfz:{self.sfz}" + (f":{options}" if any(options) else "")
        return f"gm:{'percussion' if self.sound.is_percussion else self.sound.gm_program}"


def gm(program: int, sampled: str = "", **sample_options) -> InstrumentSound:
    """Un sonido General MIDI; `program` es el número del estándar contando desde 1, como lo publica la MIDI
    Association (Violín es el 41), y se guarda desde 0. `sampled` y las opciones (note_offset, sampled_range, ...) son
    el SFZ que suena en su lugar cuando está instalado: el programa es el respaldo."""
    return InstrumentSound(program - 1, sampled=sampled, **sample_options)


VSCO = "orchestra/vsco2-ce/"
VCSL = "orchestra/vcsl/"
NAKED_DRUMS = "drums/naked-drums/Wilkinson Audio/Naked Drums/User/Naked Drums GM.sfz"
SHINYGUITAR = "guitar/shinyguitar/Programs/main.sfz"
MTG_SAX = "winds/mtg-solosax/MTG Solo Saxophones/MTG {} Sax.sfz"
HARMONICA = VCSL + "Aerophones/Free Aerophones/Harmonica-Hohner-{}.sfz"
STRUCK_IDIOPHONES = VCSL + "Idiophones/Struck Idiophones/"
# Naked Drums no tiene la nota 50 (tom agudo) de General MIDI: suena el tom de la nota 48.
PERCUSSION = InstrumentSound(0, is_percussion=True, sampled=NAKED_DRUMS, note_map=((50, 48),),
                         polyphony=64, resampling_quality=1)

BASS_PLUCKED = gm(34, "bass/black-and-blue-basses/Programs/06-darkblack_pluck_warm.sfz", note_offset=12,
                  sampled_range=(23, 64))
GUITAR_STEEL = gm(26, SHINYGUITAR, samples_dir="guitar/shinyguitar/Samples", controllers=((100, 127),),
                  sampled_range=(33, 91))
TROMBONE = gm(58, VSCO + "TromboneSus.sfz", sampled_range=(34, 65))

# Sonido de cada ficha del catálogo (src/zapada/instruments/data). Programas General MIDI 1 (numeración de la MIDI
# Association, desde 1). Las fichas que no están en GM toman el más parecido: la melódica y la quena, la armónica y
# la flauta de caña; el charango, el cuatro y el cavaquinho, la guitarra de nylon. El SFZ de cada una y por qué se
# eligió está en docs/app.md ("Sonido de cada instrumento"); los rangos y desplazamientos se midieron con sfizz.
INSTRUMENT_SOUNDS: dict[str, InstrumentSound] = {
    "piano": gm(1, PIANO_SAMPLED_SOUND),
    "organ": gm(17),
    "synthesizer": gm(90, "synth/caveman-cosmonaut/Programs/main.sfz", samples_dir="synth/caveman-cosmonaut/Samples", controllers=((15, 0), (19, 0), (21, 0)),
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
    "quena": gm(78, VSCO + "FluteSusNV.sfz", sampled_range=(60, 96)),
    "clarinet-bb": gm(72, VSCO + "ClarinetSus.sfz", sampled_range=(50, 90)),
    "bass-clarinet": gm(72),
    "oboe": gm(69, VSCO + "OboeSusVib.sfz", sampled_range=(58, 89)),
    "english-horn": gm(70),
    "bassoon": gm(71, VSCO + "BassoonSus.sfz", sampled_range=(34, 75)),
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

# Sonido de una parte con ficha genérica (pentagrama, tablatura, rollo) según la familia del catálogo de su unidad
# curada (una "Cuerdas" o unos "Vientos" sin ficha propia).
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
    """La nota que se manda al SFZ para una nota de la parte: dentro del rango muestreado (por octavas y, si el rango
    no alcanza una octava, al borde más cercano), después el mapa de percusión y el desplazamiento de la biblioteca."""
    mapped = dict(sound.note_map).get(pitch, pitch)
    if sound.sampled_range is not None:
        low, high = sound.sampled_range
        while mapped < low:
            mapped += 12
        while mapped > high:
            mapped -= 12
        mapped = max(low, min(high, mapped))
    return mapped + sound.note_offset


def stage_sfz(sound: ResolvedSound, scratch: Path, environ: dict[str, str] | None = None) -> Path:
    """El SFZ listo para sfizz. Las bibliotecas Karoryfer esperan la variable `$sample_dir` que da Sforzando y sus SFZ
    se incluyen entre sí por rutas relativas al archivo raíz (y algunas buscan las muestras en `../<carpeta>`): se arma en
    `scratch` un SFZ raíz con la variable definida, sus hermanos (archivos y carpetas) y las muestras enlazados. Las
    demás se usan donde están."""
    if sound.sfz is None or not sound.sound.samples_dir:
        raise ValueError("el sonido no necesita preparación")
    samples = sounds_dir(environ) / sound.sound.samples_dir
    staged = scratch / "sfz" / sound.sfz.parent.name
    root = staged / sound.sfz.name
    if root.is_file():
        return root
    staged.mkdir(parents=True, exist_ok=True)
    (staged.parent / samples.name).symlink_to(samples)
    for sibling in sound.sfz.parent.iterdir():
        if sibling != sound.sfz:
            (staged / sibling.name).symlink_to(sibling)
    root.write_text(f"#define $sample_dir {samples}\n" + sound.sfz.read_text(encoding="utf-8"), encoding="utf-8")
    return root


def sounds_dir(environ: dict[str, str] | None = None) -> Path:
    configured = (os.environ if environ is None else environ).get(SOUNDS_DIR_ENV)
    return Path(configured).expanduser() if configured else DEFAULT_SOUNDS_DIR


def instrument_sound(instrument_id: str, family: str = "") -> InstrumentSound:
    """El sonido de la ficha; una ficha genérica o desconocida toma el de la familia de su parte, y sin familia, el
    piano."""
    return INSTRUMENT_SOUNDS.get(instrument_id) or FAMILY_SOUNDS.get(family) or DEFAULT_SOUND


def resolve_sound(instrument_id: str, family: str = "", has_sfizz: bool = True,
                  environ: dict[str, str] | None = None) -> ResolvedSound:
    """El sonido con que se renderiza hoy la ficha: su SFZ si está instalado y hay sfizz_render, si no el programa
    General MIDI."""
    return resolve_sound_for(instrument_sound(instrument_id, family), has_sfizz, environ)


def resolve_sound_for(sound: InstrumentSound, has_sfizz: bool = True,
                      environ: dict[str, str] | None = None) -> ResolvedSound:
    """Lo mismo para un sonido ya elegido."""
    if not sound.sampled or not has_sfizz:
        return ResolvedSound(sound, None)
    sfz = sounds_dir(environ) / sound.sampled
    return ResolvedSound(sound, sfz if sfz.is_file() else None)
