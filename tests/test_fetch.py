import io
import json
import os
import subprocess
from pathlib import Path

import pytest
from mix_work import make_video
from work_factory import create_work

from zapada import progress
from zapada.errors import CodedError, ErrorInfo
from zapada.progress import ProgressReporter, parse_line
from zapada.runtime import video_encoders
from zapada.works import fetch, media_convert, media_download, media_listing
from zapada.works.media_convert import FetchError
from zapada.works.work import mix_proxy_owner

CARD_SUFFIXES = ("_nvenc", "_qsv", "_amf")


@pytest.fixture(autouse=True)
def proxy_encoder_without_card(monkeypatch):
    """The proxies these tests make leave the graphics card alone: OpenH264, or VideoToolbox on a Mac (Apple's
    software encoder where there is no hardware one)."""
    def is_working_without_card(encoder: str, purpose: str) -> bool:
        return not encoder.endswith(CARD_SUFFIXES) and video_encoders.is_encoder_working(encoder, purpose)

    monkeypatch.setattr(media_convert, "choose_encoder", lambda video_format, purpose: video_encoders.choose_encoder(
        video_format, purpose, is_working=is_working_without_card))


def test_slugify_filename_removes_accents_and_symbols():
    assert fetch.slugify_filename("Piece Nº 1 (Example).mp4") == "Piece-No-1-Example"


def test_slugify_filename_rejects_empty_slug():
    with pytest.raises(FetchError):
        fetch.slugify_filename("???.mp4")


def test_parse_frame_rate():
    assert media_convert.parse_frame_rate("25/1") == 25.0
    assert media_convert.parse_frame_rate("30000/1001") == 29.97
    with pytest.raises(FetchError):
        media_convert.parse_frame_rate("0/0")


def test_parse_download_report_reads_last_report_line():
    stdout = "noise\n/tmp/a/video.mp4\t12345\n"
    assert media_download.parse_download_report(stdout) == (Path("/tmp/a/video.mp4"), 12345)
    assert media_download.parse_download_report("/x/audio.webm\t0\n") == (Path("/x/audio.webm"), 0)
    with pytest.raises(FetchError):
        media_download.parse_download_report("nothing")


def fake_which(found: dict):
    return lambda name: found.get(name)


def set_home(monkeypatch, home: Path) -> None:
    """The user's folder for Path.home(): HOME on POSIX, USERPROFILE on Windows."""
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))


def make_nvm_node(home: Path, version: str) -> Path:
    node_path = home / ".nvm" / "versions" / "node" / version / "bin" / "node"
    node_path.parent.mkdir(parents=True)
    node_path.write_text("", encoding="utf-8")
    return node_path


def test_download_command_uses_required_flags(monkeypatch):
    monkeypatch.setattr(media_download.shutil, "which", fake_which({"node": "/opt/node/bin/node"}))
    command = media_download.build_download_command("https://example.com/v", fetch.VIDEO_FORMAT,
                                                    Path("/t/video.%(ext)s"))
    for flag in ("--ignore-config", "--no-update", "--no-playlist", "-N", "16", "--newline", "--progress"):
        assert flag in command
    assert command[command.index("--progress-template") + 1] == media_download.YT_DLP_PROGRESS_TEMPLATE
    assert command[-1] == "https://example.com/v"


def test_a_playlist_link_is_refused_before_anything_is_downloaded():
    with pytest.raises(FetchError) as error:
        fetch.resolve_source("https://www.youtube.com/playlist?list=PLabc")
    assert error.value.info.code == "collection-unsupported"


def test_metadata_of_a_list_is_refused_and_not_saved(monkeypatch, tmp_path):
    listing = json.dumps({"_type": "playlist", "title": "Some list", "entries": []})
    monkeypatch.setattr(media_download, "run_command",
                        lambda command, operation: subprocess.CompletedProcess(command, 0, stdout=listing, stderr=""))
    info_file = tmp_path / "info.json"
    with pytest.raises(FetchError) as error:
        media_download.fetch_metadata("https://soundcloud.com/artist/sets/some-list", info_file)
    assert error.value.info.code == "collection-unsupported"
    assert not info_file.exists()


