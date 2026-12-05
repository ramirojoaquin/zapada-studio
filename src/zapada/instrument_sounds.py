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
    (ruta relativa a la carpeta de sonidos), si hay uno elegido."""

    gm_program: int
    is_percussion: bool = False
    sampled: str = ""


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
            return f"sfz:{self.sfz}"
        return f"gm:{'percussion' if self.sound.is_percussion else self.sound.gm_program}"


def gm(program: int, sampled: str = "") -> InstrumentSound:
    """Un sonido General MIDI; `program` es el número del estándar contando desde 1, como lo publica la MIDI
    Association (Violín es el 41), y se guarda desde 0."""
    return InstrumentSound(program - 1, sampled=sampled)


PERCUSSION = InstrumentSound(0, is_percussion=True)

# Sonido de cada ficha del catálogo (src/zapada/instruments/data). Programas General MIDI 1 (numeración de la MIDI
# Association, desde 1). Las fichas que no están en GM toman el más parecido: la melódica y la quena, la armónica y
# la flauta de caña; el charango, el cuatro y el cavaquinho, la guitarra de nylon.
INSTRUMENT_SOUNDS: dict[str, InstrumentSound] = {
    "piano": gm(1, PIANO_SAMPLED_SOUND),
    "organ": gm(17),
    "synthesizer": gm(90),
    "harpsichord": gm(7),
    "melodica": gm(23),
    "piano-accordion": gm(22),
    "stradella-accordion": gm(22),
    "button-accordion": gm(22),
    "bandoneon": gm(24),
    "harp": gm(47),
    "guitar": gm(26),
    "guitar-7-string": gm(26),
    "guitar-12-string": gm(26),
    "bass-4-string": gm(34),
    "bass-5-string": gm(34),
    "bass-6-string": gm(34),
    "fretless-bass": gm(36),
    "ukulele": gm(25),
    "baritone-ukulele": gm(25),
    "mandolin": gm(26),
    "banjo-5-string": gm(106),
    "charango": gm(25),
    "cuatro": gm(25),
    "irish-bouzouki": gm(26),
    "cavaquinho": gm(25),
    "violin": gm(41),
    "viola": gm(42),
    "cello": gm(43),
    "double-bass": gm(44),
    "flute": gm(74),
    "piccolo": gm(73),
    "recorder-soprano": gm(75),
    "quena": gm(78),
    "clarinet-bb": gm(72),
    "bass-clarinet": gm(72),
    "oboe": gm(69),
    "english-horn": gm(70),
    "bassoon": gm(71),
    "soprano-sax": gm(65),
    "alto-sax": gm(66),
    "tenor-sax": gm(67),
    "baritone-sax": gm(68),
    "trumpet-bb": gm(57),
    "trumpet-c": gm(57),
    "flugelhorn": gm(57),
    "french-horn": gm(61),
    "trombone-tenor": gm(58),
    "bass-trombone": gm(58),
    "euphonium": gm(59),
    "tuba": gm(59),
    "diatonic-harmonica": gm(23),
    "chromatic-harmonica-12": gm(23),
    "chromatic-harmonica-16": gm(23),
    "drum-kit": PERCUSSION,
    "congas": PERCUSSION,
    "bongos": PERCUSSION,
    "timbales": PERCUSSION,
    "cajon": PERCUSSION,
    "bombo-leguero": PERCUSSION,
    "guiro-maracas-claves-cowbell": PERCUSSION,
    "timpani": gm(48),
    "xylophone": gm(14),
    "marimba": gm(13),
    "vibraphone": gm(12),
    "glockenspiel": gm(10),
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
    "bowed": gm(49),
    "woodwind": INSTRUMENT_SOUNDS["flute"],
    "brass": gm(62),
    "harmonica": INSTRUMENT_SOUNDS["diatonic-harmonica"],
    "percussion": PERCUSSION,
    "voice": INSTRUMENT_SOUNDS["choir"],
}
DEFAULT_SOUND = INSTRUMENT_SOUNDS["piano"]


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
    sound = instrument_sound(instrument_id, family)
    if not sound.sampled or not has_sfizz:
        return ResolvedSound(sound, None)
    sfz = sounds_dir(environ) / sound.sampled
    return ResolvedSound(sound, sfz if sfz.is_file() else None)
