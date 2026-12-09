"""Pasos del pipeline de una obra: su orden, sus dependencias y su estado leído de los archivos (docs/formats.md).

Es el único lugar del grafo de dependencias: la app lo usa para "correr lo que falta", para explicar por qué un
paso no se puede correr todavía y para saber qué reemplaza "rehacer". El estado sale siempre del disco (qué
salidas existen y sus fechas), nunca de lo que la app recuerda; "corriendo" y "falló" los agrega la app con su cola.
"""
from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from urllib.parse import unquote, urlparse

from zapada.errors import CodedError
from zapada.lyrics.document import LYRICS_LANGUAGE_KEY, read_fixed_language, read_lyrics_language
from zapada.separation import stems
from zapada.works.media import MediaKind
from zapada.works.modes import MODE_BAND, MODE_ORCHESTRA, MODE_PIANO_SOLO, ModeChoice, mode_value
from zapada.works.work import WorkPaths

LOGGER = logging.getLogger(__name__)

# Hito que fetch avisa (evento "ready") cuando audio.wav está completo: los pasos que solo leen el audio ya pueden correr.
AUDIO_MILESTONE = "audio"
AUDIO_FILE_NAME = "audio.wav"
# Fuente de las notas del piano separado (Transkun sobre la pista de piano): gana sobre la mezcla cuando existe.
PIANO_STEM_SOURCE = "piano-stem"
NOTE_SOURCE_ORDER = (PIANO_STEM_SOURCE, "audio", "midi")
SCORE_NOTE_SOURCES = ("notation", "omr")
BACKUP_DIR_NAME = "backups"


class StageStatus(Enum):
    DONE = "done"
    MISSING = "missing"
    OUTDATED = "outdated"
    NOT_APPLICABLE = "not-applicable"


# Por qué un paso hecho quedó desactualizado sin que cambie un archivo de entrada: la letra se hizo en otro idioma que
# el que pide obra.json.
OUTDATED_LYRICS_LANGUAGE = "lyrics-language-changed"


class Resource(Enum):
    """Con qué compite un paso: la cola corre a lo sumo 1 paso de GPU a la vez y unos pocos de CPU/disco."""

    GPU = "gpu"
    CPU = "cpu"


@dataclass(frozen=True)
class Stage:
    """Un paso del pipeline; su id es el comando del CLI (zapada-studio). `needs_only_audio`: de `fetch` solo necesita audio.wav
    (el hito AUDIO_MILESTONE), no la obra completa, así que puede arrancar mientras fetch sigue con el video."""

    id: str
    requires: tuple[str, ...] = ()
    requires_any: tuple[str, ...] = ()
    is_in_remaining: bool = True
    weight: float = 1.0
    resource: Resource = Resource.CPU
    needs_only_audio: bool = False


# Toda la separación de una banda: las 6 pistas, la voz, la batería y "otros" con su curación. Ningún paso que lea
# notas de una pista separada arranca antes de que terminen todos (docs/app.md, "Orden del pipeline en banda"): una
# pista puede cambiar hasta el final (la curación pliega cabezas de "otros" en las pistas de SW) y las notas leídas
# antes quedarían viejas.
SEPARATION_STAGES = ("separate-stems", "separate-vocals", "separate-drums", "separate-others")
TRACKS_TRANSCRIPTION_STAGE = "transcribe-tracks"

