"""Notas por pista (docs/formats.md, "Notas por pista"): nombres, manifiesto tracks.json y qué ficha se transcribe
cómo. Liviano a propósito (sin audio ni modelos): lo usan la etapa transcribe-track, el menú Parte (zapada.works.parts)
y la cola de trabajos de la app para encolarla.
"""
from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import file_lock, write_text_atomically
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.instruments.model import Instrument
from zapada.separation import stems
from zapada.transcription.notes_io import PERCUSSION_CHANNEL, note_entry, sort_notes, write_midi_file
from zapada.transcription.section_polyphony import is_section
from zapada.works.stages import TRACK_TRANSCRIPTION_STAGE, Resource
from zapada.works.work import WorkPaths

STAGE_ID = TRACK_TRANSCRIPTION_STAGE
SOURCE_PREFIX = "track-"
MANIFEST_VERSION = 1
CANDIDATES_SUFFIX = ".candidates.json"
DRUM_TRACK = "drums"
# Quién eligió la ficha de una parte (`instrument_choice` de tracks.json): la persona a propósito, o la sugerencia
# automática vigente en ese momento (que al retranscribir se vuelve a calcular).
CHOICE_USER = "user"
CHOICE_SUGGESTED = "suggested"
INSTRUMENT_CHOICES = (CHOICE_USER, CHOICE_SUGGESTED)
DRUM_KIT = "drum-kit"
MONOPHONIC = "monophonic"
POLYPHONIC = "polyphonic"
DRUM_HITS = "drum-hits"
# Familias y fichas que tocan una nota a la vez (el resto de las que tienen altura se transcribe polifónico).
MONOPHONIC_FAMILIES = frozenset({"bowed", "woodwind", "brass", "harmonica", "voice"})
BASS_INSTRUMENTS = frozenset({"bass-4-string", "bass-5-string", "bass-6-string", "fretless-bass"})
GUITAR_INSTRUMENTS = frozenset({"guitar", "guitar-7-string", "guitar-12-string"})
MONOPHONIC_INSTRUMENTS = BASS_INSTRUMENTS | {"timpani"}
# Familias de fichas monofónicas cuyas cabezas curadas pueden ser una sección: ver can_be_section.
SECTION_FAMILIES = frozenset({"bowed", "woodwind", "brass"})
POLYPHONIC_INSTRUMENTS = frozenset({"choir"})

# Motores de notas (TRN-02, TRN-03). Cada uno corre en su entorno: Basic Pitch y SwiftF0 en engines/pitch (CPU),
# Transkun en engines/transkun y YourMT3 en engines/yourmt3 (GPU si hay, por eso ocupan el cupo de GPU de la cola).
BASIC_PITCH = "basic-pitch"
SWIFT_F0 = "swift-f0"
TRANSKUN = "transkun"
YOURMT3 = "yourmt3"
# El motor de cada familia de transcripción, elegido por la medición de docs/app.md ("Calidad de la transcripción por
# familia"): SwiftF0 más su segmentación gana en la voz, el bajo y los metales; YourMT3 gana en las cuerdas frotadas
# (violín y viola; el violonchelo y el contrabajo siguen con SwiftF0: el contrabajo le saca 0,852 contra 0,669). La
# guitarra va con Basic Pitch más el umbral de presencia: Transkun, un modelo de piano, ganaba en la guitarra limpia de
# Guitar-TECHS pero sobre la guitarra separada y distorsionada de una obra real cubre el 5 % de lo que suena ("Umbral de
# presencia (TRN-07)"). Las maderas (la flauta sale una octava abajo con SwiftF0), la armónica (sin medir) y el resto
# siguen con Basic Pitch. Transkun queda solo para el piano, en su propia etapa (piano-stem).
ENGINE_BY_FAMILY = {"voice": SWIFT_F0, "bass": SWIFT_F0, "brass": SWIFT_F0, "bowed": YOURMT3}
# Fichas que no siguen el motor de su familia. Los saxos son maderas, pero en URMP SwiftF0 les da nota F1 de 0,895
# contra 0,772 de Basic Pitch (que parte las notas largas y suma armónicos): ver docs/app.md, "Vientos y violín de
# una obra de funk". El contrabajo y el violonchelo son de las cuerdas frotadas, pero YourMT3 le da al contrabajo 0,669
# contra 0,852 de SwiftF0, y en el violonchelo suave de una obra de funk cubre 0,10 de lo que suena contra más de 0,8
# de SwiftF0 ("YourMT3 en las cuerdas frotadas").
SAXOPHONE_INSTRUMENTS = frozenset({"soprano-sax", "alto-sax", "tenor-sax", "baritone-sax"})
ENGINE_BY_INSTRUMENT = {**dict.fromkeys(SAXOPHONE_INSTRUMENTS, SWIFT_F0), "double-bass": SWIFT_F0, "cello": SWIFT_F0}
DEFAULT_ENGINE = BASIC_PITCH
ENGINE_RESOURCES = {TRANSKUN: Resource.GPU, YOURMT3: Resource.GPU}


