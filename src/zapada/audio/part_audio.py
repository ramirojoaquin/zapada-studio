"""MIDI audio of each transcribed part (docs/app.md, "Sound of each instrument"; docs/formats.md, "Renders of the
parts"): the active notes of each lane are rendered with the sound of its sheet (zapada.audio.instrument_sounds) to a
FLAC next to its stems, with the same rate and the same length, so the mixer adds them as one more track.

The render stays in the cache `midi/renders/<source>.<key>.flac`; the key sums up everything that changes the audio (the
notes, which rewrite the Sensibilidad and the Motor; the sound; the track's audio, which the level is matched to), so an
old render is never used and is deleted when replaced. It is used as a command (`zapada-studio render-parts <work>`) so
the app runs it in the background: several parts at once, each a sfizz or FluidSynth subprocess. Without Qt."""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import mido
import numpy
import soundfile

from zapada.audio.instrument_sounds import (
    PIANO_SAMPLED_SOUND,
    ResolvedSound,
    instrument_sound,
    missing_sound_pack,
    resolve_sound,
    sampled_note,
    stage_sfz,
)
from zapada.audio.mix_state import load_mix_state
from zapada.audio.soundfont import (
    PEAK_TARGET,
    build_fluidsynth_command,
    build_sfizz_command,
    failure_code,
    find_sfizz_render,
    find_soundfont_file,
    run_renderer,
)
from zapada.audio.soundfont import SAMPLE_RATE as FLUIDSYNTH_SAMPLE_RATE
from zapada.audio.track_tree import GroupKind
from zapada.errors import CodedError
from zapada.instruments.percussion_sounds import playback_note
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
from zapada.transcription.track_notes import DRUM_TRACK, derived_notes, track_source
from zapada.works.multitrack import build_lanes
from zapada.works.parts import REASON_DERIVED, Part, available_parts
from zapada.works.view_state import VIEW_FILE_NAME, ViewStateError, read_view_file
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

# Part of the render key: it goes up when how a part is rendered changes (the MIDI, the commands, the level). 2: the
# Karoryfer sample folder is relative, so the renders made silent by a space in the sounds path are made again.
RENDER_VERSION = 2
RENDERS_DIR_NAME = "renders"
RENDER_SUFFIX = ".flac"
KEY_LENGTH = 16
STEP_ID = "render-parts"
# Measured in docs/app.md ("Sound of each instrument"): each render is a single-core process; FluidSynth uses 66 MB
# and sfizz with a large SFZ 700 MB (the piano) to 1.5 GB (the Caveman Cosmonaut synthesizer). With 4 at a time the
# whole work's render is dominated by the longest part and cores stay free for the app and for whatever the person has
# open.
DEFAULT_WORKERS = 4
MAX_WORKERS = 6
WORKERS_ENV = "ZAPADA_RENDER_PARTS"
RENDER_RAM_MB = 1600
# The catalog family the sound of a track derived from the drums is chosen in.
PERCUSSION_FAMILY = "percussion"
# The render is matched in RMS to its track's audio; if the track is almost mute this level is used (-20 dBFS).
FALLBACK_RMS = 0.1
SILENCE_RMS = 1e-5


@dataclass(frozen=True)
class NotePart:
    """A part with notes that can be listened to in MIDI: its track (the mixer's key), its note source, the sheet and
    the family of its curated unit (with which the sound is chosen) and the track's audio, from which the render takes
    rate, length and level (None if the track has no audio on disk)."""

    track: str
    source: str
    notes_file: Path
    instrument: str
    family: str
    reference_audio: Path | None
    sound_id: str = ""  # the catalog instrument whose sound the person chose for the track; "" = its own
    # A track whose notes are the drums' of its lanes (a drum piece, a DrumSep track of percussion, a percussion
    # instrument): `notes_file` is the drums' and `read_part_notes` keeps its own (track_notes.derived_notes).
    is_derived: bool = False
    lanes: tuple[str, ...] = ()
    is_beside_kit: bool = False


def read_part_notes(part: NotePart) -> tuple[list[dict], list[dict]]:
    """The notes and sustain pedal spans of a part; a derived track keeps only its lanes' notes, without pedal. Raises
    CodedError if the notes file is broken."""
    notes, pedal = read_notes_file(part.notes_file)
    if part.is_derived:
        return derived_notes(notes, part.track, part.is_beside_kit, part.lanes), []
    return notes, pedal


