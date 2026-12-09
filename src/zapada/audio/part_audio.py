"""Audio MIDI de cada parte transcripta (docs/app.md, "Sonido de cada instrumento"; docs/formats.md, "Renders de
las partes"): las notas activas de cada carril se renderizan con el sonido de su ficha (zapada.audio.instrument_sounds) a un
FLAC al lado de sus stems, con la misma tasa y el mismo largo, para que el mezclador los sume como una pista más.

El render queda en la caché `midi/renders/<fuente>.<clave>.flac`; la clave resume todo lo que cambia el audio (las
notas, que reescriben la Sensibilidad y el Motor; el sonido; el audio de la pista, con el que se iguala el nivel), así
que un render viejo nunca se usa y se borra al reemplazarlo. Se usa como comando (`zapada-studio render-parts <obra>`) para
que la app lo corra en segundo plano: varias partes a la vez, cada una un subproceso de sfizz o FluidSynth. Sin Qt."""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import mido
import numpy
import soundfile

from zapada.audio.instrument_sounds import PIANO_SAMPLED_SOUND, ResolvedSound, resolve_sound, sampled_note, stage_sfz
from zapada.audio.soundfont import (
    PEAK_TARGET,
    build_fluidsynth_command,
    build_sfizz_command,
    find_sfizz_render,
    find_soundfont_file,
)
from zapada.errors import CodedError, tail_lines
from zapada.progress import ProgressReporter
from zapada.runtime.resource_budget import RAM_MARGIN_MB, read_available_ram_mb
from zapada.separation import stems
from zapada.transcription.notes_io import (
    PERCUSSION_CHANNEL,
    TICKS_PER_BEAT,
    build_note_track,
    build_tempo_track,
    read_notes_file,
)
from zapada.transcription.section_split import line_audio_file
from zapada.works.multitrack import build_lanes
from zapada.works.parts import available_parts
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

# Sube cuando cambia cómo se renderiza (el MIDI, los comandos, el nivel): invalida todos los renders anteriores.
RENDER_VERSION = 2
RENDERS_DIR_NAME = "renders"
RENDER_SUFFIX = ".flac"
KEY_LENGTH = 16
STEP_ID = "render-parts"
# Medido en docs/app.md ("Sonido de cada instrumento"): cada render es un proceso de un solo núcleo; FluidSynth usa
# 66 MB y sfizz con un SFZ grande 700 MB (el piano) a 1,5 GB (el sintetizador Caveman Cosmonaut). Con 4 a la vez el render de toda la obra queda dominado por la
# parte más larga y quedan núcleos libres para la app y para lo que la persona tenga abierto.
DEFAULT_WORKERS = 4
MAX_WORKERS = 6
WORKERS_ENV = "ZAPADA_RENDER_PARTS"
RENDER_RAM_MB = 1600
# El render se iguala en RMS al audio de su pista; si la pista está casi muda se usa este nivel (-20 dBFS).
FALLBACK_RMS = 0.1
SILENCE_RMS = 1e-5


@dataclass(frozen=True)
class NotePart:
    """Una parte con notas que se puede escuchar en MIDI: su pista (la clave del mezclador), su fuente de notas, la
    ficha y la familia de su unidad curada (con las que se elige el sonido) y el audio de la pista, con el que el
    render toma tasa, largo y nivel (None si la pista no tiene audio en disco)."""

    track: str
    source: str
    notes_file: Path
    instrument: str
    family: str
    reference_audio: Path | None


