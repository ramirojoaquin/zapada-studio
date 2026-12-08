"""Menú Parte (VIS-05), sin interfaz: qué partes tiene una obra, con qué instrumento, si ya tienen notas y si se pueden
transcribir.

Una parte es una pista separada que se puede ver con notas. Reglas:

- Sin separación, la obra tiene una sola parte, `mix` (piano sobre la mezcla, etapa transcribe-audio).
- El piano separado usa su etapa de siempre (transcribe-piano-stem, fuente piano-stem).
- La voz se muestra por sus hijas (`lead_vocals`, `backing_vocals`) cuando existen; si no, como `vocals`.
- La batería es una sola parte, `drums`, aunque esté separada en 6 pistas: sus golpes salen de todas juntas, y sin
  esas pistas no se puede transcribir (`drums-not-separated`).
- Una pista silenciosa (stems.is_stem_audible) se lista pero no se transcribe (`track-silent`).
- El instrumento es el que eligió la persona (`instrument_choice` `user` en tracks.json); si la ficha era la
  sugerencia automática (`suggested`), o la pista no se transcribió, es la sugerencia de hoy (por el nombre de la
  pista o la curación). Ver resolve_instrument para las entradas de antes.
- Las unidades curadas de Otros (curation.json, MEGA-09: un saxo, un órgano, una familia como Vientos) son partes
  después de Otros, con su clave como pista ("other/saxophone"), su nombre y la ficha que sugirió la curación (sin
  ficha, la genérica). Se transcriben desde su archivo; si falta, `track-missing`.
- Las líneas de una sección (Coro 1, Trompeta 2: zapada.transcription.section_split) van después de su sección, con su número y la
  sección (y la unidad curada de la sección, para su nombre). No se transcriben solas (`track-is-line`): salen de
  transcribir la sección.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from zapada.separation import stems
from zapada.separation.curated_tracks import CuratedUnit, read_curated_tracks
from zapada.transcription.section_split import ORIGIN_SECTION_LINE
from zapada.transcription.track_notes import (
    CHOICE_SUGGESTED,
    CHOICE_USER,
    DRUM_TRACK,
    STAGE_ID,
    read_tracks_manifest,
    track_notes_file,
    track_source,
)
from zapada.works.pipeline import NOTE_SOURCE_ORDER, PIANO_STEM_SOURCE
from zapada.works.work import WorkPaths

MIX_PART = "mix"
PIANO_INSTRUMENT = "piano"
FALLBACK_INSTRUMENT = "roll"
SUGGESTED_INSTRUMENTS = {
    "vocals": "tenor",
    "lead_vocals": "tenor",
    "backing_vocals": "choir",
    "drums": "drum-kit",
    "bass": "bass-4-string",
    "guitar": "guitar",
    "piano": PIANO_INSTRUMENT,
    "other": FALLBACK_INSTRUMENT,
}
REASON_SILENT = "track-silent"
REASON_DRUMS_NOT_SEPARATED = "drums-not-separated"
REASON_TRACK_MISSING = "track-missing"
REASON_LINE = "track-is-line"


@dataclass(frozen=True)
class Part:
    """Una fila del menú Parte. `reason` es el código de error de por qué no se puede transcribir (vacío si se puede);
    `stage` es la etapa que la transcribe y `notes_source` la fuente de sus notas (docs/formats.md). Una unidad curada
    lleva su nombre (`name`), su familia del catálogo (`family`) y la unidad misma (`unit`), con la que se muestra su
    nombre en el idioma vigente; las pistas de stems.json los dejan vacíos."""

    track: str
    suggested_instrument: str
    instrument: str
    notes_source: str
    has_notes: bool
    can_transcribe: bool
    reason: str
    stage: str
    name: str = ""
    family: str = ""
    unit: CuratedUnit | None = None
    instrument_choice: str = CHOICE_SUGGESTED
    section: str = ""
    line: int = 0
    section_unit: CuratedUnit | None = None


def mix_part(paths: WorkPaths) -> Part:
    """La única parte de una obra sin separar: las mejores notas que haya de la mezcla."""
    source = next((source for source in NOTE_SOURCE_ORDER if paths.notes_file(source).is_file()), "audio")
    return Part(MIX_PART, PIANO_INSTRUMENT, PIANO_INSTRUMENT, source, paths.notes_file(source).is_file(),
                paths.audio_file.is_file(), "", "transcribe-audio")


def listed_tracks(manifest: stems.StemsManifest) -> list[str]:
    """Las pistas que son partes, en el orden de stems.ALL_STEMS y después las desconocidas."""
    names = [stem.name for stem in manifest.stems]
    hidden = set(stems.STEMS_FROM_DRUMS)
    if any(child in names for child in stems.STEMS_FROM_VOCALS):
        hidden.add("vocals")
    ordered = [name for name in stems.ALL_STEMS if name in names] + [name for name in names
                                                                      if name not in stems.ALL_STEMS]
    if DRUM_TRACK not in names and any(piece in names for piece in stems.STEMS_FROM_DRUMS):
        ordered.insert(0, DRUM_TRACK)
    return [name for name in ordered if name not in hidden]


def transcribe_block_reason(manifest: stems.StemsManifest, track: str) -> str:
    """Por qué no se puede transcribir una pista (código de error), o vacío si se puede."""
    if manifest.entry(track) is not None and not stems.is_stem_audible(manifest, track):
        return REASON_SILENT
    if track == DRUM_TRACK and any(manifest.entry(piece) is None for piece in stems.STEMS_FROM_DRUMS):
        return REASON_DRUMS_NOT_SEPARATED
    return ""


def resolve_instrument(entry: dict, suggested: str) -> tuple[str, str]:
    """La ficha de una parte y quién la eligió, según su entrada de tracks.json y la sugerencia vigente: la que eligió
    la persona (`user`) se queda; la automática (`suggested`) sigue a la sugerencia de hoy. Una entrada sin
    `instrument_choice` (de antes) conserva su ficha, salvo la genérica cuando ya hay una específica sugerida: nadie
    elige el rollo a propósito si existe una ficha propia."""
    recorded = str(entry.get("instrument") or "")
    choice = entry.get("instrument_choice")
    if not recorded or choice == CHOICE_SUGGESTED:
        return suggested, CHOICE_SUGGESTED
    if choice != CHOICE_USER and recorded in (FALLBACK_INSTRUMENT, suggested):
        return suggested, CHOICE_SUGGESTED
    return recorded, CHOICE_USER


def track_part(paths: WorkPaths, manifest: stems.StemsManifest, transcribed: dict, track: str) -> Part:
    suggested = SUGGESTED_INSTRUMENTS.get(track, FALLBACK_INSTRUMENT)
    reason = transcribe_block_reason(manifest, track)
    if track == stems.PIANO_STEM:
        has_notes = paths.notes_file(PIANO_STEM_SOURCE).is_file()
        return Part(track, suggested, suggested, PIANO_STEM_SOURCE, has_notes, not reason, reason,
                    "transcribe-piano-stem")
    instrument, choice = resolve_instrument(transcribed.get(track, {}), suggested)
    return Part(track, suggested, instrument, track_source(track), track_notes_file(paths, track).is_file(),
                not reason, reason, STAGE_ID, instrument_choice=choice)


def unit_part(paths: WorkPaths, transcribed: dict, unit: CuratedUnit) -> Part:
    suggested = unit.instrument or FALLBACK_INSTRUMENT
    instrument, choice = resolve_instrument(transcribed.get(unit.key, {}), suggested)
    reason = "" if (paths.stems_dir / unit.file).is_file() else REASON_TRACK_MISSING
    return Part(unit.key, suggested, instrument, track_source(unit.key), track_notes_file(paths, unit.key).is_file(),
                not reason, reason, STAGE_ID, unit.name, unit.family, unit, choice)


def available_parts(work_root: Path) -> list[Part]:
    """Las partes de la obra para el menú Parte. Lanza CodedError si tracks.json o curation.json están rotos."""
    paths = WorkPaths(Path(work_root))
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    if manifest is None:
        return [mix_part(paths)]
    transcribed = read_tracks_manifest(paths)["tracks"]
    parts = [track_part(paths, manifest, transcribed, track) for track in listed_tracks(manifest)]
    curated = read_curated_tracks(paths.curation_file)
    if curated is None:
        return with_lines(paths, parts, transcribed)
    units = [unit_part(paths, transcribed, unit) for unit in curated.all_units()]
    after = next((index + 1 for index, part in enumerate(parts) if part.track == stems.OTHERS_STEM), len(parts))
    return with_lines(paths, parts[:after] + units + parts[after:], transcribed)


def line_parts(paths: WorkPaths, section: Part, transcribed: dict) -> list[Part]:
    """Las líneas de una sección en tracks.json, de la más aguda a la más grave."""
    lines = sorted((entry["origin"]["line"], track) for track, entry in transcribed.items()
                   if isinstance(entry, dict) and entry.get("origin", {}).get("kind") == ORIGIN_SECTION_LINE
                   and entry["origin"].get("section") == section.track)
    return [Part(track, section.instrument, section.instrument, track_source(track),
                 track_notes_file(paths, track).is_file(), False, REASON_LINE, STAGE_ID, family=section.family,
                 instrument_choice=section.instrument_choice, section=section.track, line=line,
                 section_unit=section.unit)
            for line, track in lines]


def section_line_parts(parts: list[Part], section: Part | None) -> list[Part]:
    """Las líneas con notas de la parte si es una sección partida (la más aguda primero); si no, ninguna."""
    if section is None or section.line:
        return []
    return [part for part in parts if part.section == section.track and part.has_notes]


def with_lines(paths: WorkPaths, parts: list[Part], transcribed: dict) -> list[Part]:
    """Las partes con las líneas de cada sección justo después de ella."""
    listed = []
    for part in parts:
        listed.append(part)
        listed.extend(line_parts(paths, part, transcribed))
    return listed
