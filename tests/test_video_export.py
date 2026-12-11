"""Exportación de video (VID-01 a VID-04): el armado de los cuadros (tiempo de cada cuadro, franja del video, visores
apilados, transposición), el pedido de ida y vuelta por el CLI, la elección de visores y de audio, y el trabajo
entero sobre una obra de 5 s que deja un MP4 válido (NVENC si la GPU está libre, si no libx264) o que se cancela
sin dejar intermedios."""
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
from filelock import FileLock, Timeout
from PySide6.QtWidgets import QApplication
from video_work import make_video_work

from zapada.app.export import video_export
from zapada.app.export.video_export import (
    ExportRequest,
    FramePlan,
    build_arguments,
    build_plan,
    encoder_arguments,
    frame_count,
    mux_command,
    request_from_arguments,
    video_band_height,
    video_command,
)
from zapada.app.ui import theme
from zapada.app.viewers.video_frames import OFFSCREEN_VIEWERS, StageFrames, image_bytes
from zapada.app.viewers.viewer_engine import SplitFrame
from zapada.app.viewers.voice.voice_viewer import VOICE_BOTH_WEIGHTS
from zapada.audio.mix_state import MixState, TrackSettings, save_mix_state
from zapada.errors import CodedError
from zapada.progress import PREFIX
from zapada.runtime import engines
from zapada.works.view_state import VIEWERS

ROOT = Path(__file__).resolve().parents[1]
GPU_LOCK = Path(os.environ["ZAPADA_GPU_LOCK"]) if os.environ.get("ZAPADA_GPU_LOCK") else None


@pytest.fixture(scope="module", autouse=True)
def application():
    # QApplication: el pentagrama fuera de pantalla es una vista de widgets.
    return QApplication.instance() or QApplication([])


@pytest.fixture
def work(tmp_path):
    return make_video_work(tmp_path / "obra", 6.0, stage=[{"viewer": "piano", "part": ""},
                                                          {"viewer": "tablature", "part": "bass"}])


def request_for(work, tmp_path, **changes) -> ExportRequest:
    return replace(ExportRequest(work.root, tmp_path / "videos" / "obra.mp4"), **changes)


# Armado de los cuadros ----------------------------------------------------------------------------------------------


def test_each_frame_shows_the_work_instant_at_the_asked_speed():
    plan = FramePlan(Path("/obra"), 1920, 1080, 30, start_seconds=12.0, speed=0.8, frame_count=300)
    assert plan.media_seconds(0) == 12.0
    assert plan.media_seconds(30) == pytest.approx(12.8)
    assert plan.media_seconds(299) == pytest.approx(12.0 + 299 / 30 * 0.8)
    assert frame_count(28.0 / 0.8, 30) == 1050 and frame_count(0.001, 60) == 1


def test_the_video_band_is_an_even_40_percent_or_the_whole_image_without_viewers():
    assert video_band_height(1080, has_viewers=True) == 432
    assert video_band_height(1920, has_viewers=True) == 768
    assert video_band_height(1080, has_viewers=False) == 1080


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
    # Acoplado, la velocidad sale de la transposición: una octava arriba es el doble de rápido.
    assert portrait.frames.speed == pytest.approx(2.0) and portrait.frames.frame_count == 180


def test_the_request_round_trips_through_the_run_sh_arguments(work, tmp_path):
    request = request_for(work, tmp_path, orientation="portrait", fps=60, viewers=[("roll", ""), ("piano", "bass")],
                          split_sizes=(2, 1), piano_sizes=(104, 300), roll_mode="scroll", lookahead_seconds=5.0,
                          source="piano-stem", compare="audio", tablature_instrument="ukulele",
                          play_along_track="bass", has_background_video=True, start_seconds=1.5, end_seconds=3.0,
                          speed=0.75, pitch_semitones=-2, is_coupled=True, gains={"bass": 0.0, "vocals": 0.5},
                          encoder="libx264", workers=2, language="es")
    arguments = build_arguments(request)
    assert arguments[:2] == ["export-video", str(work.root)]
    assert request_from_arguments(arguments[1:]) == request
    silent = request_for(work, tmp_path, viewers=[], is_original_audio=True)
    assert request_from_arguments(build_arguments(silent)[1:]) == silent