def read_as_instruments(paths: WorkPaths) -> dict[str, str]:
    """Track to the instrument it is read as ("View as" in view.json): its notes sound with that instrument. A view.json
    that cannot be read leaves every part with its own instrument."""
    try:
        return dict(read_view_file(paths.transcription_dir / VIEW_FILE_NAME).read_as)
    except ViewStateError as error:
        logger.error("Could not read the view of %s, the parts sound with their own instrument: %s", paths.root, error)
        return {}


def read_chosen_sounds(paths: WorkPaths) -> dict[str, str]:
    """Track to the sound the person chose for it ("Change sound" in the mixer, saved in the work's mix). A mix that
    cannot be read leaves every part with the sound of its instrument."""
    try:
        return {track: settings.sound for track, settings in load_mix_state(paths).tracks.items() if settings.sound}
    except CodedError as error:
        logger.error("Could not read the mix of %s, the parts sound with their own instrument: %s", paths.root, error)
        return {}


def list_note_parts(work_root: Path) -> list[NotePart]:
    """The parts of the lanes that already have notes, each with the instrument it is read as (the sound of the
    synthesized notes follows "View as"; the separated audio stays). Raises CodedError if stems.json, tracks.json or
    curation.json are broken."""
    paths = WorkPaths(Path(work_root))
    parts = available_parts(paths.root, with_groups=True)
    read_as = read_as_instruments(paths)
    chosen_sounds = read_chosen_sounds(paths)
    families = {part.track: part.family for part in parts}
    lanes = [NotePart(lane.track, lane.notes_source, paths.notes_file(lane.notes_source),
                      read_as.get(lane.track, lane.instrument),
                      families.get(lane.track, ""), lane.audio_file, chosen_sounds.get(lane.track, ""))
             for lane in build_lanes(paths.root, parts) if lane.has_notes]
    # A section's lines are not lanes, but their MIDI sounds in their place in the mixer (and completes a section when
    # Play along chooses a line that is not clean).
    lines = [NotePart(part.track, part.notes_source, paths.notes_file(part.notes_source),
                      read_as.get(part.track, part.instrument), part.family,
                      line_audio_file(paths, part.section, part.line), chosen_sounds.get(part.track, ""))
             for part in parts if part.line and part.has_notes]
    return lanes + lines + derived_note_parts(paths, parts, read_as, chosen_sounds)


def derived_note_parts(paths: WorkPaths, parts: list[Part], read_as: dict[str, str],
                       chosen_sounds: dict[str, str]) -> list[NotePart]:
    """The tracks whose notes are the drums' (drum pieces, DrumSep tracks of percussion, percussion instruments) as
    parts of their own, so each one can sound as MIDI alone with the drum sound: from the drums' notes, kept by its
    lanes. Its level is matched to its own audio, or to the fallback level when its sound is inside the drums'."""
    drums = next((part for part in parts if part.track == DRUM_TRACK), None)
    if drums is None or not drums.has_notes or not paths.notes_file(drums.notes_source).is_file():
        return []
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    is_beside_kit = drums.node is not None and drums.node.group_kind == GroupKind.DRUM_KIT
    derived = []
    for part in parts:
        node = part.node
        if part.reason != REASON_DERIVED or node is None or not node.has_notes:
            continue
        entry = manifest.entry(part.track) if manifest is not None and not node.is_shared else None
        audio = paths.stems_dir / entry.file if entry is not None else None
        derived.append(NotePart(part.track, track_source(part.track), paths.notes_file(drums.notes_source),
                                read_as.get(part.track, part.instrument or ""), PERCUSSION_FAMILY,
                                audio if audio is not None and audio.is_file() else None,
                                chosen_sounds.get(part.track, ""), is_derived=True, lanes=node.lanes,
                                is_beside_kit=is_beside_kit))
    return derived


def missing_sound_packs(parts: list[NotePart]) -> list[str]:
    """The sound packs (ids) the parts would sound with, as they are read, that are not downloaded yet; until then they
    sound with their General MIDI program."""
    packs: list[str] = []
    for part in parts:
        pack = missing_sound_pack(sounding_instrument(part), part.family)
        if pack is not None and pack.id not in packs:
            packs.append(pack.id)
    return packs


def renders_dir(paths: WorkPaths) -> Path:
    return paths.midi_dir / RENDERS_DIR_NAME


def mix_sample_rate(paths: WorkPaths) -> int:
    """The stems' rate (the mixer's); without stems.json, FluidSynth's."""
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    return manifest.sample_rate if manifest is not None else FLUIDSYNTH_SAMPLE_RATE