def list_note_parts(work_root: Path) -> list[NotePart]:
    """Las partes de los carriles que ya tienen notas. Lanza CodedError si stems.json, tracks.json o curation.json
    están rotos."""
    paths = WorkPaths(Path(work_root))
    parts = available_parts(paths.root)
    families = {part.track: part.family for part in parts}
    lanes = [NotePart(lane.track, lane.notes_source, paths.notes_file(lane.notes_source), lane.instrument,
                      families.get(lane.track, ""), lane.audio_file)
             for lane in build_lanes(paths.root, parts) if lane.has_notes]
    # Las líneas de una sección no son carriles, pero su MIDI suena en su lugar del mezclador (y completa una sección
    # cuando Yo toco elige una línea que no es limpia).
    lines = [NotePart(part.track, part.notes_source, paths.notes_file(part.notes_source), part.instrument, part.family,
                      line_audio_file(paths, part.section, part.line))
             for part in parts if part.line and part.has_notes]
    return lanes + lines


def renders_dir(paths: WorkPaths) -> Path:
    return paths.midi_dir / RENDERS_DIR_NAME


def mix_sample_rate(paths: WorkPaths) -> int:
    """La tasa de los stems (la del mezclador); sin stems.json, la de FluidSynth."""
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    return manifest.sample_rate if manifest is not None else 44100


def _file_stamp(path: Path | None) -> str:
    if path is None or not path.is_file():
        return "-"
    status = path.stat()
    return f"{status.st_size}:{status.st_mtime_ns}"


def render_key(part: NotePart, sound: ResolvedSound, sample_rate: int) -> str:
    """Clave del render: cambia si cambian las notas (bytes del archivo), el sonido (y el archivo que lo da), la tasa
    o el audio de la pista."""
    digest = hashlib.sha256()
    for piece in (str(RENDER_VERSION), sound.describe(), _file_stamp(sound.sfz), _file_stamp(find_soundfont_file()),
                  str(sample_rate), _file_stamp(part.reference_audio)):
        digest.update(piece.encode())
        digest.update(b"\0")
    digest.update(part.notes_file.read_bytes())
    return digest.hexdigest()[:KEY_LENGTH]


def render_path(paths: WorkPaths, part: NotePart, key: str) -> Path:
    return renders_dir(paths) / f"{part.source}.{key}{RENDER_SUFFIX}"


def stale_renders(paths: WorkPaths, part: NotePart, current: Path) -> list[Path]:
    """Los renders de la misma fuente con otra clave (las notas o el sonido cambiaron)."""
    folder = renders_dir(paths)
    if not folder.is_dir():
        return []
    prefix = f"{part.source}."
    return [path for path in folder.iterdir()
            if path != current and path.name.startswith(prefix) and path.suffix == RENDER_SUFFIX
            and path.name.count(".") == part.source.count(".") + 2]


def resolve_part_sound(part: NotePart) -> ResolvedSound:
    return resolve_sound(part.instrument, part.family, has_sfizz=find_sfizz_render() is not None)


def current_renders(work_root: Path) -> dict[str, Path]:
    """Pista a render al día ya en disco; las que faltan o están viejas no aparecen."""
    paths = WorkPaths(Path(work_root))
    sample_rate = mix_sample_rate(paths)
    found = {}
    for part in list_note_parts(paths.root):
        path = render_path(paths, part, render_key(part, resolve_part_sound(part), sample_rate))
        if path.is_file():
            found[part.track] = path
    return found


def build_part_midi(notes: list[dict], pedal: list[dict], sound: ResolvedSound) -> mido.MidiFile:
    """MIDI de una parte: todas sus notas en una pista, con el programa General MIDI de la ficha al principio (canal
    1) o en el canal 10 de la percusión. Un SFZ ignora el programa y recibe las notas ya acomodadas a su rango, más
    los controladores de la ficha. Sin mapa de tempo: 120 BPM, los segundos de las
    notas quedan exactos."""
    channel = PERCUSSION_CHANNEL if sound.sound.is_percussion else 0
    if sound.is_sampled:
        notes = [{**note, "pitch": sampled_note(sound.sound, note["pitch"])} for note in notes]
    track = build_note_track(notes, [] if sound.sound.is_percussion else pedal, None, channel)
    if sound.is_sampled:
        for control, value in reversed(sound.sound.controllers):
            track.insert(0, mido.Message("control_change", channel=channel, control=control, value=value, time=0))
    if not sound.sound.is_percussion:
        track.insert(0, mido.Message("program_change", channel=channel, program=sound.sound.gm_program, time=0))
    midi = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_BEAT)
    midi.tracks.append(build_tempo_track(None))
    midi.tracks.append(track)
    return midi