# De dónde sale el audio de una pista transcripta (`origin.kind` en tracks.json): una pista de stems.json, las 6 piezas
# de la batería o una unidad curada de Otros (MEGA-09), cuya clave lleva barra ("other/saxophone").
ORIGIN_STEM = "stem"
ORIGIN_DRUM_PIECES = "drum-pieces"
ORIGIN_CURATED_UNIT = "curated-unit"
UNIT_SEPARATOR = "/"


def is_curated_unit(track: str) -> bool:
    """Una unidad curada de Otros se nombra por su clave ("other/saxophone"); las pistas de stems.json no llevan barra
    y una línea de sección (`other/trumpet~1`, zapada.transcription.section_split) no es una unidad."""
    return UNIT_SEPARATOR in track and "~" not in track


def track_source(track: str) -> str:
    """La fuente de notas de una pista: `track-<pista>`, con la barra de una unidad curada como guion
    (`track-other-saxophone`), porque la fuente es también el nombre de su archivo."""
    return f"{SOURCE_PREFIX}{track.replace(UNIT_SEPARATOR, '-')}"


def track_notes_file(paths: WorkPaths, track: str) -> Path:
    return paths.notes_file(track_source(track))


def track_midi_file(paths: WorkPaths, track: str) -> Path:
    return paths.midi_file(track_source(track))


def candidates_file(paths: WorkPaths, track: str, engine: str) -> Path:
    """Los candidatos de un motor para una pista (zapada.transcription.note_choices):
    `track-<pista>.<motor>.candidates.json`."""
    return paths.midi_dir / f"{track_source(track)}.{engine}{CANDIDATES_SUFFIX}"


def transcription_mode(instrument: Instrument) -> str | None:
    """Cómo se transcribe una ficha: monophonic, polyphonic, drum-hits, o None si no tiene cómo (percusión sin altura
    que no es la batería)."""
    if instrument.id == DRUM_KIT:
        return DRUM_HITS
    if instrument.range_low is None and instrument.family == "percussion":
        return None
    if instrument.id in POLYPHONIC_INSTRUMENTS:
        return POLYPHONIC
    if instrument.family in MONOPHONIC_FAMILIES or instrument.id in MONOPHONIC_INSTRUMENTS:
        return MONOPHONIC
    return POLYPHONIC


def transcription_family(instrument: Instrument) -> str:
    """La familia con la que se elige el motor: la de la ficha, salvo los bajos y las guitarras, que en el catálogo
    son de la familia `fretted` y se transcriben distinto."""
    if instrument.id in BASS_INSTRUMENTS:
        return "bass"
    if instrument.id in GUITAR_INSTRUMENTS:
        return "guitar"
    return instrument.family