def test_a_video_link_with_a_list_downloads_only_the_video(monkeypatch):
    monkeypatch.setattr(media_download, "find_js_runtime", lambda: "node:/usr/bin/node")
    command = media_download.build_download_command("https://www.youtube.com/watch?v=abc&list=PLxyz", "best",
                                                    Path("/t/video.%(ext)s"))
    assert "--no-playlist" in command and "--yes-playlist" not in command


def test_no_yt_dlp_command_reads_the_user_configuration(monkeypatch, tmp_path):
    calls = []

    def capture(command, operation):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="{}", stderr="")

    monkeypatch.setattr(media_download, "run_command", capture)
    media_download.fetch_metadata("https://example.com/v")
    media_download.list_search_candidates("song", 3)
    commands = [*calls, media_download.build_download_command("https://example.com/v", "best", tmp_path / "x"),
                media_listing.build_search_command("song", 3)]
    assert all(command[1:5] == ["-m", "yt_dlp", "--ignore-config", "--no-update"] for command in commands)


def test_yt_dlp_progress_line_uses_exact_total_then_estimate():
    assert media_download.parse_yt_dlp_progress_line("@@yt-dlp 1024 252182 NA") == (1024, 252182)
    assert media_download.parse_yt_dlp_progress_line("@@yt-dlp 2048 NA 900000.5") == (2048, 900000)
    assert media_download.parse_yt_dlp_progress_line("@@yt-dlp 4096 NA NA") == (4096, None)


def test_yt_dlp_progress_line_ignores_other_output():
    assert media_download.parse_yt_dlp_progress_line("[youtube] abc: Downloading webpage") is None
    assert media_download.parse_yt_dlp_progress_line("@@yt-dlp NA NA NA") is None
    assert media_download.parse_yt_dlp_progress_line("@@yt-dlp 12") is None


def test_ffmpeg_progress_line_reads_out_time():
    assert media_convert.parse_ffmpeg_progress_line("out_time_us=12500000") == 12.5
    assert media_convert.parse_ffmpeg_progress_line("out_time_us=-9000") == 0.0
    assert media_convert.parse_ffmpeg_progress_line("out_time_us=N/A") is None
    assert media_convert.parse_ffmpeg_progress_line("frame=120") is None


def test_ffmpeg_progress_flags_go_before_the_inputs():
    command = media_convert.with_ffmpeg_progress(["ffmpeg", "-y", "-i", "a.mkv", "b.wav"])
    assert command[:4] == ["ffmpeg", "-nostats", "-progress", "pipe:1"]
    assert command[4:] == ["-y", "-i", "a.mkv", "b.wav"]


def test_download_command_contains_resolved_js_runtime(monkeypatch):
    monkeypatch.setattr(media_download.shutil, "which", fake_which({"node": "/opt/node/bin/node"}))
    command = media_download.build_download_command("https://example.com/v", fetch.AUDIO_FORMAT,
                                                    Path("/t/audio.%(ext)s"))
    assert command[command.index("--js-runtimes") + 1] == f"node:{os.path.abspath('/opt/node/bin/node')}"


def test_find_js_runtime_prefers_deno(monkeypatch):
    monkeypatch.setattr(
        media_download.shutil, "which", fake_which({"deno": "/opt/deno/bin/deno", "node": "/usr/bin/node"})
    )
    assert media_download.find_js_runtime() == f"deno:{os.path.abspath('/opt/deno/bin/deno')}"


def make_bundle_with_deno(root: Path) -> Path:
    (root / "bin").mkdir()
    deno = root / "bin" / ("deno.exe" if os.name == "nt" else "deno")
    deno.write_text("")
    return deno


def test_the_installed_app_passes_its_own_deno_and_never_looks_at_path(monkeypatch, tmp_path):
    deno = make_bundle_with_deno(tmp_path)
    monkeypatch.setenv("ZAPADA_BUNDLE_DIR", str(tmp_path))
    monkeypatch.setattr(media_download.shutil, "which", fake_which({"deno": "/usr/bin/deno", "node": "/usr/bin/node"}))
    assert media_download.find_js_runtime() == f"deno:{deno}"
    command = media_download.build_download_command("https://youtu.be/x", fetch.AUDIO_FORMAT, Path("/t/a.%(ext)s"))
    assert command[command.index("--js-runtimes") + 1] == f"deno:{deno}"


