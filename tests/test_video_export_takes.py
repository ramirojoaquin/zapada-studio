"""Las tomas en el video exportado (COMP-04): entran al plan de audio con su ganancia y no alargan la duración."""
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from mix_work import make_mix_work

from zapada.audio.mix_state import MixState, TrackSettings, save_mix_state
from zapada.audio.takes import CapturedTake, CapturedVideo, save_take, take_term
from zapada.errors import CodedError
from zapada.works.video_export import (
    ExportRequest,
    FramePlan,
    TakeVideoPlan,
    build_arguments,
    plan_audio,
    plan_take_videos,
    request_from_arguments,
    saved_mix,
    take_video_chain,
    take_video_position,
)

TONES = {"vocals": 220.0, "bass": 110.0, "drums": 330.0}
SAMPLE_RATE = 48_000
CREATED = datetime(2026, 12, 8, 15, 30, 12)


def record_take(paths, seconds: float, start: float = 0.5):
    capture = CapturedTake(np.full(round(seconds * SAMPLE_RATE), 0.2, dtype=np.float32), SAMPLE_RATE, start)
    return save_take(paths, "Toma 1", capture, 0.0, SAMPLE_RATE, CREATED)


def test_a_work_with_takes_is_never_the_original_audio_and_the_plan_has_the_take(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=2.0, tones=TONES)
    take = record_take(paths, 1.0)
    gains, _pans, _eqs = saved_mix(paths, tuple(TONES))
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
    gains, _pans, _eqs = saved_mix(paths, tuple(TONES))
    assert gains[take_term(take.id)] == 0.0 and gains["vocals"] == 1.0
    request = ExportRequest(work_root=paths.root, output=tmp_path / "c.mp4", gains={name: 1.0 for name in TONES})
    assert plan_audio(request, paths).gains[take_term(take.id)] == 0.0


def frame_plan(start: float = 0.0, speed: float = 1.0) -> FramePlan:
    return FramePlan(work_root=Path("."), width=1920, height=1080, fps=30, start_seconds=start, speed=speed,
                     frame_count=300)


@pytest.mark.parametrize(("corner", "expected"), [
    ("bottom-right", ("W-w-W*0.02", "H-h-W*0.02")), ("bottom-left", ("W*0.02", "H-h-W*0.02")),
    ("top-right", ("W-w-W*0.02", "W*0.02")), ("top-left", ("W*0.02", "W*0.02"))])
def test_the_box_position_follows_the_corner(corner, expected):
    assert take_video_position(corner) == expected


def test_the_box_is_a_third_of_the_width_and_starts_when_the_take_does():
    chain = take_video_chain("[2:v]", TakeVideoPlan(Path("t.mp4"), 3.0), frame_plan(start=1.0, speed=0.5))
    assert chain == "[2:v]setpts=(PTS-STARTPTS)/0.5+4.000000/TB,fps=30,scale=576:-2"


def test_a_video_that_began_before_the_range_or_before_zero_is_cut_not_delayed():
    chain = take_video_chain("[1:v]", TakeVideoPlan(Path("t.mp4"), -0.04), frame_plan())
    assert chain.startswith("[1:v]trim=start=0.040000,setpts=(PTS-STARTPTS)/1.0+0.000000/TB")
    chain = take_video_chain("[1:v]", TakeVideoPlan(Path("t.mp4"), 2.0), frame_plan(start=5.0))
    assert "trim=start=3.000000" in chain


def test_the_box_flags_round_trip_through_the_command_line():
    request = ExportRequest(work_root=Path("/obra"), output=Path("/salida.mp4"), take_video_corner="top-left")
    assert "--take-video" in build_arguments(request)
    assert request_from_arguments(build_arguments(request)[1:]).take_video_corner == "top-left"
    plain = ExportRequest(work_root=Path("/obra"), output=Path("/salida.mp4"))
    assert "--take-video" not in build_arguments(plain)
    assert request_from_arguments(build_arguments(plain)[1:]).take_video_corner == ""


def test_the_box_needs_an_audible_take_with_video(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=2.0, tones=TONES)
    take = record_take(paths, 1.0)
    request = ExportRequest(work_root=paths.root, output=tmp_path / "a.mp4", take_video_corner="bottom-right")
    audio = plan_audio(request, paths)
    with pytest.raises(CodedError) as raised:
        plan_take_videos(request, paths, audio)
    assert raised.value.info.code == "export-no-take-video"
    assert plan_take_videos(ExportRequest(work_root=paths.root, output=tmp_path / "b.mp4"), paths, audio) == ()
    pending = paths.takes_dir / ".recording-video.mp4"
    pending.write_bytes(b"video")
    capture = CapturedTake(np.full(SAMPLE_RATE, 0.2, dtype=np.float32), SAMPLE_RATE, 0.5)
    with_video = save_take(paths, "Toma 2", capture, 40.0, SAMPLE_RATE, datetime(2026, 12, 8, 15, 31, 0),
                           CapturedVideo(pending, 1.0))
    audio = plan_audio(request, paths)
    plans = plan_take_videos(request, paths, audio)
    assert [plan.path for plan in plans] == [paths.takes_dir / with_video.video_file]
    assert plans[0].start_seconds == pytest.approx(0.96) and take.id != with_video.id
    save_mix_state(paths, MixState(tracks={take_term(with_video.id): TrackSettings(is_muted=True)}))
    with pytest.raises(CodedError):
        plan_take_videos(request, paths, plan_audio(request, paths))