def transcription_engine(instrument: Instrument) -> str | None:
    """El motor que transcribe una ficha (ENGINE_BY_INSTRUMENT, si no ENGINE_BY_FAMILY), `drum-hits` en la batería o
    None si no tiene cómo.
    SwiftF0 sigue una sola altura: en una ficha polifónica de su familia (el coro) va Basic Pitch."""
    mode = transcription_mode(instrument)
    if mode is None or mode == DRUM_HITS:
        return mode
    engine = ENGINE_BY_INSTRUMENT.get(instrument.id) or ENGINE_BY_FAMILY.get(transcription_family(instrument),
                                                                          DEFAULT_ENGINE)
    return DEFAULT_ENGINE if engine == SWIFT_F0 and mode != MONOPHONIC else engine


def can_be_section(instrument: Instrument, track: str) -> bool:
    """Si la pista puede ser una sección de varias voces aunque su ficha sea monofónica: las cabezas curadas de las
    familias de SECTION_FAMILIES (el violín de una obra de funk son varios violines). Su motor mide la polifonía
    (zapada.transcription.section_polyphony) antes de transcribir."""
    return (is_curated_unit(track) and transcription_mode(instrument) == MONOPHONIC
            and transcription_family(instrument) in SECTION_FAMILIES)


def section_mode(mode: str, polyphony: float | None, engine: str) -> str:
    """El modo de una pista con su polifonía medida: una sección va con varias voces, salvo con SwiftF0, que sigue
    una sola altura."""
    if mode == MONOPHONIC and polyphony is not None and is_section(polyphony) and engine != SWIFT_F0:
        return POLYPHONIC
    return mode


def available_engines(instrument: Instrument) -> list[str]:
    """Los motores que pueden transcribir una ficha (el "Motor" del visor de la parte): SwiftF0 sigue una sola
    altura, así que solo en las monofónicas; YourMT3, entrenado en cuerdas frotadas, solo en esa familia; Basic Pitch y
    Transkun en todas las que tienen altura. La batería y las fichas sin modo no tienen."""
    mode = transcription_mode(instrument)
    if mode is None or mode == DRUM_HITS:
        return []
    return (([SWIFT_F0] if mode == MONOPHONIC else [])
            + ([YOURMT3] if transcription_family(instrument) == "bowed" else []) + [BASIC_PITCH, TRANSKUN])


def option_argument(arguments: list[str], option: str) -> str | None:
    """El valor de una opción en unos argumentos del CLI armados con build_arguments (None si no la tienen)."""
    if option not in arguments:
        return None
    index = arguments.index(option) + 1
    return arguments[index] if index < len(arguments) else None


def instrument_argument(arguments: list[str]) -> str | None:
    return option_argument(arguments, "--instrument")


def engine_argument(arguments: list[str]) -> str | None:
    return option_argument(arguments, "--engine")


def requested_engine(arguments: list[str]) -> str | None:
    """El motor con que corre un trabajo de transcribe-track: el pedido con --engine o el recomendado para su ficha
    (None si la ficha no está en el catálogo: el trabajo falla enseguida con `instrument-unknown`)."""
    engine = engine_argument(arguments)
    if engine is not None:
        return engine
    instrument_id = instrument_argument(arguments)
    try:
        instrument = load_catalog().get(instrument_id) if instrument_id is not None else None
    except InstrumentNotFoundError:
        return None
    return transcription_engine(instrument) if instrument is not None else None


def transcription_resource(arguments: list[str]) -> Resource:
    """Con qué compite en la cola un trabajo de transcribe-track: la GPU si va con Transkun o YourMT3, si no la CPU."""
    return ENGINE_RESOURCES.get(requested_engine(arguments), Resource.CPU)


def is_drum_track(track: str) -> bool:
    return track == DRUM_TRACK or track in stems.STEMS_FROM_DRUMS