def build_part_command(sound: ResolvedSound, midi: Path, output: Path, sample_rate: int,
                       scratch: Path | None = None) -> list[str]:
    """sfizz con el SFZ de la ficha si está instalado; si no, FluidSynth con el soundfont General MIDI del sistema.
    Lanza CodedError si no hay con qué."""
    sfizz_render = find_sfizz_render()
    if sound.sfz is not None and sfizz_render is not None:
        sfz = stage_sfz(sound, scratch) if scratch is not None and sound.sound.sampled != PIANO_SAMPLED_SOUND else sound.sfz
        options = {name: value for name, value in (("polyphony", sound.sound.polyphony),
                                                   ("resampling_quality", sound.sound.resampling_quality)) if value}
        return build_sfizz_command(sfizz_render, sfz, midi, output, sample_rate, **options)
    fluidsynth, soundfont = shutil.which("fluidsynth"), find_soundfont_file()
    if fluidsynth is None:
        raise CodedError("fluidsynth-missing")
    if soundfont is None:
        raise CodedError("soundfont-missing")
    return build_fluidsynth_command(fluidsynth, soundfont, midi, output, sample_rate)


def rms(samples: numpy.ndarray) -> float:
    return float(numpy.sqrt(numpy.mean(numpy.square(samples, dtype=numpy.float64)))) if samples.size else 0.0


def reference_level(reference: Path | None) -> tuple[float, int | None]:
    """RMS y largo en cuadros del audio de la pista; sin audio, el nivel de respaldo y largo libre."""
    if reference is None or not reference.is_file():
        return FALLBACK_RMS, None
    samples, _ = soundfile.read(reference, dtype="float32", always_2d=True)
    level = rms(samples)
    return (level if level > SILENCE_RMS else FALLBACK_RMS), len(samples)


def level_render(samples: numpy.ndarray, target_rms: float, frames: int | None) -> numpy.ndarray:
    """Iguala el RMS del render al de su pista (así la mezcla en MIDI tiene el mismo balance que la de los stems), sin
    pasar el pico de -1 dBFS, y lo recorta o completa con silencio al largo de la pista."""
    if frames is not None:
        if len(samples) > frames:
            samples = samples[:frames]
        elif len(samples) < frames:
            samples = numpy.concatenate([samples, numpy.zeros((frames - len(samples), samples.shape[1]),
                                                              dtype=samples.dtype)])
    level = rms(samples)
    if level <= SILENCE_RMS:
        return samples
    peak = float(numpy.max(numpy.abs(samples)))
    gain = min(target_rms / level, PEAK_TARGET / peak)
    return (samples * gain).astype(numpy.float32)


def render_part(paths: WorkPaths, part: NotePart, sample_rate: int) -> Path:
    """Renderiza una parte a su FLAC de la caché (si ya está, no hace nada) y borra los renders viejos de la misma
    fuente. Devuelve la ruta; lanza CodedError si el render falla."""
    sound = resolve_part_sound(part)
    final = render_path(paths, part, render_key(part, sound, sample_rate))
    if final.is_file():
        return final
    final.parent.mkdir(parents=True, exist_ok=True)
    notes, pedal = read_notes_file(part.notes_file)
    with tempfile.TemporaryDirectory(prefix=f"{part.source}.", dir=final.parent) as scratch:
        midi_path, wav_path = Path(scratch) / "part.mid", Path(scratch) / "part.wav"
        build_part_midi(notes, pedal, sound).save(str(midi_path))
        command = build_part_command(sound, midi_path, wav_path, sample_rate, Path(scratch))
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
        code = "sfizz-failed" if Path(command[0]).name == "sfizz_render" else "fluidsynth-failed"
        if completed.returncode != 0 or not wav_path.is_file():
            raise CodedError(code, tail_lines(completed.stdout + completed.stderr, 3), exit_code=completed.returncode,
                             track=part.track)
        samples, rendered_rate = soundfile.read(wav_path, dtype="float32", always_2d=True)
        if rendered_rate != sample_rate:
            raise CodedError(code, f"salió a {rendered_rate} Hz en vez de {sample_rate} Hz", exit_code=0, track=part.track)
        target_rms, frames = reference_level(part.reference_audio)
        partial = Path(scratch) / f"part{RENDER_SUFFIX}"
        soundfile.write(partial, level_render(samples, target_rms, frames), sample_rate, subtype="PCM_16")
        os.replace(partial, final)
    for stale in stale_renders(paths, part, final):
        stale.unlink(missing_ok=True)
    logger.info("Render de %s con %s: %s", part.track, sound.describe(), final.name)
    return final