STAGES: tuple[Stage, ...] = (
    Stage("fetch", is_in_remaining=False, weight=4),
    Stage("detect-mode", requires=("fetch",), is_in_remaining=False, weight=1, resource=Resource.GPU,
          needs_only_audio=True),
    Stage("separate-stems", requires=("detect-mode",), weight=8, resource=Resource.GPU, needs_only_audio=True),
    Stage("transcribe-audio", requires=("fetch",), weight=4, resource=Resource.GPU, needs_only_audio=True),
    Stage("analyze", requires=("fetch",), weight=1, needs_only_audio=True),
    Stage("separate-vocals", requires=("separate-stems",), weight=10, resource=Resource.GPU, needs_only_audio=True),
    # La letra solo necesita la voz principal: corre apenas existe, mientras sigue la separación.
    Stage("lyrics", requires=("separate-vocals",), weight=2, resource=Resource.GPU),
    Stage("separate-drums", requires=("separate-stems",), weight=5, resource=Resource.GPU, needs_only_audio=True),
    # Lo más largo de la separación va al final: la letra llega antes.
    Stage("separate-others", requires=("separate-stems",), weight=20, resource=Resource.GPU, needs_only_audio=True),
    Stage(TRACKS_TRANSCRIPTION_STAGE, requires=SEPARATION_STAGES, weight=6, resource=Resource.GPU),
    # El piano separado solo, para rehacerlo o para obras viejas: el pipeline lo transcribe dentro de
    # transcribe-tracks, con el mismo motor y los mismos archivos.
    Stage("transcribe-piano-stem", requires=SEPARATION_STAGES, is_in_remaining=False, weight=4,
          resource=Resource.GPU),
    Stage("score", requires_any=("transcribe-audio", TRACKS_TRANSCRIPTION_STAGE), weight=3),
    Stage("import-score", requires=("fetch",), is_in_remaining=False, weight=3),
    # Armonía y forma desde el audio (docs/formats.md, "Acordes del audio" y "Estructura"): son baratas y no usan la
    # GPU, así que entran en "correr lo que falta" (y se piden también desde la regla de la multipista).
    Stage("chords", requires=("fetch",), weight=1, needs_only_audio=True),
    Stage("structure", requires=("chords",), weight=1, needs_only_audio=True),
)
STAGES_BY_ID = {stage.id: stage for stage in STAGES}
# Pasos a pedido: se piden desde la obra abierta (Optimizar del mezclador, Transcribir del menú Parte), no entran
# en "correr lo que falta" y el panel de trabajos les da una fila al final que aparece cuando la cola tuvo uno de
# la obra. La cola necesita saber qué esperan: la transcripción de una pista (docs/formats.md, "Notas por pista")
# lee las pistas separadas; el proxy de la mezcla y la exportación de video no esperan nada (usan lo que la obra ya
# tiene).
MIX_PROXY_STAGE = "mix-proxy"
TRACK_TRANSCRIPTION_STAGE = "transcribe-track"
EXPORT_VIDEO_STAGE = "export-video"
EXPORT_AUDIO_STAGE = "export-audio"
CLEAN_AUDIO_STAGE = "clean-audio"
EXPORT_WORK_STAGE = "export-work"
ON_DEMAND_STAGES: tuple[Stage, ...] = (
    Stage(MIX_PROXY_STAGE, is_in_remaining=False),
    Stage(TRACK_TRANSCRIPTION_STAGE, requires=SEPARATION_STAGES, is_in_remaining=False, weight=2),
    Stage(EXPORT_VIDEO_STAGE, is_in_remaining=False),
    Stage(EXPORT_AUDIO_STAGE, is_in_remaining=False),
    Stage(CLEAN_AUDIO_STAGE, is_in_remaining=False),
    Stage(EXPORT_WORK_STAGE, is_in_remaining=False),
)
ON_DEMAND_STAGES_BY_ID = {stage.id: stage for stage in ON_DEMAND_STAGES}


def find_stage(stage: str) -> Stage | None:
    """La definición de un paso del pipeline o a pedido; None si no es ninguno."""
    return STAGES_BY_ID.get(stage) or ON_DEMAND_STAGES_BY_ID.get(stage)


def prerequisite_stages(stage: str) -> set[str]:
    """Pasos que `stage` necesita directa o indirectamente (`requires` y `requires_any`)."""
    found: set[str] = set()
    frontier = {stage}
    while frontier:
        frontier = {required for current in frontier if (definition := find_stage(current)) is not None
                    for required in (*definition.requires, *definition.requires_any)
                    if required not in found}
        found |= frontier
    return found


def pipeline_steps(kind: MediaKind = MediaKind.VIDEO) -> list[str]:
    """Pasos del pipeline completo en orden: el audio primero para tener piano roll cuanto antes, y la partitura al
    final para que ya exista al terminar la importación. Una obra MIDI o de partitura ya trae sus notas: no se
    transcribe, y una de partitura ya trae la partitura: solo se analiza."""
    if kind == MediaKind.SCORE:
        return ["analyze"]
    if kind == MediaKind.MIDI:
        return ["analyze", "score"]
    return ["transcribe-audio", "analyze", "score"]


# Lo que corre la acción "Separar instrumentos" sobre una obra que ya existe, en el orden de la importación en banda.
SEPARATION_STEPS = ("separate-stems", "separate-vocals", "lyrics", "separate-drums", "separate-others",
                    TRACKS_TRANSCRIPTION_STAGE, "score")