def read_tracks_manifest(paths: WorkPaths) -> dict:
    """tracks.json como diccionario; uno vacío si la obra todavía no transcribió pistas."""
    path = paths.tracks_manifest_file
    if not path.is_file():
        return {"version": MANIFEST_VERSION, "tracks": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CodedError("tracks-manifest-unreadable", str(error), path=str(path)) from error
    if not isinstance(payload, dict) or payload.get("version") != MANIFEST_VERSION or not isinstance(
            payload.get("tracks"), dict):
        raise CodedError("tracks-manifest-unreadable", "versión o forma inesperada", path=str(path))
    return payload


def update_tracks_manifest(paths: WorkPaths, change: Callable[[dict], None]) -> None:
    """Reads tracks.json under its inter-process lock, applies `change` and writes it back atomically: the parts that
    transcribe-tracks runs in parallel threads, a transcribe-track subprocess and the app (a note choice) all update it,
    and none may lose another's entry."""
    with file_lock(paths.tracks_manifest_file):
        manifest = read_tracks_manifest(paths)
        change(manifest)
        write_text_atomically(paths.tracks_manifest_file, json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")


def record_track(paths: WorkPaths, track: str, entry: dict) -> None:
    """Adds or replaces the entry of one track in tracks.json; the others stay as they are."""
    update_tracks_manifest(paths, lambda manifest: manifest["tracks"].update({track: entry}))


def write_track_notes(path: Path, source: str, notes: list[dict], pitch_curve: dict | None) -> None:
    """notes.json de una pista: el formato de siempre, sin pedal, más la curva de altura si es una voz."""
    payload = {"version": 1, "source": source, "notes": [note_entry(note) for note in sort_notes(notes)], "pedal": []}
    if pitch_curve is not None:
        payload["pitch_curve"] = pitch_curve
    write_text_atomically(path, json.dumps(payload, ensure_ascii=False, indent=1))


def write_track_midi(path: Path, notes: list[dict], mode: str) -> None:
    """El .mid de una pista, con las mismas notas que su notes.json: tempo fijo de 120 negras por minuto como cualquier
    `<fuente>.mid`, y la batería en el canal 10 de percusión de General MIDI."""
    write_midi_file(path, sort_notes(notes), [], channel=PERCUSSION_CHANNEL if mode == DRUM_HITS else 0)


def build_arguments(work_root: Path, track: str, instrument_id: str, engine: str | None = None,
                    instrument_choice: str = CHOICE_USER) -> list[str]:
    """Argumentos del CLI para encolar la etapa (los usa la cola de trabajos de la app); sin motor, el recomendado.
    `instrument_choice` dice si la ficha la eligió la persona o es la sugerida (queda en tracks.json)."""
    return ([STAGE_ID, str(work_root), "--track", track, "--instrument", instrument_id,
             "--instrument-choice", instrument_choice]
            + (["--engine", engine] if engine is not None else []))


def track_argument(arguments: list[str]) -> str | None:
    return option_argument(arguments, "--track")


def backup_track_outputs(paths: WorkPaths, track: str, now: datetime | None = None,
                         engine: str | None = None) -> Path | None:
    """Antes de rehacer una pista: copia sus notas, su .mid, los candidatos del motor que se rehace (`engine`) y
    tracks.json a backups/<fecha>-transcribe-track-<pista>/ (la barra de una unidad curada como guion), con sus rutas
    relativas a la obra. Devuelve la carpeta, o None si no había nada. Lanza OSError si la copia falla."""
    if not track_notes_file(paths, track).is_file():
        return None
    candidates = (candidates_file(paths, track, engine),) if engine is not None else ()
    files = [path for path in (track_notes_file(paths, track), track_midi_file(paths, track), *candidates,
                               paths.tracks_manifest_file) if path.is_file()]
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    target = paths.backups_dir / f"{stamp}-{STAGE_ID}-{track.replace(UNIT_SEPARATOR, '-')}"
    for path in files:
        destination = target / path.relative_to(paths.root)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    return target