def _file_stamp(path: Path | None) -> str:
    if path is None or not path.is_file():
        return "-"
    status = path.stat()
    return f"{status.st_size}:{status.st_mtime_ns}"


def render_key(part: NotePart, sound: ResolvedSound, sample_rate: int) -> str:
    """Render key: it changes if the notes (the file's bytes), the sound (and the file that provides it), the rate or
    the track's audio change."""
    digest = hashlib.sha256()
    for piece in (str(RENDER_VERSION), sound.describe(), _file_stamp(sound.sfz), _file_stamp(find_soundfont_file()),
                  str(sample_rate), _file_stamp(part.reference_audio)):
        digest.update(piece.encode())
        digest.update(b"\0")
    if part.is_derived:
        digest.update(f"{part.track}:{','.join(part.lanes)}:{part.is_beside_kit}".encode())
        digest.update(b"\0")
    digest.update(part.notes_file.read_bytes())
    return digest.hexdigest()[:KEY_LENGTH]


def render_path(paths: WorkPaths, part: NotePart, key: str) -> Path:
    return renders_dir(paths) / f"{part.source}.{key}{RENDER_SUFFIX}"


def stale_renders(paths: WorkPaths, part: NotePart, current: Path) -> list[Path]:
    """The renders of the same source with another key (the notes or the sound changed)."""
    folder = renders_dir(paths)
    if not folder.is_dir():
        return []
    prefix = f"{part.source}."
    return [path for path in folder.iterdir()
            if path != current and path.name.startswith(prefix) and path.suffix == RENDER_SUFFIX
            and path.name.count(".") == part.source.count(".") + 2]


def sounding_instrument(part: NotePart) -> str:
    """The catalog instrument whose sound the part is heard with: the one chosen for the track if the part can take it
    (an unpitched percussion part only takes kits and a pitched one never a kit), its own instrument otherwise."""
    if not part.sound_id:
        return part.instrument
    is_kit = instrument_sound(part.sound_id, part.family).is_percussion
    return part.sound_id if is_kit == instrument_sound(part.instrument, part.family).is_percussion else part.instrument


def resolve_part_sound(part: NotePart) -> ResolvedSound:
    return resolve_sound(sounding_instrument(part), part.family, has_sfizz=find_sfizz_render() is not None)


def current_renders(work_root: Path) -> dict[str, Path]:
    """Track to up-to-date render already on disk; those that are missing or old do not appear."""
    paths = WorkPaths(Path(work_root))
    sample_rate = mix_sample_rate(paths)
    found = {}
    for part in list_note_parts(paths.root):
        path = render_path(paths, part, render_key(part, resolve_part_sound(part), sample_rate))
        if path.is_file():
            found[part.track] = path
    return found


def build_part_midi(notes: list[dict], pedal: list[dict], sound: ResolvedSound) -> mido.MidiFile:
    """MIDI of a part: all its notes on one track, with the sheet's General MIDI program at the start (channel 1) or on
    percussion channel 10. An SFZ ignores the program and receives the notes already fitted to its range (a percussion
    kit, each note on the piece that plays it), plus the sheet's controllers. With General MIDI, a percussion note it
    lacks (Zapada's extension and the unnamed lanes, docs/formats.md "Percussion notes") sounds as its stand-in.
    Without a tempo map: 120 BPM, the notes' seconds come out exact."""
    channel = PERCUSSION_CHANNEL if sound.sound.is_percussion else 0
    if sound.is_sampled:
        notes = [{**note, "pitch": sampled_note(sound.sound, note["pitch"])} for note in notes]
    elif sound.sound.is_percussion:
        notes = [{**note, "pitch": playback_note(note["pitch"])} for note in notes]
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
    """sfizz with the sheet's SFZ if it is installed; otherwise FluidSynth with the system's General MIDI soundfont.
    Raises CodedError if there is nothing to do it with."""
    sfizz_render = find_sfizz_render()
    if sound.sfz is not None and sfizz_render is not None:
        sfz = stage_sfz(sound,
                        scratch) if scratch is not None and sound.sound.sampled != PIANO_SAMPLED_SOUND else sound.sfz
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
    """RMS and length in frames of the track's audio; without audio, the fallback level and free length."""
    if reference is None or not reference.is_file():
        return FALLBACK_RMS, None
    samples, _ = soundfile.read(reference, dtype="float32", always_2d=True)
    level = rms(samples)
    return (level if level > SILENCE_RMS else FALLBACK_RMS), len(samples)