def import_steps(kind: MediaKind, mode: str) -> list[str]:
    """Pasos que se encolan al importar una obra con el modo pedido ("detect" o uno de MODES). Piano solo y orquesta
    siguen el pipeline de siempre (orquesta es provisional: Transkun sobre la mezcla). Banda separa antes de
    transcribir y la detección va primero: lo que sigue a esos pasos lo encola la importación según lo que salió
    (ImportSession), no esta lista. MIDI y partitura no tienen audio que separar."""
    if kind in (MediaKind.MIDI, MediaKind.SCORE) or mode in (MODE_PIANO_SOLO, MODE_ORCHESTRA):
        return pipeline_steps(kind)
    return ["detect-mode", "analyze"] if mode == "detect" else ["separate-stems", "analyze"]


def separation_steps(wants_lyrics: bool = True) -> list[str]:
    """SEPARATION_STEPS sin la letra si la obra la declinó al importar."""
    return [stage for stage in SEPARATION_STEPS if wants_lyrics or stage != "lyrics"]


def is_video_wanted(document: dict) -> bool:
    """Si al importar se pidió el video (obra.json `is_video_wanted`; sin la clave, sí)."""
    return document.get("is_video_wanted", True) is not False


def is_lyrics_wanted(document: dict) -> bool:
    """Si al importar se pidió transcribir la letra (obra.json `is_lyrics_wanted`; sin la clave, sí)."""
    return document.get("is_lyrics_wanted", True) is not False


def mode_steps(mode: str) -> tuple[str, ...]:
    """Todo lo que corre una obra con grabación en ese modo, sin contar el fetch ni la detección."""
    if mode == MODE_BAND:
        return ("analyze", *SEPARATION_STEPS)
    return tuple(pipeline_steps(MediaKind.VIDEO))


def shared_steps(modes: tuple[str, ...]) -> list[str]:
    """Lo que sirve a todos los modos de `modes` y puede correr antes de elegir uno: los pasos que corren todos y cuyas
    dependencias también son comunes (o son el fetch y la detección), en el orden de STAGES. Entre banda y orquesta
    es solo `analyze`: la partitura también es común, pero sale de notas que cada modo saca distinto."""
    common = set.intersection(*(set(mode_steps(mode)) for mode in modes))
    shared: list[str] = []
    for stage in STAGES:
        if stage.id in common and prerequisite_stages(stage.id) <= {"fetch", "detect-mode", *shared}:
            shared.append(stage.id)
    return shared


def steps_after_detection(mode: str) -> list[str]:
    """Lo que sigue a la detección: el pipeline de siempre, o la separación si salió banda."""
    return ["separate-stems"] if mode == MODE_BAND else ["transcribe-audio", "score"]


def announced_steps(mode: str, wants_lyrics: bool = True) -> list[str]:
    """Lo que una importación con ese modo todavía tiene por delante y el diálogo de progreso ya muestra como
    pendiente: sin modo decidido (detección) las notas y la partitura, con banda toda la separación y lo que sigue
    (la lista exacta recién se sabe al separar: sin voz no hay letra), con piano solo u orquesta el pipeline de siempre.
    Es solo lo que se anuncia: lo que se encola lo deciden `steps_after_detection` y `steps_after_separation`."""
    if mode == MODE_BAND:
        return separation_steps(wants_lyrics)
    if mode in (MODE_PIANO_SOLO, MODE_ORCHESTRA):
        return steps_after_detection(mode)
    return [TRACKS_TRANSCRIPTION_STAGE, "score"]


def steps_after_separation(paths: WorkPaths, wants_lyrics: bool = True) -> list[str]:
    """Lo que sigue a separate-stems: separar la voz (y enseguida su letra), la batería y "otros" con su curación;
    recién después transcribir las notas de todas las pistas y, al final, la partitura. Sin voz no hay letra, sin
    "otros" no hay nada que curar y, si el piano quedó vacío, no hay notas de dónde sacar la partitura. Con la letra
    declinada al importar (`wants_lyrics` falso) no se encola."""
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    has_vocals = manifest is None or any(stems.is_stem_audible(manifest, name) for name in ("vocals", "lead_vocals"))
    steps = ["separate-vocals", *(["lyrics"] if has_vocals and wants_lyrics else []), "separate-drums"]
    if derive_stage_state(paths, "separate-others").status != StageStatus.NOT_APPLICABLE:
        steps.append("separate-others")
    steps.append(TRACKS_TRANSCRIPTION_STAGE)
    if derive_stage_state(paths, "transcribe-piano-stem").status != StageStatus.NOT_APPLICABLE:
        steps.append("score")
    return steps