def test_an_installed_app_without_its_deno_falls_back_to_the_machine(monkeypatch, tmp_path):
    monkeypatch.setenv("ZAPADA_BUNDLE_DIR", str(tmp_path))
    monkeypatch.setattr(media_download.shutil, "which", fake_which({"node": "/usr/bin/node"}))
    assert media_download.find_js_runtime() == f"node:{os.path.abspath('/usr/bin/node')}"


def test_find_js_runtime_takes_node_from_path(monkeypatch):
    monkeypatch.setattr(media_download.shutil, "which", fake_which({"node": "/usr/bin/node"}))
    assert media_download.find_js_runtime() == f"node:{os.path.abspath('/usr/bin/node')}"


def test_find_js_runtime_falls_back_to_highest_nvm_version(monkeypatch, tmp_path):
    set_home(monkeypatch, tmp_path)
    monkeypatch.setattr(media_download.shutil, "which", fake_which({}))
    make_nvm_node(tmp_path, "v24.21.0")
    expected = make_nvm_node(tmp_path, "v24.22.3")
    make_nvm_node(tmp_path, "v9.11.0")
    assert media_download.find_js_runtime() == f"node:{expected}"


def test_find_js_runtime_compares_nvm_versions_numerically(monkeypatch, tmp_path):
    set_home(monkeypatch, tmp_path)
    monkeypatch.setattr(media_download.shutil, "which", fake_which({}))
    make_nvm_node(tmp_path, "v9.11.0")
    expected = make_nvm_node(tmp_path, "v10.2.0")
    assert media_download.find_js_runtime() == f"node:{expected}"


def test_find_js_runtime_raises_when_nothing_is_installed(monkeypatch, tmp_path):
    set_home(monkeypatch, tmp_path)
    monkeypatch.setattr(media_download.shutil, "which", fake_which({}))
    with pytest.raises(FetchError) as caught:
        media_download.find_js_runtime()
    assert caught.value.info.code == "js-runtime-missing"


def test_proxy_command_matches_contract(monkeypatch):
    monkeypatch.setattr(media_convert, "choose_encoder", lambda video_format, purpose: video_encoders.OPENH264_ENCODER)
    command = media_convert.build_proxy_command(Path("o.mkv"), "opus", Path("p.mp4"))
    joined = " ".join(command)
    assert ("-vf scale=-2:720 -c:v libopenh264 -rc_mode bitrate -b:v 8294k -profile:v high -g 1 -bf 0 -pix_fmt yuv420p"
            in joined)
    assert "-c:a copy -movflags +faststart" in joined


def test_the_proxy_uses_the_card_encoder_with_nv12_and_all_key_frames(monkeypatch):
    monkeypatch.setattr(media_convert, "choose_encoder", lambda video_format, purpose: "h264_nvenc")
    command = media_convert.build_proxy_command(Path("o.mkv"), "opus", Path("p.mp4"))
    assert command[command.index("-c:v") + 1] == "h264_nvenc" and command[command.index("-cq") + 1] == "18"
    assert command[command.index("-g") + 1] == "1" and command[command.index("-bf") + 1] == "0"
    assert command[command.index("-pix_fmt") + 1] == "nv12"


def test_proxy_command_reencodes_audio_that_mp4_cannot_copy(monkeypatch):
    monkeypatch.setattr(media_convert, "choose_encoder", lambda video_format, purpose: video_encoders.OPENH264_ENCODER)
    command = media_convert.build_proxy_command(Path("o.mkv"), "pcm_s16le", Path("p.mp4"))
    assert command[command.index("-c:a") + 1] == "aac"


def test_audio_command_is_pcm_44100_stereo():
    joined = " ".join(media_convert.build_audio_command(Path("o.mkv"), Path("a.wav")))
    assert "-c:a pcm_s16le -ar 44100 -ac 2" in joined


def test_decode_error_lines_ignores_known_opus_warning():
    stderr = "[opus] Error parsing Opus packet header.\nreal failure\n"
    assert media_convert.decode_error_lines(stderr) == ["real failure"]


