"""Video export: the building of the frames (time of each frame, video strip, stacked
viewers, transposition), the round-trip request through the CLI, the choice of viewers and audio, and the whole job
on a 5 s work that leaves a valid MP4 in each layout (with the free software encoders, OpenH264 and SVT-AV1) or
that is cancelled leaving no intermediates."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import psutil
import pytest
from child_processes import wait_for_exit
from PySide6.QtWidgets import QApplication
from video_work import make_video_work

from zapada.app.export import video_export
from zapada.app.export.video_export import (
    ExportRequest,
    FramePlan,
    build_arguments,
    build_plan,
    fitted_video_size,
    frame_count,
    is_band_size_fixed,
    mux_command,
    overlay_box,
    overlay_positions,
    probe_video_size,
    readable_overlay_size,
    request_from_arguments,
    video_command,
)
from zapada.app.viewers.score.notation_frame import OffscreenNotation
from zapada.app.viewers.video_frames import OFFSCREEN_VIEWERS, StageFrames, image_bytes
from zapada.app.viewers.viewer_engine import SplitFrame
from zapada.app.viewers.voice.voice_viewer import VOICE_BOTH_WEIGHTS
from zapada.audio.mix_state import MixState, TrackSettings, save_mix_state
from zapada.errors import CodedError
from zapada.progress import PREFIX
from zapada.runtime import engines, video_encoders
from zapada.works.view_state import VIEWERS

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module", autouse=True)
def application():
    # QApplication: the off-screen staff is a widgets view.
    return QApplication.instance() or QApplication([])


@pytest.fixture
def work(tmp_path):
    return make_video_work(tmp_path / "work", 6.0, stage=[{"viewer": "piano", "part": ""},
                                                          {"viewer": "tablature", "part": "bass"}])


def request_for(work, tmp_path, **changes) -> ExportRequest:
    return replace(ExportRequest(work.root, tmp_path / "videos" / "work.mp4"), **changes)


# Building of the frames ----------------------------------------------------------------------------------------------


def test_each_frame_shows_the_work_instant_at_the_asked_speed():
    plan = FramePlan(Path("/work"), 1920, 1080, 30, start_seconds=12.0, speed=0.8, frame_count=300)
    assert plan.media_seconds(0) == 12.0
    assert plan.media_seconds(30) == pytest.approx(12.8)
    assert plan.media_seconds(299) == pytest.approx(12.0 + 299 / 30 * 0.8)
    assert frame_count(28.0 / 0.8, 30) == 1050 and frame_count(0.001, 60) == 1


def test_the_viewers_band_runs_along_the_chosen_side_with_an_even_size():
    assert overlay_box(1920, 1080, "bottom", "medium") == (0, 702, 1920, 378)
    assert overlay_box(1920, 1080, "top", "small") == (0, 0, 1920, 270)
    assert overlay_box(1920, 1080, "left", "large") == (0, 0, 960, 1080)
    assert overlay_box(1080, 1920, "right", "small") == (810, 0, 270, 1920)
    assert overlay_box(1080, 1920, "bottom", "medium") == (0, 1248, 1080, 672)


def test_the_plan_takes_the_viewers_from_view_json_and_respects_speed_and_range(work, tmp_path):
    plan = build_plan(request_for(work, tmp_path, speed=0.5, pitch_semitones=3, start_seconds=1.0, end_seconds=4.0))
    frames = plan.frames
    assert [(slot.viewer, slot.part) for slot in frames.slots] == [("piano", "piano"), ("tablature", "bass")]
    assert frames.split_sizes == (3, 2) and frames.roll_mode == "falling" and frames.lookahead_seconds == 3.0
    assert frames.piano_sizes == (300, 104) and frames.main_sources == ("piano-stem",)
    assert frames.start_seconds == pytest.approx(1.0) and frames.speed == 0.5 and frames.transpose == 3
    assert frames.frame_count == 180 and plan.duration_seconds == pytest.approx(6.0)
    assert plan.audio.output_frames == round(3.0 * 44100 / 0.5)
    portrait = build_plan(request_for(work, tmp_path, orientation="portrait", fps=60, is_coupled=True,
                                      pitch_semitones=12))
    assert (portrait.frames.width, portrait.frames.height, portrait.frames.fps) == (1080, 1920, 60)
    # Docked, the speed comes from the transposition: an octave up is twice as fast.
    assert portrait.frames.speed == pytest.approx(2.0) and portrait.frames.frame_count == 180


def test_the_request_round_trips_through_the_run_sh_arguments(work, tmp_path):
    request = request_for(work, tmp_path, orientation="portrait", fps=60, viewers=[("roll", ""), ("piano", "bass")],
                          split_sizes=(2, 1), piano_sizes=(104, 300), roll_mode="scroll", lookahead_seconds=5.0,
                          source="piano-stem", compare="audio", tablature_instrument="ukulele",
                          play_along_track="bass", layout="overlay", overlay_position="left", overlay_size="large",
                          has_watermark=False, start_seconds=1.5, end_seconds=3.0, speed=0.75, pitch_semitones=-2,
                          is_coupled=True, gains={"bass": 0.0, "vocals": 0.5}, video_format="av1",
                          encoder="libsvtav1", workers=2, language="es", palette="colorblind", is_high_contrast=True)
    arguments = build_arguments(request)
    assert arguments[:2] == ["export-video", str(work.root)]
    assert request_from_arguments(arguments[1:]) == request
    for silent in (request_for(work, tmp_path, layout="video", is_original_audio=True), request_for(work, tmp_path)):
        assert request_from_arguments(build_arguments(silent)[1:]) == silent
    assert "--overlay-position" not in build_arguments(request_for(work, tmp_path, layout="video"))


def test_an_unknown_viewer_or_one_unfit_for_the_part_fails_with_its_code(work, tmp_path):
    # The registry comes from the catalog: all the viewers can be exported.
    assert set(OFFSCREEN_VIEWERS) == set(VIEWERS)
    cases = {"export-viewer-unavailable": [("banjo", "")], "export-part-missing": [("roll", "kazoo")],
             "export-nothing-to-show": []}
    for code, viewers in cases.items():
        with pytest.raises(CodedError) as raised:
            build_plan(request_for(work, tmp_path, viewers=viewers))
        assert raised.value.info.code == code
    for layout in ("overlay", "video"):
        with pytest.raises(CodedError) as raised:
            build_plan(request_for(work, tmp_path, layout=layout))
        assert raised.value.info.code == "export-no-video"
    with pytest.raises(CodedError) as raised:
        build_plan(request_for(work, tmp_path, start_seconds=5.0, end_seconds=2.0))
    assert raised.value.info.code == "export-range-invalid"


def test_the_audio_is_the_saved_mix_or_the_original_with_the_same_math_as_optimize(work, tmp_path):
    original = build_plan(request_for(work, tmp_path)).audio
    assert list(original.source_paths) == ["original"] and original.gains == {"original": 1.0}
    save_mix_state(work, MixState(tracks={"piano": TrackSettings(is_muted=True)}))
    mixed = build_plan(request_for(work, tmp_path)).audio
    assert mixed.gains == {"vocals": 1.0, "bass": 1.0, "piano": 0.0}
    explicit = build_plan(request_for(work, tmp_path, gains={"vocals": 0.0, "bass": 1.0, "piano": 1.0})).audio
    assert explicit.gains["vocals"] == 0.0
    assert build_plan(request_for(work, tmp_path, is_original_audio=True)).audio.gains == {"original": 1.0}


def with_proxy(work) -> Path:
    """The work gets a (fake) video proxy: enough for the plan and the commands."""
    (work.root / "Video").mkdir(exist_ok=True)
    proxy = work.root / "Video" / "proxy.mkv"
    proxy.write_bytes(b"")
    document = json.loads(work.work_file.read_text())
    work.work_file.write_text(json.dumps({**document, "proxy": str(proxy)}))
    return proxy


def test_portrait_keeps_the_band_off_the_sides_and_each_viewer_gets_a_readable_band():
    assert overlay_positions("landscape") == ("bottom", "top", "left", "right")
    assert overlay_positions("portrait") == ("bottom", "top")
    # Landscape at the bottom: piano and roll share 378 pixels in Medium (189 each) but not 270 in Small.
    assert readable_overlay_size("landscape", "bottom", "small", ["piano", "roll"]) == "medium"
    assert readable_overlay_size("landscape", "bottom", "small", ["roll"]) == "small"
    # The splitter share counts: a piano with a third of the band needs the Large one.
    assert readable_overlay_size("landscape", "bottom", "medium", ["piano", "roll"], (1, 2)) == "large"
    # On a side the band is narrow: the 88 keys need the Large band (960 pixels), the roll fits in Small.
    assert readable_overlay_size("landscape", "right", "small", ["piano", "roll"]) == "large"
    assert readable_overlay_size("landscape", "left", "small", ["roll"]) == "small"
    assert readable_overlay_size("portrait", "top", "small", ["piano", "tablature"]) == "small"
    # A viewer with no measure of its own takes the default minimum; the largest when none is enough.
    assert readable_overlay_size("landscape", "bottom", "small", ["staff", "voice"]) == "small"
    assert readable_overlay_size("portrait", "right", "small", ["piano"]) == "large"


def test_the_plan_widens_an_unreadable_band_and_refuses_a_side_band_in_portrait(work, tmp_path):
    with_proxy(work)
    small = build_plan(request_for(work, tmp_path, layout="overlay", viewers=[("piano", ""), ("roll", "bass")],
                                   overlay_size="small", split_sizes=(1, 1)))
    assert small.composition.viewers_box == (0, 702, 1920, 378)
    with pytest.raises(CodedError) as raised:
        build_plan(request_for(work, tmp_path, layout="overlay", orientation="portrait", overlay_position="left"))
    assert raised.value.info.code == "export-band-unsuitable"


def test_the_band_grows_to_meet_the_video_so_no_empty_strip_is_left():
    # A 16:9 video in portrait is 1080 x 606 (rounded down to even): the band takes the other 1314 rows.
    assert fitted_video_size(1080, 1920, (1920, 1080)) == (1080, 606)
    assert overlay_box(1080, 1920, "bottom", "medium", (1920, 1080)) == (0, 606, 1080, 1314)
    assert overlay_box(1080, 1920, "top", "small", (1920, 1080)) == (0, 0, 1080, 1314)
    # A video that already reaches the band, or no known size, leaves the band at its share.
    assert overlay_box(1920, 1080, "bottom", "medium", (1920, 1080)) == (0, 702, 1920, 378)
    assert overlay_box(1080, 1920, "bottom", "medium", (1080, 1920)) == (0, 1248, 1080, 672)
    assert overlay_box(1080, 1920, "bottom", "medium") == (0, 1248, 1080, 672)
    # A 4:3 video in landscape leaves 480 columns: a right band grows to them.
    assert overlay_box(1920, 1080, "right", "small", (1440, 1080)) == (1440, 0, 480, 1080)
    assert overlay_box(1920, 1080, "left", "small", (1024, 768)) == (0, 0, 480, 1080)


def test_the_band_size_is_fixed_only_when_the_band_fills_what_the_video_leaves():
    assert is_band_size_fixed("portrait", "bottom", (1920, 1080)) and is_band_size_fixed("portrait", "top", (160, 90))
    assert not is_band_size_fixed("landscape", "bottom", (1920, 1080))
    assert not is_band_size_fixed("portrait", "bottom", (1080, 1920))
    assert not is_band_size_fixed("portrait", "top", None)


def test_the_plan_lets_the_viewers_take_all_the_height_the_video_leaves_in_portrait(tmp_path):
    work = make_video_work(tmp_path / "work", 3.0, with_video=True)
    assert probe_video_size(Path(work.root) / "Video" / "proxy.mkv") == (160, 90)
    bottom = build_plan(request_for(work, tmp_path, layout="overlay", orientation="portrait"))
    assert bottom.composition.viewers_box == (0, 606, 1080, 1314) and bottom.composition.video_anchor == "top"
    assert (bottom.frames.width, bottom.frames.height) == (1080, 1314)
    top = build_plan(request_for(work, tmp_path, layout="overlay", orientation="portrait", overlay_position="top"))
    assert top.composition.viewers_box == (0, 0, 1080, 1314) and top.composition.video_anchor == "bottom"
    assert probe_video_size(tmp_path / "missing.mp4") is None


def test_the_viewers_go_over_the_video_at_the_speed_with_the_watermark_in_the_free_corner(work, tmp_path):
    proxy = with_proxy(work)
    plan = build_plan(request_for(work, tmp_path, layout="overlay", speed=0.8, start_seconds=2.0))
    assert plan.background_video == proxy and (plan.frames.width, plan.frames.height) == (1920, 378)
    assert plan.composition.viewers_box == (0, 702, 1920, 378) and plan.composition.watermark_corner == "top-right"
    command = video_command(replace(plan, encoder="h264_nvenc"), tmp_path / "v.mp4")
    assert command[command.index("-s") + 1] == "1920x378" and command[command.index("-pix_fmt") + 1] == "bgra"
    assert command[command.index("-ss") + 1] == "2.000000"
    assert command[command.index("-i", command.index("-ss")) + 1] == str(proxy)
    graph = command[command.index("-filter_complex") + 1]
    # The video fills the image pushed away from the viewers and repeats its last image if it is shorter.
    assert "setpts=(PTS-STARTPTS)/0.8" in graph and "pad=1920:1080:(ow-iw)/2:0" in graph and "tpad=" in graph
    assert "colorchannelmixer=aa=0.88" in graph and "overlay=0:702:shortest=1" in graph
    # The mark: 16 % of the short side, 2.5 % from the edges, and the card's pixel format.
    assert str(video_export.WATERMARK_PATH) in command and video_export.WATERMARK_PATH.is_file()
    assert "scale=172:-2" in graph and "overlay=main_w-overlay_w-28:28" in graph and "format=nv12" in graph
    assert command[command.index("-c:v") + 1] == "h264_nvenc" and "-cq" in command
    assert command[command.index("-frames:v") + 1] == str(plan.frames.frame_count)
    mux = mux_command(plan, tmp_path / "v.mp4", tmp_path / "a.wav", tmp_path / "o.mp4")
    assert mux[mux.index("-c:v") + 1] == "copy" and mux[mux.index("-c:a") + 1] == "aac"


def test_each_layout_places_its_layers(work, tmp_path):
    with_proxy(work)
    viewers_only = build_plan(request_for(work, tmp_path, has_watermark=False))
    assert viewers_only.background_video is None and viewers_only.composition.viewers_box == (0, 0, 1920, 1080)
    command = video_command(replace(viewers_only, encoder="libopenh264"), tmp_path / "v.mp4")
    assert "-filter_complex" not in command and command[command.index("-vf") + 1].endswith("format=yuv420p")
    marked = video_command(replace(build_plan(request_for(work, tmp_path)), encoder="libsvtav1"), tmp_path / "v.mp4")
    assert "overlay=main_w-overlay_w-28:main_h-overlay_h-28" in marked[marked.index("-filter_complex") + 1]
    # Video only: the viewers are left out and a transparent frame of 2 pixels keeps the clock.
    video_only = build_plan(request_for(work, tmp_path, layout="video", orientation="portrait"))
    assert video_only.frames.slots == () and (video_only.frames.width, video_only.frames.height) == (2, 2)
    graph = video_command(replace(video_only, encoder="libopenh264"), tmp_path / "v.mp4")
    graph = graph[graph.index("-filter_complex") + 1]
    assert "pad=1080:1920:(ow-iw)/2:(oh-ih)/2" in graph and "colorchannelmixer=aa=0.0" in graph
    # On the right, the video moves left and the mark goes to the bottom left corner.
    right = build_plan(request_for(work, tmp_path, layout="overlay", overlay_position="right", overlay_size="small",
                                   viewers=[("roll", "")]))
    assert right.composition.viewers_box == (1440, 0, 480, 1080) and right.composition.video_anchor == "left"
    assert right.composition.watermark_corner == "bottom-left"
    # Over the video with no viewer chosen: the video alone.
    assert build_plan(request_for(work, tmp_path, layout="overlay", viewers=[])).frames.slots == ()


def test_the_viewers_fill_their_image_and_the_frame_depends_only_on_time(work, tmp_path):
    plan = replace(build_plan(request_for(work, tmp_path)).frames, width=640, height=360)
    stage = StageFrames(plan)
    first = stage.render(30)
    assert first == stage.render(30) and first == StageFrames(plan).render(30)
    assert first != stage.render(45)
    # The 2 viewers with the 3:2 proportion: the piano keyboard is in the first and the tablature in the second.
    piano_bottom = round(360 * 3 / 5)

    def row_lightness(y: int) -> float:
        return float(np.median([first.pixelColor(x, y).lightness() for x in range(0, 640, 3)]))

    assert row_lightness(piano_bottom - 6) > 150, "white keys at the bottom of the piano"
    assert row_lightness(piano_bottom + 20) < 80, "dark background of the tablature"


def test_the_transposition_shifts_the_lit_keys(work, tmp_path):
    plan = replace(build_plan(request_for(work, tmp_path, viewers=[("piano", "")])).frames, width=880, height=300)
    plain = StageFrames(plan).render(30)
    shifted = StageFrames(replace(plan, transpose=5)).render(30)
    assert plain != shifted


def test_the_string_and_fingering_viewers_export_with_their_saved_options(work, tmp_path):
    """String and fingering viewers in the video: each viewer of the 2 families has its off-screen scene, reads the part
    with the options of view.json (`stage.viewer_options`) and its frame depends only on the time."""
    from zapada.app.viewers.winds.fingering_lines import FINGERING_VIEWERS
    from zapada.works.view_state import STRING_VIEWERS

    view_path = work.transcription_dir / "view.json"
    view = json.loads(view_path.read_text(encoding="utf-8"))
    view["stage"]["viewer_options"] = {"bass-4-string": {"capo": 0, "labels": "notes"},
                                       "valves": {"instrument": "tuba", "pitch": "concert"}}
    view_path.write_text(json.dumps(view), encoding="utf-8")
    plan = build_plan(request_for(work, tmp_path, viewers=[("bass-4-string", "bass"), ("valves", "bass")])).frames
    assert plan.viewer_options["valves"] == {"instrument": "tuba", "pitch": "concert"}
    plan = replace(plan, width=640, height=480)
    stage = StageFrames(plan)
    bass, valves = (frame.scene for frame in stage.frames)
    assert bass.labels == "notes" and len(bass.scene.notes) == 12
    assert valves.context.instrument.id == "tuba" and valves.context.pitch_mode == "concert"
    first = stage.render(30)
    assert first == StageFrames(plan).render(30) and first != stage.render(45)
    for viewer in (*STRING_VIEWERS, *FINGERING_VIEWERS):
        image = StageFrames(replace(plan, slots=(replace(plan.slots[0], viewer=viewer),))).render(30)
        pixels = image_bytes(image).reshape(480, 640, 4)
        assert not (pixels == pixels[0, 0]).all(axis=2).all(), viewer


def test_drums_voice_karaoke_and_staff_export_with_their_saved_options(tmp_path):
    """Song viewers in the video: the drums with their view and their hidden lanes, the voice with its curve and its
    lyrics, the karaoke with the look of the app and the staff at written pitch; each frame depends only on the time."""
    work = make_video_work(tmp_path / "song", 5.0, with_song=True,
                           stage=[{"viewer": "karaoke", "part": ""}, {"viewer": "drum-kit", "part": "drums"}])
    view_path = work.transcription_dir / "view.json"
    view = json.loads(view_path.read_text(encoding="utf-8"))
    view["staff_key"] = "G major"
    view["stage"]["viewer_options"] = {"drum-kit": {"layout": "staff", "hidden_lanes": ["hihat"]},
                                       "voice": {"lyrics": False}}
    view_path.write_text(json.dumps(view), encoding="utf-8")
    request = request_for(work, tmp_path, karaoke_style={"current_size": 40, "fill_color": "#ff0000"})
    plan = replace(build_plan(request).frames, width=640, height=480)
    assert [(slot.viewer, slot.part) for slot in plan.slots] == [("karaoke", "piano"), ("drum-kit", "drums")]
    assert plan.staff_key == "G major" and plan.karaoke_style == {"current_size": 40, "fill_color": "#ff0000"}
    stage = StageFrames(plan)
    karaoke, drums = (frame.scene for frame in stage.frames)
    assert karaoke.style.current_size == 40 and karaoke.style.fill_color == "#ff0000" and len(karaoke.lines) == 3
    assert drums.layout_name == "staff" and "hihat" in drums.hidden_lanes and len(drums.hits.starts) == 30
    first = stage.render(30)
    assert first == StageFrames(plan).render(30) and first != stage.render(45)
    voice_plan = replace(plan, slots=(replace(plan.slots[0], viewer="voice", part="vocals"),
                                      replace(plan.slots[1], viewer="staff", part="vocals")))
    voice_stage = StageFrames(voice_plan)
    # The work has lyrics: with no mode chosen the voice comes out with the roll and the karaoke on the side.
    side_by_side = voice_stage.frames[0]
    assert isinstance(side_by_side,
                      SplitFrame) and not side_by_side.is_vertical and side_by_side.weights == list(VOICE_BOTH_WEIGHTS)
    voice, voice_karaoke = (frame.scene for frame in side_by_side.frames)
    assert voice.curve is not None and not voice.is_lyrics_visible and len(voice_karaoke.lines) == 3
    # The tenor is written an octave above how it sounds: at written pitch the staff is not the real one.
    concert = replace(voice_plan, viewer_options={**voice_plan.viewer_options, "staff": {"pitch": "concert"}})
    assert voice_stage.render(30) != StageFrames(concert).render(30)
    for frames in (stage, voice_stage):
        # The image is saved in a variable: `image_bytes` is a view of its memory, and if the QImage is released
        # (a temporary) it is left pointing at foreign memory and the pixel check reads garbage depending on the heap.
        image = frames.render(30)
        pixels = image_bytes(image).reshape(480, 640, 4)
        for top, bottom in ((0, 240), (300, 480)):
            region = pixels[top:bottom]
            assert not (region == region[0, 0]).all(axis=2).all()


@pytest.mark.skipif(not engines.ENGINES["omr"].is_available(), reason="needs the omr extra (uv sync --extra engines)")
def test_drums_in_score_export_the_score_the_viewer_shows(tmp_path):
    """The drums viewer in Score draws the part's notation in the video too, with its staff name and its cursor, and
    Lanes or Roll draw the hits as before; without a score yet, the video draws the hits."""
    work = make_video_work(tmp_path / "song", 5.0, with_song=True, stage=[{"viewer": "drum-kit", "part": "drums"}])
    view_path = work.transcription_dir / "view.json"
    view = json.loads(view_path.read_text(encoding="utf-8"))
    view["stage"]["viewer_options"] = {"drum-kit": {"layout": "score"}}
    view_path.write_text(json.dumps(view), encoding="utf-8")
    plan = replace(build_plan(request_for(work, tmp_path)).frames, width=640, height=360)
    assert not isinstance(StageFrames(plan).frames[0], OffscreenNotation)
    invocation = engines.omr_invocation("score_cli", [str(work.root)])
    subprocess.run(invocation.command, env=invocation.environment, check=True, capture_output=True,
                   stdin=subprocess.DEVNULL, timeout=180)
    stage = StageFrames(plan)
    notation = stage.frames[0]
    assert isinstance(notation, OffscreenNotation)
    score = notation.notation.score
    assert score.state == "ready" and score.part_rows[score.part_index].track == "drums"
    first = stage.render(30)
    assert score.staff_names == ("Drums",) and score.cursor_rect is not None
    early = score.cursor_rect.center().x()
    later = stage.render(90)
    assert first != later and score.cursor_rect.center().x() != early
    assert first == StageFrames(plan).render(30)
    image = stage.render(30)
    pixels = image_bytes(image).reshape(360, 640, 4)
    assert not (pixels == pixels[0, 0]).all(axis=2).all()
    lanes = replace(plan, viewer_options={"drum-kit": {"layout": "lanes"}})
    roll = replace(plan, viewer_options={"drum-kit": {"layout": "score", "notes": "scroll"}})
    for options in (lanes, roll):
        assert not isinstance(StageFrames(options).frames[0], OffscreenNotation)
    assert StageFrames(lanes).render(30) != first


# The whole job --------------------------------------------------------------------------------------------------


def probe(path: Path) -> dict:
    output = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                             "stream=codec_type,codec_name,width,height,r_frame_rate,nb_frames,color_space",
                             "-show_entries", "format=duration", "-of", "json", str(path)],
                            capture_output=True, text=True, check=True).stdout
    return json.loads(output)


def require_encoder(encoder: str) -> str:
    """A free software encoder if this FFmpeg has it and it works (the card stays out of the tests)."""
    if encoder not in video_encoders.listed_encoders() or not video_encoders.is_encoder_working(encoder):
        pytest.skip(f"this FFmpeg has no working {encoder}")
    return encoder


def run_export(arguments: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([*engines.CLI_PROGRAM, *arguments], capture_output=True, text=True, timeout=300,
                          env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, check=False)


@pytest.mark.parametrize(("layout", "encoder", "codec"), [("overlay", "libopenh264", "h264"),
                                                          ("viewers", "libsvtav1", "av1"),
                                                          ("video", "libopenh264", "h264")])
def test_the_job_leaves_a_valid_mp4_of_a_5_second_work_in_each_layout(tmp_path, layout, encoder, codec):
    work = make_video_work(tmp_path / "short", 5.0, with_video=True)
    output = tmp_path / "videos" / "short.mp4"
    result = run_export(build_arguments(ExportRequest(
        work.root, output, viewers=[("piano", ""), ("roll", "bass")], layout=layout, speed=1.25, pitch_semitones=-1,
        video_format=codec, encoder=require_encoder(encoder))))
    assert result.returncode == 0, result.stdout[-2000:]
    events = [json.loads(line[len(PREFIX):]) for line in result.stdout.splitlines() if line.startswith(PREFIX)]
    assert [event["step"] for event in events if event["event"] == "done"][-1] == "mux-video"
    streams = {stream["codec_type"]: stream for stream in probe(output)["streams"]}
    video, audio = streams["video"], streams["audio"]
    assert (video["codec_name"], video["width"], video["height"], video["r_frame_rate"]) == (codec, 1920, 1080, "30/1")
    assert video["color_space"] == "bt709" and count_frames(output) == 120
    assert audio["codec_name"] == "aac"
    assert float(probe(output)["format"]["duration"]) == pytest.approx(5.0 / 1.25, abs=0.05)
    assert sorted(path.name for path in output.parent.iterdir()) == ["short.mp4"], "no intermediate files"


def count_frames(path: Path) -> int:
    """The frames of the video stream, decoded (an AV1 MP4 does not always say how many it has)."""
    output = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                             "stream=nb_read_frames", "-of", "csv=p=0", str(path)],
                            capture_output=True, text=True, check=True).stdout
    return int(output.strip())


def test_cancelling_the_job_leaves_nothing_half_written(tmp_path):
    work = make_video_work(tmp_path / "long", 20.0)
    output = tmp_path / "videos" / "long.mp4"
    request = ExportRequest(work.root, output, fps=60, encoder=require_encoder("libopenh264"), workers=1)
    process = subprocess.Popen([*engines.CLI_PROGRAM, *build_arguments(request)], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    for line in process.stdout:
        if '"render-frames", "done"' in line or ('"progress"' in line and '"render-frames"' in line):
            break
    # ffmpeg, the drawing and audio processes and the resource tracker of multiprocessing end with the export.
    descendants = psutil.Process(process.pid).children(recursive=True)
    assert any(child.name() == "ffmpeg" for child in descendants)
    process.send_signal(signal.SIGTERM)
    process.communicate(timeout=60)
    assert process.returncode == 1
    assert wait_for_exit(descendants, timeout=10) == []
    assert not output.exists()
    assert list(output.parent.iterdir()) == []


def test_the_cli_fails_with_a_protocol_error_if_the_viewer_cannot_be_exported(work, tmp_path):
    result = subprocess.run([sys.executable, "-m", "zapada.app.export.video_export", str(work.root), "--output",
                             str(tmp_path / "x.mp4"), "--viewer", "banjo"], capture_output=True, text=True,
                            env={**os.environ, "PYTHONPATH": str(ROOT / "src")}, check=False)
    assert result.returncode == 1
    failure = next(json.loads(line[len(PREFIX):]) for line in result.stdout.splitlines()
                   if line.startswith(PREFIX) and '"fail"' in line)
    assert failure["step"] == "prepare-export" and failure["error"]["code"] == "export-viewer-unavailable"