@dataclass(frozen=True)
class StageState:
    stage: str
    status: StageStatus
    produced_at: datetime | None = None
    outputs: tuple[Path, ...] = ()
    newer_input: Path | None = None
    note_source: str = ""
    is_provided: bool = False
    reason: str = ""
    outdated_reason: str = ""
    is_declined: bool = False


def score_source(paths: WorkPaths) -> str:
    """La fuente que usa `score` sin argumento: la primera con notas, en el mismo orden que score_cli."""
    return next((source for source in NOTE_SOURCE_ORDER if paths.notes_file(source).is_file()), "")


def imported_score_source(paths: WorkPaths) -> str:
    """La fuente de notas de la partitura importada: "notation" si venía en notación digital, "omr" si se reconoció
    (también el valor por defecto cuando todavía no hay ninguna)."""
    return next((source for source in SCORE_NOTE_SOURCES if (paths.score_dir / f"{source}.musicxml").is_file()),
                SCORE_NOTE_SOURCES[-1])


def score_track_inputs(paths: WorkPaths) -> list[Path]:
    """Las notas y las manos de las pistas transcritas (`track-*`): la partitura lleva una parte por cada una, así
    que se rehace si alguna se vuelve a transcribir. Los archivos que no existen no cuentan."""
    midi = paths.midi_dir
    return [*sorted(midi.glob("track-*.notes.json")), *sorted(midi.glob("track-*.hands.json"))]


def stage_files(paths: WorkPaths, stage: str) -> tuple[list[Path], list[Path]]:
    """(salidas, entradas) de un paso; la primera salida es la que dice si el paso está hecho."""
    midi = paths.midi_dir
    if stage == "fetch":
        return [paths.work_file, paths.find_original() or paths.video_dir / "original.mkv", paths.audio_file], []
    if stage == "transcribe-audio":
        return [paths.notes_file("audio"), paths.midi_file("audio")], [paths.audio_file]
    if stage == "analyze":
        return [paths.analysis_dir / "cqt.json", *sorted(paths.analysis_dir.glob("cqt-*.png"))], [paths.audio_file]
    if stage == "score":
        source = score_source(paths) or NOTE_SOURCE_ORDER[0]
        outputs = [paths.score_dir / f"{source}.{suffix}" for suffix in ("musicxml", "pdf", "tempo.json")]
        return outputs, [paths.notes_file(source), paths.hands_file(source), *score_track_inputs(paths),
                         paths.lyrics_file]
    if stage == "detect-mode":
        return [paths.work_file if paths.work_file.is_file() else paths.pending_mode_file], []
    if stage == "separate-stems":
        return [paths.stems_manifest_file], [paths.audio_file]
    if stage in SPLIT_STAGES:
        return [paths.stems_manifest_file], [paths.audio_file]
    if stage == TRACKS_TRANSCRIPTION_STAGE:
        from zapada.transcription.tracks_transcription import expected_notes_files
        return expected_notes_files(paths), [paths.stems_manifest_file, paths.curation_file]
    if stage == "lyrics":
        return [paths.lyrics_file], [paths.stem_file(stems.LEAD_VOCALS_STEM)]
    if stage == "separate-others":
        return [paths.curation_file], [paths.stems_manifest_file, paths.stem_file(stems.OTHERS_STEM)]
    if stage == "transcribe-piano-stem":
        return [paths.notes_file(PIANO_STEM_SOURCE), paths.midi_file(PIANO_STEM_SOURCE)], [paths.stem_file(stems.PIANO_STEM)]
    if stage == "chords":
        return [paths.chords_file], [paths.audio_file]
    if stage == "structure":
        return [paths.structure_file], [paths.chords_file, paths.lyrics_file]
    if stage == "import-score":
        source = imported_score_source(paths)
        return [paths.score_dir / f"{source}.musicxml", paths.score_dir / f"{source}.pdf", paths.notes_file(source),
                midi / f"{source}.mid"], []
    raise KeyError(f"Paso desconocido: {stage}")


