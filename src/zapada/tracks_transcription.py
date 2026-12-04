"""Etapa transcribe-tracks: las notas de todas las pistas con sonido, después de toda la separación.

`./run.sh transcribe-tracks <obra> [--redo]` transcribe cada parte que lista el menú Parte (zapada.parts) y se puede
transcribir: el piano con Transkun (sus notas de siempre, `piano-stem.notes.json`, las que lee la partitura), la
batería por golpes sobre sus 6 piezas y el resto con el motor de su familia (track_notes.ENGINE_BY_FAMILY), cada una
con la ficha de Part.instrument. Las unidades curadas de Otros reemplazan a la pista `other` (ya la cubren); sin
curación, se transcribe `other` entera.

Cada parte es un grupo del plan (`track:<parte>`) con sus pasos de siempre prefijados por la parte
(`bass:transcribe`), y avisa con un evento `subject` qué instrumento lee y con qué motor. Las partes con Transkun
(GPU) van de a una en este hilo; las de CPU (SwiftF0, Basic Pitch, golpes) corren a la par en CPU_PARALLEL_PARTS
hilos. Sin --redo, una parte que ya tiene notas se salta. Si una parte falla, las demás siguen y el trabajo sale
con error al final (la partitura espera las notas de todas).
"""
from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError, ErrorInfo, run_cli
from zapada.note_presence import BLEED_SOURCES
from zapada.parts import MIX_PART, Part, available_parts
from zapada.pipeline import PIANO_STEM_SOURCE, TRACKS_TRANSCRIPTION_STAGE
from zapada.progress import PlannedStep, ProgressReporter, parse_line
from zapada.stems import OTHERS_STEM, PIANO_STEM
from zapada.track_notes import (DRUM_HITS, TRANSKUN, is_curated_unit, track_midi_file, track_notes_file,
                                transcription_engine)
from zapada.track_transcription import build_plan, find_instrument, transcribe_track
from zapada.work import WorkPaths

logger = logging.getLogger(__name__)

STAGE_ID = TRACKS_TRANSCRIPTION_STAGE
GROUP_PREFIX = "track:"
STEP_SEPARATOR = ":"
# Los pasos del piano son los de engines/transkun/transcribe_audio.py, más write-midi que informa su run.sh.
PIANO_STEPS = (("load-model", 2), ("read-audio", 1), ("transcribe", 30), ("write-notes", 1), ("write-midi", 1))
TRANSKUN_RUNNER = Path(__file__).resolve().parents[2] / "engines" / "transkun" / "run.sh"
# Partes de CPU a la vez. Medido en docs/app.md ("Transcribir las notas"): cada motor de CPU ya usa varios núcleos.
# La cola (modo automático) la cambia con ZAPADA_TRACK_PARTS según los núcleos y la RAM libres (resource_budget).
CPU_PARALLEL_PARTS = 3
PARTS_ENV = "ZAPADA_TRACK_PARTS"
ENGINE_DETAIL_LINES = 20


@dataclass(frozen=True)
class TrackJob:
    """Una parte a transcribir: la del menú Parte y el motor que la lee."""

    part: Part
    engine: str

    @property
    def key(self) -> str:
        return self.part.track

    @property
    def is_piano(self) -> bool:
        return self.part.track == PIANO_STEM

    @property
    def is_gpu(self) -> bool:
        return self.engine == TRANSKUN


class PartReporter(ProgressReporter):
    """Los eventos de una parte, con sus pasos prefijados por la parte (`bass:transcribe`). El plan de cada parte ya
    salió en el plan conjunto, así que el suyo propio se descarta. Escribe por el reportero del trabajo y comparte su
    candado: las partes que corren a la par no mezclan líneas."""

    def __init__(self, parent: ProgressReporter, key: str) -> None:
        super().__init__(parent.stream, parent.clock)
        self.parent = parent
        self.key = key

    def _write(self, event: dict) -> None:
        if event["event"] == "plan":
            return
        if "step" in event:
            event = {**event, "step": part_step(self.key, event["step"])}
        self.parent._write(event)