def test_an_unknown_viewer_or_one_unfit_for_the_part_fails_with_its_code(work, tmp_path):
    # El registro sale del catálogo: todos los visores se pueden exportar.
    assert set(OFFSCREEN_VIEWERS) == set(VIEWERS)
    cases = {"export-viewer-unavailable": [("banjo", "")], "export-part-missing": [("roll", "kazoo")],
             "export-nothing-to-show": []}
    for code, viewers in cases.items():
        with pytest.raises(CodedError) as raised:
            build_plan(request_for(work, tmp_path, viewers=viewers))
        assert raised.value.info.code == code
    with pytest.raises(CodedError) as raised:
        build_plan(request_for(work, tmp_path, has_background_video=True))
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


def test_the_ffmpeg_commands_ask_for_h264_bt709_and_the_background_video_at_the_speed(work, tmp_path):
    (work.root / "Video").mkdir(exist_ok=True)
    proxy = work.root / "Video" / "proxy.mkv"
    proxy.write_bytes(b"")
    document = json.loads(work.work_file.read_text())
    work.work_file.write_text(json.dumps({**document, "proxy": str(proxy)}))
    plan = build_plan(request_for(work, tmp_path, has_background_video=True, speed=0.8, start_seconds=2.0))
    assert plan.frames.video_band_height == 432 and plan.background_video == proxy
    command = video_command(replace(plan, encoder="h264_nvenc"), tmp_path / "v.mp4")
    assert command[command.index("-s") + 1] == "1920x1080" and command[command.index("-pix_fmt") + 1] == "bgra"
    assert command[command.index("-ss") + 1] == "2.000000"
    graph = command[command.index("-filter_complex") + 1]
    assert "setpts=(PTS-STARTPTS)/0.8" in graph and "pad=1920:432" in graph and "bt709" in graph
    assert command[command.index("-c:v") + 1] == "h264_nvenc" and "-cq" in command
    assert command[command.index("-frames:v") + 1] == str(plan.frames.frame_count)
    assert encoder_arguments("libx264", 60)[-2:] == ["-g", "120"]
    mux = mux_command(plan, tmp_path / "v.mp4", tmp_path / "a.wav", tmp_path / "o.mp4")
    assert mux[mux.index("-c:v") + 1] == "copy" and mux[mux.index("-c:a") + 1] == "aac"


def test_the_viewers_stack_under_the_band_and_the_frame_depends_only_on_time(work, tmp_path):
    plan = replace(build_plan(request_for(work, tmp_path)).frames, width=640, height=360, video_band_height=144)
    stage = StageFrames(plan)
    first = stage.render(30)
    assert first == stage.render(30) and first == StageFrames(plan).render(30)
    assert first != stage.render(45)
    pixels = image_bytes(first).reshape(360, 640, 4)
    background = np.array([theme.BACKGROUND.blue(), theme.BACKGROUND.green(), theme.BACKGROUND.red(), 255])
    assert (pixels[:144] == background).all(), "la franja del video la pone ffmpeg"
    assert not (pixels[144:] == background).all()
    # Los 2 visores con la proporción 3:2: el teclado del piano está en el primero y la tablatura en el segundo.
    piano_bottom = 144 + round(216 * 3 / 5)

    def row_lightness(y: int) -> float:
        return float(np.median([first.pixelColor(x, y).lightness() for x in range(0, 640, 3)]))

    assert row_lightness(piano_bottom - 6) > 150, "teclas blancas al pie del piano"
    assert row_lightness(piano_bottom + 20) < 80, "fondo oscuro de la tablatura"


def test_the_transposition_shifts_the_lit_keys(work, tmp_path):
    plan = replace(build_plan(request_for(work, tmp_path, viewers=[("piano", "")])).frames, width=880, height=300)
    plain = StageFrames(plan).render(30)
    shifted = StageFrames(replace(plan, transpose=5)).render(30)
    assert plain != shifted