REASON_MIDI_NOTES = "midi-notes"
REASON_MIDI_NO_AUDIO = "midi-no-audio"
REASON_SCORE_NOTES = "score-notes"
REASON_SCORE_NO_AUDIO = "score-no-audio"
REASON_NOT_AUDIO = "not-audio"
REASON_MODE_NO_SEPARATION = "mode-no-separation"
REASON_BAND_USES_STEM = "band-uses-stem"
REASON_PIANO_STEM_SILENT = "piano-stem-silent"
REASON_OTHER_STEM_SILENT = "other-stem-silent"
REASON_NO_MODE = "no-mode"
REASON_NO_LEAD_VOCALS = "no-lead-vocals"
REASON_LEAD_VOCALS_SILENT = "lead-vocals-silent"
REASON_NO_AUDIBLE_TRACKS = "no-audible-tracks"

# Pasos que solo leen el audio de la obra: sin audio (MIDI o partitura sin soundfont) no hay nada que analizar.
AUDIO_ANALYSIS_STAGES = ("analyze", "chords", "structure")
# Etapa que separa cada pista madre en sus hijas (stems.SPLIT_SOURCES).
SPLIT_STAGES = {"separate-vocals": "vocals", "separate-drums": "drums"}
# Pasos que solo existen en una obra separada (banda con separación hecha o pedida).
SEPARATED_STAGES = (*SEPARATION_STAGES, TRACKS_TRANSCRIPTION_STAGE, "transcribe-piano-stem", "lyrics")


def not_applicable_reason(paths: WorkPaths, stage: str, kind: MediaKind) -> str:
    """Por qué un paso no se puede correr en esta obra ("" si se puede): un MIDI ya trae sus notas y, sin soundfont,
    tampoco tiene audio que analizar. Una partitura trae sus notas y su propia partitura (no hay nada que transcribir
    ni que dibujar) y su audio sale del MIDI con el soundfont. La separación solo se hace en modo banda; en banda la
    mezcla no se transcribe (se transcribe el piano separado) y, si el piano separado quedó vacío, tampoco.
    Una obra sin modo (anterior a los modos) no separa hasta que el usuario lo pide: "Separar instrumentos" fija banda."""
    mode = mode_value(read_stored_mode_document(paths))
    if stage in ("detect-mode", *SEPARATED_STAGES) and kind in (MediaKind.MIDI, MediaKind.SCORE):
        return REASON_NOT_AUDIO
    if stage in SEPARATED_STAGES and mode in (MODE_PIANO_SOLO, MODE_ORCHESTRA):
        return REASON_MODE_NO_SEPARATION
    if stage in SEPARATED_STAGES and not mode:
        return REASON_NO_MODE
    if stage == "lyrics":
        reason = lyrics_block_reason(stems.read_manifest_or_none(paths.stems_manifest_file))
        if reason:
            return reason
    if stage == "transcribe-audio" and mode == MODE_BAND:
        return REASON_BAND_USES_STEM
    if stage == "transcribe-piano-stem":
        manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
        if manifest is not None and not stems.is_stem_audible(manifest):
            return REASON_PIANO_STEM_SILENT
    if stage == "separate-others":
        manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
        if manifest is not None and not stems.is_stem_audible(manifest, stems.OTHERS_STEM):
            return REASON_OTHER_STEM_SILENT
    if stage == TRACKS_TRANSCRIPTION_STAGE and paths.stems_manifest_file.is_file() and not stage_files(paths, stage)[0]:
        return REASON_NO_AUDIBLE_TRACKS
    if kind == MediaKind.MIDI and stage == "transcribe-audio":
        return REASON_MIDI_NOTES
    if kind == MediaKind.SCORE and stage in ("transcribe-audio", "score"):
        return REASON_SCORE_NOTES
    if kind == MediaKind.MIDI and stage in AUDIO_ANALYSIS_STAGES and not paths.audio_file.is_file():
        return REASON_MIDI_NO_AUDIO
    if kind == MediaKind.SCORE and stage in AUDIO_ANALYSIS_STAGES and not paths.audio_file.is_file():
        return REASON_SCORE_NO_AUDIO
    return ""