def part_step(key: str, step: str) -> str:
    return f"{key}{STEP_SEPARATOR}{step}"


def part_group(key: str) -> str:
    return f"{GROUP_PREFIX}{key}"


def part_engine(part: Part) -> str | None:
    """El motor de la parte: Transkun para el piano, golpes para la batería, el de la familia para el resto; None si
    su ficha no se puede transcribir o no existe."""
    if part.track == PIANO_STEM:
        return TRANSKUN
    try:
        return transcription_engine(find_instrument(part.instrument))
    except CodedError as error:
        logger.warning("La parte %s no se transcribe: %s", part.track, error)
        return None


def select_jobs(work_root: Path) -> list[TrackJob]:
    """Las partes que transcribe la etapa, en el orden del menú Parte. Sin separación no hay ninguna (la mezcla es de
    transcribe-audio)."""
    parts = available_parts(work_root)
    if parts and parts[0].track == MIX_PART:
        return []
    has_curated_units = any(is_curated_unit(part.track) for part in parts)
    jobs = []
    for part in parts:
        if not part.can_transcribe or (has_curated_units and part.track == OTHERS_STEM):
            continue
        engine = part_engine(part)
        if engine is not None:
            jobs.append(TrackJob(part, engine))
    return jobs


def select_jobs_or_none(paths: WorkPaths) -> list[TrackJob]:
    """Como select_jobs, pero con tracks.json o curation.json rotos no hay partes (el estado del paso no puede
    romper la ventana; el trabajo, al correr, sí falla con el error)."""
    try:
        return select_jobs(paths.root)
    except CodedError as error:
        logger.warning("No se pueden listar las partes de %s: %s", paths.root, error)
        return []


def job_notes_file(paths: WorkPaths, job: TrackJob) -> Path:
    return paths.notes_file(PIANO_STEM_SOURCE) if job.is_piano else track_notes_file(paths, job.key)


def job_midi_file(paths: WorkPaths, job: TrackJob) -> Path:
    return paths.midi_file(PIANO_STEM_SOURCE) if job.is_piano else track_midi_file(paths, job.key)


def expected_notes_files(paths: WorkPaths) -> list[Path]:
    """Las notas que deja la etapa, una por parte: el paso está hecho cuando están todas."""
    return [job_notes_file(paths, job) for job in select_jobs_or_none(paths)]


def expected_midi_files(paths: WorkPaths) -> list[Path]:
    return [job_midi_file(paths, job) for job in select_jobs_or_none(paths)]


def job_steps(job: TrackJob) -> list[tuple[str, float]]:
    if job.is_piano:
        return list(PIANO_STEPS)
    return [(step.id, step.weight) for step in build_plan(job.engine == DRUM_HITS)]


def build_combined_plan(jobs: list[TrackJob]) -> list[PlannedStep]:
    return [PlannedStep(part_step(job.key, step), weight, part_group(job.key))
            for job in jobs for step, weight in job_steps(job)]


def run_piano(work_root: Path, reporter: ProgressReporter) -> None:
    """Las notas del piano separado con el mismo runner de transcribe-piano-stem, reenviando sus eventos."""
    current_step, has_failed = PIANO_STEPS[0][0], False
    last_lines: deque[str] = deque(maxlen=ENGINE_DETAIL_LINES)
    with subprocess.Popen([str(TRANSKUN_RUNNER), str(work_root), PIANO_STEM_SOURCE], stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, env=os.environ.copy()) as engine:
        for line in engine.stdout:
            event = parse_line(line)
            if event is None:
                sys.stdout.write(line)
                last_lines.append(line.rstrip())
                continue
            reporter.forward(event)
            if event.get("event") == "start":
                current_step = event["step"]
            has_failed = has_failed or event.get("event") == "fail"
    if engine.returncode != 0:
        if not has_failed:
            reporter.fail(current_step, CodedError("pitch-engine-failed", "\n".join(last_lines),
                                                   exit_code=engine.returncode).info)
        raise CodedError("pitch-engine-failed", exit_code=engine.returncode)