def test_a_failed_conversion_leaves_no_temporary(tmp_path):
    final = tmp_path / "out.mp4"
    with pytest.raises(FetchError), fetch.atomic_destination(final):
        media_convert.run_command(["false"], "test")
    assert list(tmp_path.iterdir()) == []


def test_run_command_reports_missing_binary():
    with pytest.raises(FetchError):
        media_convert.run_command(["no-such-binary"], "test")


def test_cli_returns_error_code_for_missing_source(tmp_path, capsys):
    assert fetch.main(["http://127.0.0.1:9/no", str(tmp_path / "work")]) == 1
    assert "Error" in capsys.readouterr().err


@pytest.fixture(scope="module")
def sample_clip(tmp_path_factory):
    clip = tmp_path_factory.mktemp("clip") / "Test piece.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=2",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "mpeg4", "-c:a", "aac",
         "-pix_fmt", "yuv420p", str(clip)],
        check=True,
    )
    return clip


def run_fetch(source: Path, work_dir: Path) -> tuple[fetch.WorkPaths, list[dict]]:
    stream = io.StringIO()
    paths = fetch.fetch_work(str(source), work_dir, reporter=ProgressReporter(stream))
    return paths, [parse_line(line) for line in stream.getvalue().splitlines()]


def test_fetch_local_file_end_to_end_and_idempotent(sample_clip, tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    monkeypatch.setattr(progress, "MIN_INTERVAL_SECONDS", 0.0)
    work_dir = tmp_path / "work"

    paths, events = run_fetch(sample_clip, work_dir)

    work = json.loads(paths.work_file.read_text(encoding="utf-8"))
    assert work["id"] == "Test-piece"
    assert work["title"] == "Test piece"
    assert (work["width"], work["height"], work["fps"]) == (640, 360, 25.0)
    owner = mix_proxy_owner(work_dir, "Test-piece")
    assert work["proxy"] == str(tmp_path / "proxies" / f"{owner}-720-intra.mp4")
    assert Path(work["proxy"]).is_file()
    assert paths.audio_file.stat().st_size > 100_000
    assert (paths.video_dir / "original.mkv").is_file()
    planned = [step["id"] for step in events[0]["steps"]]
    assert events[0]["event"] == "plan" and planned == [step.id for step in fetch.FILE_PLAN]
    assert sorted(event["step"] for event in events if event["event"] == "done") == sorted(planned)
    assert [event["milestone"] for event in events if event["event"] == "ready"] == ["audio"]
    timed = {event["step"] for event in events if event["event"] == "progress" and event["unit"] == "seconds"}
    assert {"remux", "proxy", "audio-wav"} <= timed

    checksums = {path: path.read_bytes() for path in (paths.work_file, paths.audio_file)}
    _, second = run_fetch(sample_clip, work_dir)
    skipped = [event["step"] for event in second if event["event"] == "skip"]
    assert sorted(skipped) == sorted(planned)
    assert [event["milestone"] for event in second if event["event"] == "ready"] == ["audio"]
    assert all(path.read_bytes() == content for path, content in checksums.items())


def test_two_works_imported_from_files_with_the_same_name_get_their_own_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    durations = {}
    for folder, seconds in (("a", 1), ("b", 2)):
        source = tmp_path / folder / "song.mp4"
        source.parent.mkdir()
        make_video(source, seconds)
        paths, _ = run_fetch(source, tmp_path / f"work-{folder}")
        proxy = Path(json.loads(paths.work_file.read_text(encoding="utf-8"))["proxy"])
        durations[proxy] = media_convert.summarize_probe(media_convert.probe_media(proxy))["duration"]

    assert len(durations) == 2
    assert sorted(round(duration) for duration in durations.values()) == [1, 2]


def test_a_video_work_without_a_proxy_gets_a_new_one_when_fetch_runs_again(sample_clip, tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths, _ = run_fetch(sample_clip, tmp_path / "work")
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    Path(document["proxy"]).unlink()
    paths.work_file.write_text(json.dumps({**document, "proxy": ""}), encoding="utf-8")
    (paths.analysis_dir / "thumb.jpg").unlink()

    run_fetch(sample_clip, paths.root)

    proxy = Path(json.loads(paths.work_file.read_text(encoding="utf-8"))["proxy"])
    assert proxy.is_file() and proxy.parent == tmp_path / "proxies"
    assert (paths.analysis_dir / "thumb.jpg").is_file()


def test_a_site_id_with_separators_makes_a_valid_proxy_name(tmp_path):
    name = fetch.proxy_path_for(fetch.WorkPaths(tmp_path), "https://example.com/a b").name
    assert name.startswith("https-example.com-a-b-") and "/" not in name


@pytest.mark.parametrize("is_score", [False, True])
def test_redoing_an_import_keeps_the_original_until_the_new_copy_is_in_place(tmp_path, monkeypatch, is_score):
    paths = fetch.WorkPaths(tmp_path / "work")
    paths.video_dir.mkdir(parents=True)
    previous = paths.video_dir / "original.flac"
    previous.write_bytes(b"the original")
    source = tmp_path / ("score.musicxml" if is_score else "song.wav")
    if is_score:
        source.write_text("<score-partwise/>")
    else:
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", str(source)],
                       check=True)

    def fail_copy(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(fetch.shutil, "copyfile", fail_copy)
    reporter = ProgressReporter(io.StringIO())
    with pytest.raises(OSError):
        if is_score:
            fetch.fetch_score_work(source, paths, None, True, None, reporter)
        else:
            fetch.fetch_audio_file_work(source, paths, None, True, None, reporter)

    assert previous.read_bytes() == b"the original"
    assert [path.name for path in paths.video_dir.iterdir()] == ["original.flac"]


def test_download_command_reuses_the_info_json_instead_of_extracting_again(tmp_path):
    info = tmp_path / "info.json"
    with_info = media_download.build_download_command("https://youtu.be/x", fetch.AUDIO_FORMAT, tmp_path / "a.%(ext)s",
                                                      info)
    assert with_info[with_info.index("--load-info-json") + 1] == str(info)
    assert "https://youtu.be/x" not in with_info and "--js-runtimes" not in with_info
    assert with_info[with_info.index("-f") + 1] == fetch.AUDIO_FORMAT
    without = media_download.build_download_command("https://youtu.be/x", fetch.AUDIO_FORMAT, tmp_path / "a.%(ext)s")
    assert "--load-info-json" not in without and without[-1] == "https://youtu.be/x"


def test_metadata_is_saved_for_the_downloads(tmp_path, monkeypatch):
    monkeypatch.setattr(media_download, "run_command", lambda command, description: subprocess.CompletedProcess(
        command, 0, stdout='{"id": "x"}', stderr=""))
    info = tmp_path / "Video" / ".info.json"
    assert media_download.fetch_metadata("https://youtu.be/x", info) == {"id": "x"}
    assert json.loads(info.read_text(encoding="utf-8")) == {"id": "x"}


def test_decode_errors_fail_the_step_that_decoded_the_file():
    media_convert.raise_on_decode_errors("[opus] Error parsing Opus packet header.\n", "audio")
    with pytest.raises(FetchError) as caught:
        media_convert.raise_on_decode_errors("[h264] error while decoding MB 3 4\n", "video")
    assert caught.value.info == ErrorInfo("decode-errors", {"media": "video"}, "[h264] error while decoding MB 3 4")


def test_audio_wav_fails_on_a_corrupt_audio_stream(tmp_path, monkeypatch):
    monkeypatch.setattr(media_convert, "run_ffmpeg", lambda *args: (0, "[aac] channel element 0.0 is not allocated\n"))
    paths = fetch.WorkPaths(tmp_path)
    paths.transcription_dir.mkdir(parents=True)
    with pytest.raises(FetchError) as caught:
        fetch.extract_audio_wav(paths, tmp_path / "a.webm", 2.0, True, ProgressReporter(io.StringIO()))
    assert caught.value.info.code == "decode-errors" and caught.value.info.params == {"media": "audio"}


def test_url_import_extracts_the_audio_and_announces_it_before_the_video_finishes(tmp_path, monkeypatch):
    import threading
    video_released = threading.Event()
    paths = fetch.WorkPaths(tmp_path)
    paths.video_dir.mkdir(parents=True)
    paths.transcription_dir.mkdir(parents=True)
    reporter = ProgressReporter(io.StringIO())
    order = []

    def fake_download(url, selector, name, directory, reporter, info_file=None, group=None):
        if name == "video":
            assert video_released.wait(5), "the audio never announced it was ready"
            order.append("video-downloaded")
        else:
            order.append("audio-downloaded")
        target = directory / f"{name}.bin"
        target.write_bytes(b"x")
        return target

    def fake_extract(paths, source, duration, force, reporter):
        order.append("audio-wav")
        reporter.ready(fetch.AUDIO_MILESTONE)
        video_released.set()

    monkeypatch.setattr(fetch, "download_stream", fake_download)
    monkeypatch.setattr(fetch, "extract_audio_wav", fake_extract)

    def fake_ffmpeg(command, operation, *args, **kwargs):
        order.append(operation)
        Path(command[-1]).write_bytes(b"x")

    monkeypatch.setattr(fetch, "run_ffmpeg_checked", fake_ffmpeg)
    fetch.create_original_from_url("https://youtu.be/x", paths, 2.0, False, reporter)
    assert order == ["audio-downloaded", "audio-wav", "video-downloaded", "merge"]
    assert not (paths.video_dir / fetch.DOWNLOAD_DIR_NAME).exists()


def test_a_url_import_fails_as_soon_as_one_download_fails(tmp_path, monkeypatch):
    """The audio download fails at once: the video one is stopped instead of running to its end, and the only
    failure reported is the audio one (the stopped step leaves no failure of its own)."""
    import sys
    import time

    def fake_command(url, selector, output_template, info_file=None):
        if "audio" in str(output_template):
            return [sys.executable, "-c", "import sys; print('no audio here'); sys.exit(1)"]
        return [sys.executable, "-c", "import time; time.sleep(60)"]

    monkeypatch.setattr(media_download, "build_download_command", fake_command)
    paths = fetch.WorkPaths(tmp_path)
    paths.video_dir.mkdir(parents=True)
    stream = io.StringIO()
    started = time.monotonic()
    with pytest.raises(FetchError) as caught:
        fetch.create_original_from_url("https://youtu.be/x", paths, 2.0, False, ProgressReporter(stream))
    assert time.monotonic() - started < 20
    assert caught.value.info.code == "command-failed" and caught.value.info.params["operation"] == "download-audio"
    events = [parse_line(line) for line in stream.getvalue().splitlines()]
    assert [event["step"] for event in events if event and event["event"] == "fail"] == ["download-audio"]
    assert not (paths.video_dir / fetch.DOWNLOAD_DIR_NAME).exists()


def test_plans_group_their_steps_and_have_no_verify_step():
    for plan in (fetch.URL_PLAN, fetch.FILE_PLAN, fetch.AUDIO_FILE_PLAN, fetch.MIDI_FILE_PLAN, fetch.SPOTIFY_PLAN):
        assert all(step.group for step in plan)
        assert "verify" not in [step.id for step in plan]
    assert {step.group for step in fetch.URL_PLAN} == {"download", "prepare-video"}
    assert [step.id for step in fetch.URL_PLAN if step.group == "download"] == [
        "metadata", "download-video", "download-audio", "audio-wav", "merge"]


def test_redoing_fetch_keeps_what_the_user_chose(tmp_path):
    chosen = {"title": "My title", "artist": "Edited artist", "created": "2020-01-01T00:00:00+00:00",
              "mix": {"version": 1, "tracks": {}}, "lyrics_language": "es"}
    paths = create_work(tmp_path, id="old", **chosen)
    identity = {"id": "new", "title": "Site title", "source_url": "https://example.com/v", "uploader": "Site",
                "artist": "Site artist"}
    summary = {"duration": 61.5, "fps": 30.0, "width": 640, "height": 360}
    fetch.save_work_file(paths, identity, summary, None, fetch.MediaKind.VIDEO, paths.video_dir / "original.mkv",
                         True, ProgressReporter(io.StringIO()))
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    assert {key: document[key] for key in chosen} == chosen
    assert document["duration"] == 61.5 and document["id"] == "new" and document["uploader"] == "Site"


def test_redoing_fetch_replaces_an_unreadable_work_json(tmp_path):
    paths = fetch.WorkPaths(tmp_path)
    paths.transcription_dir.mkdir(parents=True)
    paths.work_file.write_text("[]", encoding="utf-8")
    identity = {"id": "new", "title": "Site title", "source_url": "", "uploader": ""}
    summary = {"duration": 1.0, "fps": 0.0, "width": 0, "height": 0}
    fetch.save_work_file(paths, identity, summary, None, fetch.MediaKind.AUDIO, paths.video_dir / "original.flac",
                         True, ProgressReporter(io.StringIO()))
    assert json.loads(paths.work_file.read_text(encoding="utf-8"))["title"] == "Site title"


def test_a_new_download_clears_what_an_interrupted_one_left(tmp_path):
    paths = fetch.WorkPaths(tmp_path / "work")
    (paths.video_dir / fetch.DOWNLOAD_DIR_NAME).mkdir(parents=True)
    (paths.video_dir / fetch.DOWNLOAD_DIR_NAME / "video.part").write_bytes(b"half")

    folder = fetch.fresh_download_dir(paths)

    assert folder == paths.video_dir / ".download" and not folder.exists()


def make_encoder_missing(monkeypatch):
    def missing():
        raise CodedError("video-encoder-missing", format="H.264")

    monkeypatch.setattr(media_convert, "choose_encoder", lambda video_format, purpose: missing())


def test_with_no_video_encoder_fetch_writes_the_work_without_a_proxy_and_skips_the_step_with_its_reason(
        sample_clip, tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    make_encoder_missing(monkeypatch)

    paths, events = run_fetch(sample_clip, tmp_path / "work")

    work = json.loads(paths.work_file.read_text(encoding="utf-8"))
    assert work["proxy"] == "" and work["original"] == "Video/original.mkv"
    skipped = [event for event in events if event["event"] == "skip" and event["step"] == "proxy"]
    assert [event["error"]["code"] for event in skipped] == ["proxy-skipped"]
    assert not [event for event in events if event["event"] == "fail"]
    assert (paths.analysis_dir / "thumb.jpg").is_file() and paths.audio_file.is_file()
    assert not (tmp_path / "proxies").exists() or not list((tmp_path / "proxies").iterdir())


def test_a_proxy_encode_that_fails_does_not_abort_the_fetch(sample_clip, tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))

    real_run = fetch.run_ffmpeg_checked

    def run_checked(command, step, duration, reporter, decoded_media=""):
        if step == "proxy":
            raise FetchError("command-failed", "Error while opening encoder", operation=step, exit_code=234)
        real_run(command, step, duration, reporter, decoded_media)

    monkeypatch.setattr(fetch, "run_ffmpeg_checked", run_checked)

    paths, events = run_fetch(sample_clip, tmp_path / "work")

    assert json.loads(paths.work_file.read_text(encoding="utf-8"))["proxy"] == ""
    skipped = [event for event in events if event["event"] == "skip" and event["step"] == "proxy"]
    assert skipped and skipped[0]["error"]["detail"] == "Error while opening encoder"
    assert not (tmp_path / "proxies").exists() or not list((tmp_path / "proxies").iterdir())


def test_retrying_the_import_after_a_skipped_proxy_fills_the_proxy_and_redoes_nothing_else(
        sample_clip, tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    with monkeypatch.context() as without_encoder:
        make_encoder_missing(without_encoder)
        paths, _ = run_fetch(sample_clip, tmp_path / "work")
    original = paths.video_dir / "original.mkv"
    before = (original.stat().st_mtime_ns, paths.audio_file.stat().st_mtime_ns)

    _, events = run_fetch(sample_clip, paths.root)

    proxy = Path(json.loads(paths.work_file.read_text(encoding="utf-8"))["proxy"])
    assert proxy.is_file() and proxy.parent == tmp_path / "proxies"
    assert (original.stat().st_mtime_ns, paths.audio_file.stat().st_mtime_ns) == before
    done = {event["step"] for event in events if event["event"] == "done"}
    assert "proxy" in done and "remux" not in done and "audio-wav" not in done