def lyrics_block_reason(manifest: stems.StemsManifest | None) -> str:
    """Por qué no hay letra que transcribir ("" si la puede haber): la voz quedó en silencio, o ya se separó y no dio
    voz principal. Antes de separar la voz la letra está pendiente, no "n.a.": espera a separate-vocals."""
    if manifest is None:
        return ""
    if manifest.entry("vocals") is not None and not stems.is_stem_audible(manifest, "vocals"):
        return REASON_LEAD_VOCALS_SILENT
    if manifest.entry(stems.LEAD_VOCALS_STEM) is None:
        return REASON_NO_LEAD_VOCALS if manifest.is_split("vocals") else ""
    if not stems.is_stem_audible(manifest, stems.LEAD_VOCALS_STEM):
        return REASON_LEAD_VOCALS_SILENT
    return ""


def derive_stage_state(paths: WorkPaths, stage: str, kind: MediaKind = MediaKind.VIDEO) -> StageState:
    outputs, inputs = stage_files(paths, stage)
    existing = tuple(path for path in outputs if path.is_file())
    source = score_source(paths) if stage == "score" else ""
    required_outputs = outputs[:expected_output_count(stage, outputs)]
    has_output = bool(required_outputs) and all(path.is_file() for path in required_outputs)
    has_output = has_output and (stage != "detect-mode" or bool(mode_value(read_stored_mode_document(paths))))
    if has_output and stage in SPLIT_STAGES:
        manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
        has_output = manifest is not None and manifest.is_split(SPLIT_STAGES[stage])
    if not has_output:
        reason = not_applicable_reason(paths, stage, kind)
        has_score_notes = any(paths.notes_file(name).is_file() for name in SCORE_NOTE_SOURCES)
        is_provided = ((reason == REASON_MIDI_NOTES and paths.notes_file("midi").is_file())
                       or (reason == REASON_SCORE_NOTES and has_score_notes))
        is_declined = stage == "lyrics" and not reason and not is_lyrics_wanted(read_work_document(paths))
        return StageState(stage, StageStatus.NOT_APPLICABLE if reason else StageStatus.MISSING,
                          outputs=existing, note_source=source, is_provided=is_provided, reason=reason,
                          is_declined=is_declined)
    produced = min(path.stat().st_mtime for path in required_outputs)
    newer = next((path for path in inputs if path.is_file() and path.stat().st_mtime > produced), None)
    outdated_reason = ""
    if newer is None and stage == "lyrics" and is_lyrics_language_changed(paths):
        newer, outdated_reason = paths.work_file, OUTDATED_LYRICS_LANGUAGE
    return StageState(stage, StageStatus.OUTDATED if newer else StageStatus.DONE,
                      produced_at=datetime.fromtimestamp(produced), outputs=existing, newer_input=newer,
                      note_source=source, outdated_reason=outdated_reason)


def expected_output_count(stage: str, outputs: list[Path]) -> int:
    """Cuántas de las primeras salidas tienen que existir para dar el paso por hecho: la primera, salvo en
    transcribe-tracks, que necesita las notas de todas sus partes (y su fecha es la de la más vieja)."""
    return len(outputs) if stage == TRACKS_TRANSCRIPTION_STAGE else 1


def is_lyrics_language_changed(paths: WorkPaths) -> bool:
    """Si la letra escrita no corresponde al idioma que pide obra.json (`lyrics_language`). Un valor inválido en
    obra.json se informa en el log y no marca nada: la etapa misma lo rechaza con su error al correr."""
    lyrics = read_lyrics_language(paths.lyrics_file)
    if lyrics is None:
        return False
    try:
        fixed_language = read_fixed_language(read_work_document(paths))
    except CodedError as error:
        LOGGER.warning("Idioma de la letra inválido en %s: %s", paths.work_file, error)
        return False
    return lyrics.needs_redo(fixed_language)


def derive_stage_states(paths: WorkPaths, kind: MediaKind = MediaKind.VIDEO) -> dict[str, StageState]:
    """Estado de cada paso leído del disco, en el orden de STAGES."""
    return {stage.id: derive_stage_state(paths, stage.id, kind) for stage in STAGES}


def is_satisfied(stage: str, states: dict[str, StageState], scheduled: set[str]) -> bool:
    return (stage in scheduled or states[stage].is_provided
            or states[stage].status in (StageStatus.DONE, StageStatus.OUTDATED))


