"""What sounds in an export of a work: the mixed tracks with their gains, pans and equalizers (or the original audio
alone) and the stretch to render, with the speed and pitch of the player. Shared by the video export and the audio
export; neither loads Qt."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from zapada.audio.equalizer import EqChain
from zapada.audio.mix_pipeline import mix_speed
from zapada.audio.mix_proxy import add_part_sources, mix_source_paths
from zapada.audio.mix_state import (
    NO_CURATION,
    ORIGINAL_SOURCE,
    TrackSource,
    is_original_mix,
    load_mix_state,
    midi_tracks,
    playback_mix,
    recorded_state,
    sung_tracks,
)
from zapada.errors import CodedError
from zapada.separation.curated_tracks import CuratedTracks, read_current_curated_tracks
from zapada.separation.grouping import read_grouping_settings
from zapada.separation.stems import OTHERS_STEM, read_manifest_or_none
from zapada.works.work import WorkPaths


@dataclass(frozen=True)
class AudioRequest:
    """What the person asks of the sound: with None, the range is the whole work and the mix is the saved one."""

    start_seconds: float | None = None
    end_seconds: float | None = None
    speed: float = 1.0
    pitch_semitones: int = 0
    # Fine tuning (cents and reference A) in semitones: it only moves the audio.
    fine_semitones: float = 0.0
    is_coupled: bool = False
    gains: dict[str, float] | None = None
    pans: dict[str, float] | None = None
    equalizers: dict[str, EqChain] | None = None
    is_original_audio: bool = False


@dataclass(frozen=True)
class AudioPlan:
    """The mix of an export: the files and their gains (or the original audio alone) and the stretch to render."""

    source_paths: dict[str, str]
    gains: dict[str, float]
    pans: dict[str, float]
    sample_rate: int
    total_frames: int
    start_frame: int
    end_frame: int
    speed: float
    pitch_semitones: int
    is_coupled: bool
    output_frames: int
    fine_semitones: float = 0.0
    equalizers: dict[str, EqChain] = field(default_factory=dict)


def read_shown_curation(paths: WorkPaths, stem_names: tuple[str, ...]) -> CuratedTracks | None:
    """The curated tracks as the mixer shows them, with the person's grouping settings (a joined family is one
    source); None without an Other track."""
    if OTHERS_STEM not in stem_names:
        return None
    return read_current_curated_tracks(paths.curation_file, read_grouping_settings())


def saved_mix(paths: WorkPaths, stem_names: tuple[str, ...]) -> tuple[dict[str, float], dict[str, float],
                                                                     dict[str, EqChain]] | None:
    """The gains, pans and equalizers of the mixer state saved in work.json (as the player builds them); None if the
    original sounds."""
    curated = read_shown_curation(paths, stem_names)
    curated_mix = curated.mix() if curated is not None else NO_CURATION
    state = load_mix_state(paths)
    names = stem_names
    present = {*names, *curated_mix.parents}
    state.tracks = {name: settings for name, settings in state.tracks.items() if name in present}
    if state.your_part.track not in (None, *present):
        state.your_part.track = None
    renders = _part_renders(paths, state, names, curated_mix)
    sung = [track for track in names if paths.sung_track_file(track).is_file()]
    silenced = midi_tracks(state, names, renders, curated_mix) | sung_tracks(state, sung)
    if is_original_mix(recorded_state(state, silenced), stem_names, curated_mix):
        return None
    return playback_mix(state, names, renders, curated_mix, sung)


def _part_renders(paths: WorkPaths, state, stem_names, curated_mix) -> dict[str, Path]:
    """The up-to-date MIDI renders of the work, only if some track of the saved mix has the MIDI source."""
    if all(settings.source != TrackSource.MIDI for settings in state.tracks.values()):
        return {}
    from zapada.audio.part_audio import current_renders  # loads soundfile and mido: only with a MIDI track

    return current_renders(paths.root)


def plan_audio(request: AudioRequest, paths: WorkPaths) -> AudioPlan:
    """Where the sound comes from: the tracks with their gains (the mix) or the original audio through the same
    pipeline."""
    # soundfile loads libsndfile: only the processes that plan an export need it.
    import soundfile

    manifest = read_manifest_or_none(paths.stems_manifest_file)
    stem_names = () if manifest is None else tuple(
        stem.name for stem in manifest.stems if (paths.stems_dir / stem.file).is_file())
    if request.is_original_audio or not stem_names:
        mix = None
    elif request.gains is not None:
        mix = (request.gains, request.pans or {}, request.equalizers or {})
    else:
        mix = saved_mix(paths, stem_names)
    if mix is not None:
        gains, pans, eqs = mix
        curated = read_shown_curation(paths, stem_names)
        source_paths = add_part_sources(mix_source_paths(paths, manifest, curated), paths, gains)
        sample_rate = manifest.sample_rate
        total_frames = max((soundfile.info(path).frames for path in source_paths.values()), default=0)
    else:
        if not paths.audio_file.is_file():
            raise CodedError("export-no-audio")
        info = soundfile.info(str(paths.audio_file))
        source_paths, gains, pans, eqs = {ORIGINAL_SOURCE: str(paths.audio_file)}, {ORIGINAL_SOURCE: 1.0}, {}, {}
        sample_rate, total_frames = info.samplerate, info.frames
    if total_frames <= 0:
        raise CodedError("export-no-audio")
    duration = total_frames / sample_rate
    start = 0.0 if request.start_seconds is None else request.start_seconds
    end = duration if request.end_seconds is None else min(request.end_seconds, duration)
    if start < 0 or end - start <= 0:
        raise CodedError("export-range-invalid", start=round(start, 2), end=round(end, 2))
    speed = mix_speed(request.speed, request.pitch_semitones + request.fine_semitones, request.is_coupled)
    start_frame, end_frame = round(start * sample_rate), round(end * sample_rate)
    return AudioPlan(source_paths, {name: float(gains.get(name, 0.0)) for name in source_paths},
                     {name: float(pans.get(name, 0.0)) for name in source_paths}, sample_rate,
                     total_frames, start_frame, end_frame, request.speed, request.pitch_semitones, request.is_coupled,
                     round((end_frame - start_frame) / speed), request.fine_semitones,
                     {name: eqs[name] for name in source_paths if eqs.get(name)})
