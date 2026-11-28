"""Pasos del pipeline de una obra: su orden, sus dependencias y su estado leído de los archivos (docs/formats.md).

Es el único lugar del grafo de dependencias: la app lo usa para "correr lo que falta", para explicar por qué un
paso no se puede correr todavía y para saber qué reemplaza "rehacer". El estado sale siempre del disco (qué
salidas existen y sus fechas), nunca de lo que la app recuerda; "corriendo" y "falló" los agrega la app con su cola.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from urllib.parse import unquote, urlparse

from piano_lab.media import MediaKind
from piano_lab.work import WorkPaths

# Hito que fetch avisa (evento "ready") cuando audio.wav está completo: los pasos que solo leen el audio ya pueden correr.
AUDIO_MILESTONE = "audio"
AUDIO_FILE_NAME = "audio.wav"
NOTE_SOURCE_ORDER = ("fused", "audio", "video", "midi")
BACKUP_DIR_NAME = "backups"


class StageStatus(Enum):
    DONE = "done"
    MISSING = "missing"
    OUTDATED = "outdated"
    NOT_APPLICABLE = "not-applicable"


class Resource(Enum):
    """Con qué compite un paso: la cola corre a lo sumo 1 paso de GPU a la vez y unos pocos de CPU/disco."""

    GPU = "gpu"
    CPU = "cpu"


@dataclass(frozen=True)
class Stage:
    """Un paso del pipeline; su id es el comando de run.sh. `needs_only_audio`: de `fetch` solo necesita audio.wav
    (el hito AUDIO_MILESTONE), no la obra completa, así que puede arrancar mientras fetch sigue con el video."""

    id: str
    requires: tuple[str, ...] = ()
    requires_any: tuple[str, ...] = ()
    is_video_only: bool = False
    is_in_remaining: bool = True
    weight: float = 1.0
    resource: Resource = Resource.CPU
    needs_only_audio: bool = False


STAGES: tuple[Stage, ...] = (
    Stage("fetch", is_in_remaining=False, weight=4),
    Stage("transcribe-audio", requires=("fetch",), weight=4, resource=Resource.GPU, needs_only_audio=True),
    Stage("analyze", requires=("fetch",), weight=1, needs_only_audio=True),
    Stage("transcribe-video", requires=("fetch",), is_video_only=True, weight=3),
    Stage("fuse", requires=("transcribe-audio", "transcribe-video"), is_video_only=True, weight=1),
    Stage("score", requires_any=("fuse", "transcribe-audio", "transcribe-video"), weight=3),
    Stage("pdf2midi", requires=("fetch",), is_in_remaining=False, weight=3),
)
STAGES_BY_ID = {stage.id: stage for stage in STAGES}


def prerequisite_stages(stage: str) -> set[str]:
    """Pasos que `stage` necesita directa o indirectamente (`requires` y `requires_any`)."""
    found: set[str] = set()
    frontier = {stage}
    while frontier:
        frontier = {required for current in frontier if current in STAGES_BY_ID
                    for required in (*STAGES_BY_ID[current].requires, *STAGES_BY_ID[current].requires_any)
                    if required not in found}
        found |= frontier
    return found


def pipeline_steps(include_video: bool, kind: MediaKind = MediaKind.VIDEO) -> list[str]:
    """Pasos del pipeline completo en orden: el audio primero para tener piano roll cuanto antes. Una obra MIDI ya
    trae sus notas: solo se analiza su audio."""
    if kind == MediaKind.MIDI:
        return ["analyze"]
    steps = ["transcribe-audio", "analyze"]
    if include_video and kind == MediaKind.VIDEO:
        steps += ["transcribe-video", "fuse"]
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


def score_source(paths: WorkPaths) -> str:
    """La fuente que usa `score` sin argumento: la primera con notas, en el mismo orden que score_cli."""
    return next((source for source in NOTE_SOURCE_ORDER if paths.notes_file(source).is_file()), "")


def stage_files(paths: WorkPaths, stage: str) -> tuple[list[Path], list[Path]]:
    """(salidas, entradas) de un paso; la primera salida es la que dice si el paso está hecho."""
    midi = paths.midi_dir
    if stage == "fetch":
        return [paths.work_file, paths.find_original() or paths.video_dir / "original.mkv", paths.audio_file], []
    if stage == "transcribe-audio":
        return [paths.notes_file("audio"), paths.midi_file("audio")], [paths.audio_file]
    if stage == "analyze":
        return [paths.analysis_dir / "cqt.json", *sorted(paths.analysis_dir.glob("cqt-*.png"))], [paths.audio_file]
    if stage == "transcribe-video":
        return [paths.notes_file("video"), paths.midi_file("video")], [paths.video_dir / "original.mkv"]
    if stage == "fuse":
        return [paths.notes_file("fused"), paths.midi_file("fused")], [paths.notes_file("audio"),
                                                                        paths.notes_file("video")]
    if stage == "score":
        source = score_source(paths) or NOTE_SOURCE_ORDER[0]
        outputs = [paths.score_dir / f"{source}.{suffix}" for suffix in ("musicxml", "pdf", "tempo.json")]
        return outputs, [paths.notes_file(source)]
    if stage == "pdf2midi":
        return [paths.score_dir / "omr.musicxml", paths.score_dir / "omr.pdf", paths.notes_file("omr"),
                midi / "omr.mid"], []
    raise KeyError(f"Paso desconocido: {stage}")


REASON_NOT_VIDEO = "not-video"
REASON_VIDEO_OPTION_OFF = "video-option-off"
REASON_MIDI_NOTES = "midi-notes"
REASON_MIDI_NO_AUDIO = "midi-no-audio"


def not_applicable_reason(paths: WorkPaths, stage: str, includes_video: bool, kind: MediaKind) -> str:
    """Por qué un paso no se puede correr en esta obra ("" si se puede): solo un video tiene notas que caen, un MIDI
    ya trae sus notas y, sin soundfont, tampoco tiene audio que analizar."""
    if STAGES_BY_ID[stage].is_video_only:
        if kind != MediaKind.VIDEO:
            return REASON_NOT_VIDEO
        return "" if includes_video else REASON_VIDEO_OPTION_OFF
    if kind == MediaKind.MIDI and stage == "transcribe-audio":
        return REASON_MIDI_NOTES
    if kind == MediaKind.MIDI and stage == "analyze" and not paths.audio_file.is_file():
        return REASON_MIDI_NO_AUDIO
    return ""


def derive_stage_state(paths: WorkPaths, stage: str, includes_video: bool,
                       kind: MediaKind = MediaKind.VIDEO) -> StageState:
    outputs, inputs = stage_files(paths, stage)
    existing = tuple(path for path in outputs if path.is_file())
    source = score_source(paths) if stage == "score" else ""
    if not outputs[0].is_file():
        reason = not_applicable_reason(paths, stage, includes_video, kind)
        is_provided = reason == REASON_MIDI_NOTES and paths.notes_file("midi").is_file()
        return StageState(stage, StageStatus.NOT_APPLICABLE if reason else StageStatus.MISSING,
                          outputs=existing, note_source=source, is_provided=is_provided, reason=reason)
    produced = outputs[0].stat().st_mtime
    newer = next((path for path in inputs if path.is_file() and path.stat().st_mtime > produced), None)
    return StageState(stage, StageStatus.OUTDATED if newer else StageStatus.DONE,
                      produced_at=datetime.fromtimestamp(produced), outputs=existing, newer_input=newer,
                      note_source=source)


def derive_stage_states(paths: WorkPaths, includes_video: bool,
                        kind: MediaKind = MediaKind.VIDEO) -> dict[str, StageState]:
    """Estado de cada paso leído del disco, en el orden de STAGES."""
    return {stage.id: derive_stage_state(paths, stage.id, includes_video, kind) for stage in STAGES}


def has_video_outputs(paths: WorkPaths) -> bool:
    """Si la obra ya tiene la transcripción de video, se la trata como un video de notas que caen."""
    return paths.notes_file("video").is_file() or paths.notes_file("fused").is_file()


def is_satisfied(stage: str, states: dict[str, StageState], scheduled: set[str]) -> bool:
    return (stage in scheduled or states[stage].is_provided
            or states[stage].status in (StageStatus.DONE, StageStatus.OUTDATED))


def fetch_audio_is_ready(states: dict[str, StageState]) -> bool:
    """audio.wav ya existe aunque fetch siga con el video: fetch lo escribe completo (a un temporal que renombra), así
    que su sola presencia dice que está listo."""
    return any(path.name == AUDIO_FILE_NAME for path in states["fetch"].outputs)


def missing_requirements(stage: str, states: dict[str, StageState], scheduled: set[str]) -> list[str]:
    """Pasos que faltan para poder correr `stage`; con requires_any, todos sus candidatos si no hay ninguno."""
    definition = STAGES_BY_ID[stage]
    missing = [required for required in definition.requires if not is_satisfied(required, states, scheduled)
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
        if not stage.is_in_remaining or state.status != StageStatus.MISSING or stage.id in scheduled:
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
    """Argumentos de run.sh para correr un paso de la obra. pdf2midi necesita el PDF y lo arma la app."""
    if stage == "fetch":
        source = local_source(document)
        arguments = ["fetch", str(source) if source else str(document["source_url"]), str(paths.root),
                     "--title", str(document.get("title") or paths.root.name)]
        return arguments + (["--force"] if is_redo else [])
    if stage == "pdf2midi":
        raise ValueError("pdf2midi necesita el PDF de la partitura")
    return [stage, str(paths.root)]


def read_work_document(paths: WorkPaths) -> dict:
    """obra.json como diccionario; vacío si la obra todavía no lo tiene."""
    if not paths.work_file.is_file():
        return {}
    return json.loads(paths.work_file.read_text(encoding="utf-8"))