def transcribe_job(work_root: Path, job: TrackJob, reporter: ProgressReporter) -> None:
    part_reporter = PartReporter(reporter, job.key)
    if job.is_piano:
        run_piano(work_root, part_reporter)
    else:
        transcribe_track(work_root, job.key, job.part.instrument, part_reporter)


def run_job(work_root: Path, job: TrackJob, reporter: ProgressReporter) -> str:
    """Transcribe una parte; devuelve vacío si salió bien o el error (ya informado como fail de su paso)."""
    try:
        transcribe_job(work_root, job, reporter)
    except CodedError as error:
        return str(error)
    except Exception as error:
        logger.exception("Falló la transcripción de la parte %s", job.key)
        reporter.fail(part_step(job.key, job_steps(job)[0][0]), ErrorInfo.from_exception(error))
        return str(error)
    return ""


def transcribe_tracks(work_root: Path, reporter: ProgressReporter, is_redo: bool = False,
                      cpu_parallel_parts: int = CPU_PARALLEL_PARTS) -> dict[str, str]:
    """Transcribe todas las partes y devuelve los errores por parte (vacío si salieron todas)."""
    paths = WorkPaths(Path(work_root))
    jobs = select_jobs(paths.root)
    reporter.plan(build_combined_plan(jobs))
    pending = []
    for job in jobs:
        reporter.subject(part_step(job.key, job_steps(job)[0][0]), "instrument", [job.part.instrument],
                         engine=job.engine)
        if not is_redo and job_notes_file(paths, job).is_file():
            for step, _ in job_steps(job):
                reporter.skip(part_step(job.key, step))
            continue
        pending.append(job)
    # Una parte que sangra de otra (los coros de la voz principal) usa las notas de esa en su umbral de presencia:
    # va después en la cola y la espera. La cola es FIFO y las madres entran antes, así que nadie espera a una parte
    # que no arrancó.
    pending.sort(key=lambda job: job.key in BLEED_SOURCES)
    finished = {job.key: Future() for job in pending}

    def run_after_source(job: TrackJob) -> str:
        source = BLEED_SOURCES.get(job.key)
        if source in finished:
            finished[source].result()
        try:
            return run_job(paths.root, job, reporter)
        finally:
            finished[job.key].set_result(None)

    errors: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=max(1, cpu_parallel_parts)) as pool:
        futures = {job.key: pool.submit(run_after_source, job) for job in pending if not job.is_gpu}
        for job in pending:
            if job.is_gpu:
                errors[job.key] = run_after_source(job)
        for key, future in futures.items():
            errors[key] = future.result()
    return {key: error for key, error in errors.items() if error}


def parts_from_environment() -> int:
    """Partes de CPU a la vez: las que pide la cola en ZAPADA_TRACK_PARTS, o CPU_PARALLEL_PARTS si no dice."""
    value = os.environ.get(PARTS_ENV, "")
    return int(value) if value.isdigit() and int(value) > 0 else CPU_PARALLEL_PARTS


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=STAGE_ID, description="Transcribe las notas de todas las pistas separadas")
    parser.add_argument("work", type=Path, help="carpeta de la obra")
    parser.add_argument("--redo", action="store_true", help="vuelve a transcribir las partes que ya tienen notas")
    options = parser.parse_args(arguments)
    errors = transcribe_tracks(options.work, ProgressReporter(), options.redo, parts_from_environment())
    for key, error in errors.items():
        logger.error("Falló la parte %s: %s", key, error)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(run_cli(lambda: main(sys.argv[1:])))