def test_the_string_and_fingering_viewers_export_with_their_saved_options(work, tmp_path):
    """F9a y F9b en el video: cada visor de las 2 familias tiene su escena fuera de pantalla, lee la parte con las
    opciones de view.json (`stage.viewer_options`) y su cuadro depende solo del tiempo."""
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
    """F9c en el video: la batería con su vista y sus carriles ocultos, la voz con su curva y su letra, el karaoke con
    el aspecto de la app y el pentagrama en altura escrita; cada cuadro depende solo del tiempo."""
    work = make_video_work(tmp_path / "cancion", 5.0, with_song=True,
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
    # La obra tiene letra: sin modo elegido la voz sale con el rollo y el karaoke al costado.
    side_by_side = voice_stage.frames[0]
    assert isinstance(side_by_side,
                      SplitFrame) and not side_by_side.is_vertical and side_by_side.weights == list(VOICE_BOTH_WEIGHTS)
    voice, voice_karaoke = (frame.scene for frame in side_by_side.frames)
    assert voice.curve is not None and not voice.is_lyrics_visible and len(voice_karaoke.lines) == 3
    # El tenor se escribe una octava arriba de como suena: en altura escrita el pentagrama no es el de la real.
    concert = replace(voice_plan, viewer_options={**voice_plan.viewer_options, "staff": {"pitch": "concert"}})
    assert voice_stage.render(30) != StageFrames(concert).render(30)
    for frames in (stage, voice_stage):
        # La imagen se guarda en una variable: `image_bytes` es una vista de su memoria, que si el QImage se libera
        # (un temporal) queda apuntando a memoria ajena y la comprobación de píxeles lee basura según el montón.
        image = frames.render(30)
        pixels = image_bytes(image).reshape(480, 640, 4)
        for top, bottom in ((0, 240), (300, 480)):
            region = pixels[top:bottom]
            assert not (region == region[0, 0]).all(axis=2).all()


# El trabajo entero --------------------------------------------------------------------------------------------------


def probe(path: Path) -> dict:
    output = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                             "stream=codec_type,codec_name,width,height,r_frame_rate,nb_frames,color_space",
                             "-show_entries", "format=duration", "-of", "json", str(path)],
                            capture_output=True, text=True, check=True).stdout
    return json.loads(output)


def gpu_lock():
    """El candado de la GPU de la máquina si está libre (si no, la prueba usa libx264)."""
    if GPU_LOCK is None or not GPU_LOCK.parent.is_dir() or not video_export.is_nvenc_working():
        return None
    lock = FileLock(GPU_LOCK)
    try:
        lock.acquire(blocking=False)
    except Timeout:
        return None
    return lock


def run_export(arguments: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([*engines.CLI_PROGRAM, *arguments], capture_output=True, text=True, timeout=300,
                          env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, check=False)


def test_the_job_leaves_a_valid_mp4_of_a_5_second_work(tmp_path):
    work = make_video_work(tmp_path / "corta", 5.0, with_video=True)
    output = tmp_path / "videos" / "corta.mp4"
    lock = gpu_lock()
    encoder = "nvenc" if lock is not None else "libx264"
    try:
        result = run_export(build_arguments(ExportRequest(
            work.root, output, viewers=[("piano", ""), ("roll", "bass")], has_background_video=True, speed=1.25,
            pitch_semitones=-1, encoder=encoder)))
    finally:
        if lock is not None:
            lock.release()
    assert result.returncode == 0, result.stdout[-2000:]
    events = [json.loads(line[len(PREFIX):]) for line in result.stdout.splitlines() if line.startswith(PREFIX)]
    assert [event["step"] for event in events if event["event"] == "done"][-1] == "mux-video"
    streams = {stream["codec_type"]: stream for stream in probe(output)["streams"]}
    video, audio = streams["video"], streams["audio"]
    assert (video["codec_name"], video["width"], video["height"], video["r_frame_rate"]) == ("h264", 1920, 1080, "30/1")
    assert video["color_space"] == "bt709" and int(video["nb_frames"]) == 120
    assert audio["codec_name"] == "aac"
    assert float(probe(output)["format"]["duration"]) == pytest.approx(5.0 / 1.25, abs=0.05)
    assert sorted(path.name for path in output.parent.iterdir()) == ["corta.mp4"], "sin intermedios"


def test_cancelling_the_job_leaves_nothing_half_written(tmp_path):
    work = make_video_work(tmp_path / "larga", 20.0)
    output = tmp_path / "videos" / "larga.mp4"
    process = subprocess.Popen([*engines.CLI_PROGRAM, *build_arguments(ExportRequest(
        work.root, output, fps=60, encoder="libx264", workers=1))], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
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