def fetch_audio_is_ready(states: dict[str, StageState]) -> bool:
    """audio.wav ya existe aunque fetch siga con el video: fetch lo escribe completo (a un temporal que renombra), así
    que su sola presencia dice que está listo."""
    return any(path.name == AUDIO_FILE_NAME for path in states["fetch"].outputs)


def missing_requirements(stage: str, states: dict[str, StageState], scheduled: set[str]) -> list[str]:
    """Pasos que faltan para poder correr `stage`; con requires_any, todos sus candidatos si no hay ninguno. Un paso
    requerido que en esta obra no aplica (separate-others con "otros" en silencio) no falta: no hay nada que esperar."""
    definition = STAGES_BY_ID[stage]
    missing = [required for required in definition.requires if not is_satisfied(required, states, scheduled)
               and states[required].status != StageStatus.NOT_APPLICABLE
               and not (required == "fetch" and definition.needs_only_audio and fetch_audio_is_ready(states))]
    if definition.requires_any and not any(is_satisfied(option, states, scheduled)
                                           for option in definition.requires_any):
        missing += [option for option in definition.requires_any
                    if states[option].status != StageStatus.NOT_APPLICABLE]
    return missing


@dataclass
class RemainingPlan:
    steps: list[str] = field(default_factory=list)
    blocked: dict[str, list[str]] = field(default_factory=dict)


def plan_remaining(states: dict[str, StageState], scheduled: set[str]) -> RemainingPlan:
    """Lo que falta, en el orden del pipeline: cada paso entra si sus dependencias ya están hechas, en la cola o
    elegidas antes en este mismo plan. Los que no pueden entrar quedan en `blocked` con lo que les falta."""
    plan = RemainingPlan()
    planned = set(scheduled)
    for stage in STAGES:
        state = states[stage.id]
        if not stage.is_in_remaining or state.status != StageStatus.MISSING or stage.id in scheduled \
                or state.is_declined:
            continue
        missing = missing_requirements(stage.id, states, planned)
        if missing:
            plan.blocked[stage.id] = missing
            continue
        plan.steps.append(stage.id)
        planned.add(stage.id)
    return plan


@dataclass(frozen=True)
class RedoImpact:
    """Qué toca rehacer un paso: lo que se copia antes a backups/ y lo que se reemplaza sin copia."""

    backed_up: tuple[Path, ...]
    replaced_without_backup: tuple[Path, ...]


def redo_impact(paths: WorkPaths, stage: str) -> RedoImpact:
    """Las salidas de texto y teselas se copian; el video, el proxy y audio.wav de fetch no, porque fetch los
    vuelve a sacar de la fuente y solo los reemplaza cuando el paso terminó bien (escribe a un temporal)."""
    outputs, _ = stage_files(paths, stage)
    existing = [path for path in outputs if path.is_file()]
    if stage == "fetch":
        media = tuple(path for path in existing if path != paths.work_file)
        return RedoImpact(tuple(path for path in existing if path == paths.work_file), media)
    if stage == "separate-stems":
        audio = tuple(sorted(path for path in paths.stems_dir.glob(f"*.{stems.STEM_FORMAT}")))
        return RedoImpact(tuple(path for path in existing), audio)
    if stage in SPLIT_STAGES:
        children = tuple(path for name in stems.STEM_CHILDREN[SPLIT_STAGES[stage]]
                         if (path := paths.stem_file(name)).is_file())
        return RedoImpact(tuple(existing), children)
    if stage == TRACKS_TRANSCRIPTION_STAGE:
        from zapada.transcription.tracks_transcription import expected_midi_files
        written = [path for path in (*expected_midi_files(paths), paths.midi_dir / "tracks.json") if path.is_file()]
        return RedoImpact(tuple(existing + written), ())
    if stage == "separate-others":
        generated = tuple(sorted((paths.stems_dir / "heads").rglob("*.flac"))) + tuple(
            sorted((paths.stems_dir / "folded").glob("*.flac")))
        return RedoImpact(tuple(existing), generated)
    return RedoImpact(tuple(existing), ())


def backup_outputs(paths: WorkPaths, stage: str, now: datetime | None = None) -> Path | None:
    """Copia lo que `stage` va a reemplazar a Transcripcion/backups/<fecha>-<paso>/, con sus rutas relativas a la
    obra; devuelve la carpeta, o None si no había nada que copiar. Lanza OSError si la copia falla."""
    files = redo_impact(paths, stage).backed_up
    if not files:
        return None
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    target = paths.transcription_dir / BACKUP_DIR_NAME / f"{stamp}-{stage}"
    for path in files:
        destination = target / path.relative_to(paths.root)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    return target