def level_render(samples: numpy.ndarray, target_rms: float, frames: int | None) -> numpy.ndarray:
    """Matches the render's RMS to its track's (so the MIDI mix has the same balance as the stems' one), without
    exceeding the
    -1 dBFS peak, and trims it or pads it with silence to the track's length."""
    if frames is not None:
        if len(samples) > frames:
            samples = samples[:frames]
        elif len(samples) < frames:
            samples = numpy.concatenate([samples, numpy.zeros((frames - len(samples), samples.shape[1]),
                                                              dtype=samples.dtype)])
    level = rms(samples)
    if level <= SILENCE_RMS:
        return samples
    gain = level_gain(level, float(numpy.max(numpy.abs(samples))), target_rms)
    return (samples * gain).astype(numpy.float32)


def level_gain(level: float, peak: float, target_rms: float) -> float:
    """The gain `level_render` gives a render with this RMS and peak (1 if it is silent): its RMS goes to the track's
    without the peak passing PEAK_TARGET. The live voices use it to sound at the level of their render."""
    if level <= SILENCE_RMS:
        return 1.0
    return min(target_rms / level, PEAK_TARGET / peak)


def render_part(paths: WorkPaths, part: NotePart, sample_rate: int) -> Path:
    """Renders a part to its cache FLAC (if it is already there, it does nothing) and deletes the old renders of the
    same source. Returns the path; raises CodedError if the render fails."""
    sound = resolve_part_sound(part)
    final = render_path(paths, part, render_key(part, sound, sample_rate))
    if final.is_file():
        return final
    final.parent.mkdir(parents=True, exist_ok=True)
    notes, pedal = read_part_notes(part)
    with tempfile.TemporaryDirectory(prefix=f"{part.source}.", dir=final.parent) as scratch:
        midi_path, wav_path = Path(scratch) / "part.mid", Path(scratch) / "part.wav"
        build_part_midi(notes, pedal, sound).save(str(midi_path))
        command = build_part_command(sound, midi_path, wav_path, sample_rate, Path(scratch))
        run_renderer(command, wav_path, track=part.track)
        samples, rendered_rate = soundfile.read(wav_path, dtype="float32", always_2d=True)
        if rendered_rate != sample_rate:
            raise CodedError(failure_code(command), f"rendered at {rendered_rate} Hz instead of {sample_rate} Hz",
                             exit_code=0, track=part.track)
        target_rms, frames = reference_level(part.reference_audio)
        partial = Path(scratch) / f"part{RENDER_SUFFIX}"
        soundfile.write(partial, level_render(samples, target_rms, frames), sample_rate, subtype="PCM_16")
        os.replace(partial, final)
    for stale in stale_renders(paths, part, final):
        stale.unlink(missing_ok=True)
    logger.info("Rendered %s with %s: %s", part.track, sound.describe(), final.name)
    return final


def pick_workers(part_count: int, available_ram_mb: int, environ: dict[str, str] | None = None) -> int:
    """How many parts at once: ZAPADA_RENDER_PARTS if set (1 to MAX_WORKERS), otherwise DEFAULT_WORKERS; never more
    than the parts, the cores or the free RAM (RENDER_RAM_MB each, leaving RAM_MARGIN_MB)."""
    configured = (os.environ if environ is None else environ).get(WORKERS_ENV, "")
    wanted = int(configured) if configured.isdigit() else DEFAULT_WORKERS
    by_ram = (available_ram_mb - RAM_MARGIN_MB) // RENDER_RAM_MB
    return max(1, min(wanted, MAX_WORKERS, part_count, os.cpu_count() or 1, by_ram))


def render_parts(work_root: Path, tracks: list[str] | None = None,
                 reporter: ProgressReporter | None = None) -> dict[str, Path]:
    """Renders the requested parts (all those with notes if `tracks` is None), several at once. Returns track to
    render; a part that fails is reported and does not stop the others. Raises CodedError if any failed."""
    paths = WorkPaths(Path(work_root))
    sample_rate = mix_sample_rate(paths)
    parts = [part for part in list_note_parts(paths.root) if tracks is None or part.track in tracks]
    # SFZs take about 10 times longer than FluidSynth: they go first so the work does not wait for one that started
    # last.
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
                logger.error("Could not render %s: %s", part.track, error)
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
    parser = argparse.ArgumentParser(prog="render-parts", description="Renders the MIDI of the parts of a work.")
    parser.add_argument("work", type=Path, help="work folder (the one that holds Transcription/)")
    parser.add_argument("--part", action="append", dest="tracks", help="only this track (can be repeated)")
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