def pick_workers(part_count: int, available_ram_mb: int, environ: dict[str, str] | None = None) -> int:
    """Cuántas partes a la vez: ZAPADA_RENDER_PARTS si está (1 a MAX_WORKERS), si no DEFAULT_WORKERS; nunca más que
    las partes, que los núcleos ni que la RAM libre (RENDER_RAM_MB cada una, dejando RAM_MARGIN_MB)."""
    configured = (os.environ if environ is None else environ).get(WORKERS_ENV, "")
    wanted = int(configured) if configured.isdigit() else DEFAULT_WORKERS
    by_ram = (available_ram_mb - RAM_MARGIN_MB) // RENDER_RAM_MB
    return max(1, min(wanted, MAX_WORKERS, part_count, os.cpu_count() or 1, by_ram))


def render_parts(work_root: Path, tracks: list[str] | None = None,
                 reporter: ProgressReporter | None = None) -> dict[str, Path]:
    """Renderiza las partes pedidas (todas las que tienen notas si `tracks` es None), varias a la vez. Devuelve pista
    a render; una parte que falla se informa y no corta a las demás. Lanza CodedError si falló alguna."""
    paths = WorkPaths(Path(work_root))
    sample_rate = mix_sample_rate(paths)
    parts = [part for part in list_note_parts(paths.root) if tracks is None or part.track in tracks]
    # Los SFZ tardan unas 10 veces más que FluidSynth: van primero para que la obra no espere a uno que arrancó último.
    parts.sort(key=lambda part: not resolve_part_sound(part).is_sampled)
    if reporter is not None:
        reporter.start(STEP_ID)
    rendered: dict[str, Path] = {}
    failures: list[CodedError] = []
    with ThreadPoolExecutor(max_workers=pick_workers(len(parts), read_available_ram_mb())) as pool:
        futures = {pool.submit(render_part, paths, part, sample_rate): part for part in parts}
        for future in as_completed(futures):
            part = futures[future]
            try:
                rendered[part.track] = future.result()
            except CodedError as error:
                logger.error("No se pudo renderizar %s: %s", part.track, error)
                failures.append(error)
            if reporter is not None:
                reporter.update(STEP_ID, len(rendered) + len(failures), len(parts), "tracks")
    if reporter is not None:
        if failures:
            reporter.fail(STEP_ID, failures[0].info)
        else:
            reporter.done(STEP_ID)
    if failures:
        raise failures[0]
    return rendered


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="render-parts", description="Renderiza el MIDI de las partes de una obra.")
    parser.add_argument("work", type=Path, help="carpeta de la obra (la que tiene Transcripcion/)")
    parser.add_argument("--part", action="append", dest="tracks", help="solo esta pista (se puede repetir)")
    options = parser.parse_args(arguments)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    reporter = ProgressReporter()
    try:
        rendered = render_parts(options.work, options.tracks, reporter)
    except CodedError as error:
        logger.error("render-parts: %s", error)
        return 1
    for track, path in sorted(rendered.items()):
        print(f"{track}\t{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
