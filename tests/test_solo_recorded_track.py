"""A solo instrument and a track the person records, together: the import of a recording detects the beat right after
`analyze`, and a recorded voice track, transcribed into notes and lyrics from its take, changes neither which part is
the solo nor what transcribe-tracks reads. The engines are stubbed (FakeEngine for the notes, Whisper for the
lyrics)."""
from __future__ import annotations

import io
import json
import os
from datetime import datetime

import numpy as np
import soundfile
from curated_work import write_stem_curation
from take_helpers import save_in_new_track
from test_lyrics_track import lyrics_engine, stubbed_whisper  # noqa: F401 (lyrics engine fixtures)
from test_track_transcription import RATE, FakeEngine, make_work, raw

from zapada.app.viewers.viewer_catalog import default_slots, user_track
from zapada.audio.takes import CapturedTake, read_takes_document, take_lyrics_path, take_path
from zapada.lyrics.document import read_lyrics_document
from zapada.progress import ProgressReporter
from zapada.score.beat_map import write_beats_file
from zapada.separation.stems import STEMS_FROM_MIX
from zapada.transcription.track_notes import ORIGIN_RECORDED_TAKE, read_tracks_manifest, track_notes_file
from zapada.transcription.track_transcription import transcribe_track
from zapada.transcription.tracks_transcription import select_jobs
from zapada.works import pipeline
from zapada.works.media import MediaKind
from zapada.works.multitrack import build_lanes, is_multitrack
from zapada.works.parts import available_parts
from zapada.works.stages import ANALYZE_STAGE, BEATS_STAGE, FETCH_STAGE
from zapada.works.work import WorkPaths

CREATED = datetime(2026, 12, 11, 10, 0, 0)
CAPTURE_RATE = 48000
SUNG_PITCH = 60
# A solo guitar whose low strings leave a phantom bass track (docs/app.md, "Solo instrument").
SOLO_LEVELS = {"guitar": -0.3, "bass": -14.0}


def make_solo_guitar_work(tmp_path) -> WorkPaths:
    """A separated and curated solo guitar with its mix, as the import leaves it before its notes."""
    levels = {name: SOLO_LEVELS.get(name, -60.0) for name in STEMS_FROM_MIX}
    paths = make_work(tmp_path / "work", {name: -20.0 + level for name, level in levels.items()})
    write_stem_curation(paths, levels, discarded=tuple(name for name, level in levels.items() if level < -15.0))
    seconds = np.arange(4 * RATE) / RATE
    tone = (0.2 * np.sin(2 * np.pi * 196.0 * seconds)).astype(np.float32)
    soundfile.write(str(paths.audio_file), np.stack([tone, tone], axis=1), RATE)
    return paths


def sung_capture() -> CapturedTake:
    """3 s of a held C4, as the microphone hands it over."""
    seconds = np.arange(3 * CAPTURE_RATE) / CAPTURE_RATE
    frequency = 440.0 * 2 ** ((SUNG_PITCH - 69) / 12)
    return CapturedTake((0.3 * np.sin(2 * np.pi * frequency * seconds)).astype(np.float32), CAPTURE_RATE, 0.0)


def test_the_import_of_a_recording_detects_the_beat_right_after_analyze_without_waiting_for_the_separation():
    steps = pipeline.import_steps(MediaKind.AUDIO)
    assert steps[steps.index(ANALYZE_STAGE) + 1] == BEATS_STAGE
    assert pipeline.prerequisite_stages(BEATS_STAGE) == {FETCH_STAGE}


def test_a_recorded_voice_lives_next_to_the_solo_part_with_its_own_notes_and_lyrics(tmp_path, lyrics_engine,
                                                                                   stubbed_whisper):
    paths = make_solo_guitar_work(tmp_path)
    old = paths.audio_file.stat().st_mtime - 60
    os.utime(paths.audio_file, (old, old))
    write_beats_file(paths.beats_file, [0.5, 1.0, 1.5, 2.0], [0.5])
    assert pipeline.derive_stage_state(paths, BEATS_STAGE).status == pipeline.StageStatus.DONE
    solo_jobs = [job.part.track for job in select_jobs(paths.root)]
    assert solo_jobs == ["guitar"]

    take = save_in_new_track(paths, "My voice", sung_capture(), 0.0, RATE, CREATED, instrument="tenor")
    term = read_takes_document(paths).tracks[0].term
    engine = FakeEngine([raw(SUNG_PITCH, 0.5, 2.5)], {"start": 0.0, "step": 0.0232, "midi": [60.1, 60.0]})
    entry = transcribe_track(paths.root, term, "tenor", ProgressReporter(io.StringIO()), engine)
    # The notes come from the take that sounds, not from the original mix the solo part reads.
    assert engine.calls == [(take_path(paths, take), True)]
    assert entry["origin"]["kind"] == ORIGIN_RECORDED_TAKE and entry["origin"]["take"] == take.id
    assert entry["notes"] == 1 and read_tracks_manifest(paths)["tracks"][term] == entry
    assert json.loads(track_notes_file(paths, term).read_text(encoding="utf-8"))["notes"][0]["pitch"] == SUNG_PITCH

    assert lyrics_engine.run_track_lyrics(paths.root, term) == 0
    assert stubbed_whisper == [str(take_path(paths, take))]
    assert read_lyrics_document(take_lyrics_path(paths, take))["verses"] and not paths.lyrics_file.exists()

    parts = available_parts(paths.root)
    assert [part.track for part in parts] == ["bass", "guitar", term]
    solo, recorded = parts[1], parts[2]
    assert solo.is_solo and not recorded.is_solo and recorded.has_notes and recorded.can_transcribe
    # The solo part stays the person's part and keeps its viewer; transcribe-tracks still reads only it.
    assert user_track(parts, None) == "guitar"
    assert [slot.part for slot in default_slots(parts)] == ["guitar"]
    assert [job.part.track for job in select_jobs(paths.root)] == solo_jobs
    # The takes are shown as lanes next to the solo part, so the work opens in multitrack once it has them.
    lanes = build_lanes(paths.root)
    assert [lane.track for lane in lanes] == ["bass", "guitar", term] and is_multitrack(lanes)
    assert not is_multitrack([lane for lane in lanes if lane.track != term])
    assert pipeline.derive_stage_state(paths, BEATS_STAGE).status == pipeline.StageStatus.DONE
