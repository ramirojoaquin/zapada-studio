"""Las tomas en el video exportado (COMP-04): entran al plan de audio con su ganancia y no alargan la duración."""
from datetime import datetime

import numpy as np
from mix_work import make_mix_work

from zapada.audio.mix_state import MixState, TrackSettings, save_mix_state
from zapada.audio.takes import CapturedTake, save_take, take_term
from zapada.works.video_export import ExportRequest, plan_audio, saved_mix

TONES = {"vocals": 220.0, "bass": 110.0, "drums": 330.0}
SAMPLE_RATE = 48_000
CREATED = datetime(2026, 12, 8, 15, 30, 12)


def record_take(paths, seconds: float, start: float = 0.5):
    capture = CapturedTake(np.full(round(seconds * SAMPLE_RATE), 0.2, dtype=np.float32), SAMPLE_RATE, start)
    return save_take(paths, "Toma 1", capture, 0.0, SAMPLE_RATE, CREATED)


def test_a_work_with_takes_is_never_the_original_audio_and_the_plan_has_the_take(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=2.0, tones=TONES)
    take = record_take(paths, 1.0)
    gains, _ = saved_mix(paths, tuple(TONES))
    assert gains[take_term(take.id)] == 1.0
    plan = plan_audio(ExportRequest(work_root=paths.root, output=tmp_path / "salida.mp4"), paths)
    assert plan.source_paths[take_term(take.id)] == str(paths.takes_dir / take.file)
    assert plan.gains[take_term(take.id)] == 1.0 and set(plan.source_paths) == {*TONES, take_term(take.id)}


def test_a_long_take_does_not_lengthen_the_export(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=2.0, tones=TONES)
    gains = {name: 1.0 for name in TONES}
    stems_only = plan_audio(ExportRequest(work_root=paths.root, output=tmp_path / "a.mp4", gains=gains), paths)
    record_take(paths, 5.0)
    with_take = plan_audio(ExportRequest(work_root=paths.root, output=tmp_path / "b.mp4", gains=gains), paths)
    assert with_take.total_frames == stems_only.total_frames


def test_a_muted_take_keeps_its_zero_gain_and_a_request_without_it_silences_it(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=2.0, tones=TONES)
    take = record_take(paths, 1.0)
    save_mix_state(paths, MixState(tracks={take_term(take.id): TrackSettings(is_muted=True)}))
    gains, _ = saved_mix(paths, tuple(TONES))
    assert gains[take_term(take.id)] == 0.0 and gains["vocals"] == 1.0
    request = ExportRequest(work_root=paths.root, output=tmp_path / "c.mp4", gains={name: 1.0 for name in TONES})
    assert plan_audio(request, paths).gains[take_term(take.id)] == 0.0