def local_source(document: dict) -> Path | None:
    """El archivo local de origen de una obra (source_url file://), o None si vino de una URL web."""
    parsed = urlparse(str(document.get("source_url", "")))
    return Path(unquote(parsed.path)) if parsed.scheme == "file" else None


def stage_arguments(stage: str, paths: WorkPaths, document: dict, is_redo: bool) -> list[str]:
    """Argumentos del CLI para correr un paso de la obra. import-score necesita el archivo de la partitura y lo arma la app."""
    if stage == "fetch":
        source = local_source(document)
        arguments = ["fetch", str(source) if source else str(document["source_url"]), str(paths.root),
                     "--title", str(document.get("title") or paths.root.name)]
        if not is_video_wanted(document):
            arguments.append("--audio-only")
        if not is_lyrics_wanted(document):
            arguments.append("--no-lyrics")
        return arguments + (["--force"] if is_redo else [])
    if stage == "import-score":
        raise CodedError("score-file-required")
    if stage == TRACKS_TRANSCRIPTION_STAGE and is_redo:
        return [stage, str(paths.root), "--redo"]
    return [stage, str(paths.root)]


def read_work_document(paths: WorkPaths) -> dict:
    """obra.json como diccionario; vacío si la obra todavía no lo tiene."""
    if not paths.work_file.is_file():
        return {}
    return json.loads(paths.work_file.read_text(encoding="utf-8"))


def read_stored_mode_document(paths: WorkPaths) -> dict:
    """Un documento con el `mode` de la obra para `modes.read_mode`: el de obra.json o, si todavía no existe (el
    fetch sigue con el video), el que dejó la detección en su archivo pendiente."""
    document = read_work_document(paths)
    if "mode" in document or not paths.pending_mode_file.is_file():
        return document
    return {**document, "mode": json.loads(paths.pending_mode_file.read_text(encoding="utf-8"))}


def record_mode(paths: WorkPaths, choice: ModeChoice) -> None:
    """Guarda el modo en obra.json; sin obra.json todavía (la detección corre mientras el fetch baja el video) lo deja
    en el archivo pendiente, que `fold_pending_mode` pasa a obra.json cuando el fetch lo escribe."""
    if paths.work_file.is_file():
        update_work_document(paths, lambda document: document.update(mode=choice.to_payload()))
        paths.pending_mode_file.unlink(missing_ok=True)
        return
    temporary = paths.pending_mode_file.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(choice.to_payload(), indent=2) + "\n", encoding="utf-8")
    temporary.replace(paths.pending_mode_file)
    fold_pending_mode(paths)


def fold_pending_mode(paths: WorkPaths) -> None:
    """Pasa el modo pendiente a obra.json si ya existe. Lo llaman el fetch después de escribirlo y `record_mode`
    después de dejar el pendiente (si obra.json apareció entre medio, ninguno de los 2 pierde el modo)."""
    if not paths.work_file.is_file() or not paths.pending_mode_file.is_file():
        return
    payload = json.loads(paths.pending_mode_file.read_text(encoding="utf-8"))
    update_work_document(paths, lambda document: document.update(mode=payload))
    paths.pending_mode_file.unlink(missing_ok=True)


def record_lyrics_language(paths: WorkPaths, language: str | None) -> None:
    """Fija el idioma de la letra en obra.json (`lyrics_language`), o lo quita con None para que Whisper lo detecte.
    Lanza CodedError si la obra no tiene obra.json."""
    def apply(document: dict) -> None:
        if language:
            document[LYRICS_LANGUAGE_KEY] = language
        else:
            document.pop(LYRICS_LANGUAGE_KEY, None)
    update_work_document(paths, apply)


def update_work_document(paths: WorkPaths, change: Callable[[dict], None]) -> None:
    """Lee obra.json del disco, le aplica `change` y lo guarda (a un temporal que se renombra), sin pisar lo que otro
    escribió antes. Lanza CodedError si la obra no tiene obra.json."""
    if not paths.work_file.is_file():
        raise CodedError("work-file-missing", path=str(paths.work_file))
    document = read_work_document(paths)
    change(document)
    temporary = paths.work_file.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(paths.work_file)
