import json
import subprocess
from pathlib import Path

import pytest

from piano_lab import fetch
from piano_lab.fetch import FetchError


def test_slugify_filename_removes_accents_and_symbols():
    assert fetch.slugify_filename("Balada Nº 1 (Chopín).mp4") == "Balada-No-1-Chopin"


def test_slugify_filename_rejects_empty_slug():
    with pytest.raises(FetchError):
        fetch.slugify_filename("???.mp4")


def test_parse_frame_rate():
    assert fetch.parse_frame_rate("25/1") == 25.0
    assert fetch.parse_frame_rate("30000/1001") == 29.97
    with pytest.raises(FetchError):
        fetch.parse_frame_rate("0/0")


def test_parse_download_report_reads_last_report_line():
    stdout = "ruido\n/tmp/a/video.mp4\t12345\n"
    assert fetch.parse_download_report(stdout) == (Path("/tmp/a/video.mp4"), 12345)
    assert fetch.parse_download_report("/x/audio.webm\t0\n") == (Path("/x/audio.webm"), 0)
    with pytest.raises(FetchError):
        fetch.parse_download_report("nada")


def fake_which(found: dict):
    return lambda name: found.get(name)


def make_nvm_node(home: Path, version: str) -> Path:
    node_path = home / ".nvm" / "versions" / "node" / version / "bin" / "node"
    node_path.parent.mkdir(parents=True)
    node_path.write_text("", encoding="utf-8")
    return node_path


def test_download_command_uses_required_flags(monkeypatch):
    monkeypatch.setattr(fetch.shutil, "which", fake_which({"node": "/opt/node/bin/node"}))
    command = fetch.build_download_command("https://example.com/v", fetch.VIDEO_FORMAT, Path("/t/video.%(ext)s"))
    for flag in ("--no-update", "--no-playlist", "-N", "16"):
        assert flag in command
    assert command[-1] == "https://example.com/v"


def test_download_command_contains_resolved_js_runtime(monkeypatch):
    monkeypatch.setattr(fetch.shutil, "which", fake_which({"node": "/opt/node/bin/node"}))
    command = fetch.build_download_command("https://example.com/v", fetch.AUDIO_FORMAT, Path("/t/audio.%(ext)s"))
    assert command[command.index("--js-runtimes") + 1] == "node:/opt/node/bin/node"


def test_find_js_runtime_prefers_deno(monkeypatch):
    monkeypatch.setattr(
        fetch.shutil, "which", fake_which({"deno": "/opt/deno/bin/deno", "node": "/usr/bin/node"})
    )
    assert fetch.find_js_runtime() == "deno:/opt/deno/bin/deno"


def test_find_js_runtime_takes_node_from_path(monkeypatch):
    monkeypatch.setattr(fetch.shutil, "which", fake_which({"node": "/usr/bin/node"}))
    assert fetch.find_js_runtime() == "node:/usr/bin/node"


def test_find_js_runtime_falls_back_to_highest_nvm_version(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(fetch.shutil, "which", fake_which({}))
    make_nvm_node(tmp_path, "v24.21.0")
    expected = make_nvm_node(tmp_path, "v24.22.3")
    make_nvm_node(tmp_path, "v9.11.0")
    assert fetch.find_js_runtime() == f"node:{expected}"


def test_find_js_runtime_compares_nvm_versions_numerically(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(fetch.shutil, "which", fake_which({}))
    make_nvm_node(tmp_path, "v9.11.0")
    expected = make_nvm_node(tmp_path, "v10.2.0")
    assert fetch.find_js_runtime() == f"node:{expected}"


def test_find_js_runtime_raises_when_nothing_is_installed(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(fetch.shutil, "which", fake_which({}))
    with pytest.raises(FetchError, match="Node.js o Deno"):
        fetch.find_js_runtime()


def test_proxy_command_matches_contract():
    command = fetch.build_proxy_command(Path("o.mkv"), "opus", Path("p.mp4"))
    joined = " ".join(command)
    assert "-vf scale=-2:720 -c:v libx264 -preset veryfast -crf 18 -g 1 -tune fastdecode -pix_fmt yuv420p" in joined
    assert "-c:a copy -movflags +faststart" in joined


def test_proxy_command_reencodes_audio_that_mp4_cannot_copy():
    command = fetch.build_proxy_command(Path("o.mkv"), "pcm_s16le", Path("p.mp4"))
    assert command[command.index("-c:a") + 1] == "aac"


def test_audio_command_is_pcm_44100_stereo():
    joined = " ".join(fetch.build_audio_command(Path("o.mkv"), Path("a.wav")))
    assert "-c:a pcm_s16le -ar 44100 -ac 2" in joined


def test_decode_error_lines_ignores_known_opus_warning():
    stderr = "[opus] Error parsing Opus packet header.\nreal failure\n"
    assert fetch.decode_error_lines(stderr) == ["real failure"]


def test_write_json_atomically_leaves_no_temporary(tmp_path):
    target = tmp_path / "obra.json"
    fetch.write_json_atomically(target, {"a": "ñ"})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": "ñ"}
    assert [entry.name for entry in tmp_path.iterdir()] == ["obra.json"]


def test_write_through_temporary_cleans_up_on_failure(tmp_path):
    final = tmp_path / "out.mp4"
    with pytest.raises(FetchError):
        fetch.write_through_temporary(final, lambda destination: ["false"], "prueba")
    assert list(tmp_path.iterdir()) == []


def test_run_command_reports_missing_binary():
    with pytest.raises(FetchError):
        fetch.run_command(["no-existe-este-binario"], "prueba")


def test_cli_returns_error_code_for_missing_source(tmp_path, capsys):
    assert fetch.main(["http://127.0.0.1:9/no", str(tmp_path / "obra")]) == 1
    assert "Error" in capsys.readouterr().err


@pytest.fixture(scope="module")
def sample_clip(tmp_path_factory):
    clip = tmp_path_factory.mktemp("clip") / "Pieza de prueba.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=2",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "libx264", "-c:a", "aac",
         "-pix_fmt", "yuv420p", str(clip)],
        check=True,
    )
    return clip


def test_fetch_local_file_end_to_end_and_idempotent(sample_clip, tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "PROXY_ROOT", tmp_path / "proxies")
    steps: list[tuple[str, float | None]] = []
    work_dir = tmp_path / "obra"

    paths = fetch.fetch_work(str(sample_clip), work_dir, on_progress=lambda step, fraction: steps.append((step, fraction)))

    work = json.loads(paths.work_file.read_text(encoding="utf-8"))
    assert work["id"] == "Pieza-de-prueba"
    assert work["title"] == "Pieza de prueba"
    assert (work["width"], work["height"], work["fps"]) == (640, 360, 25.0)
    assert work["proxy"] == str(tmp_path / "proxies" / "Pieza-de-prueba-720-intra.mp4")
    assert Path(work["proxy"]).is_file()
    assert paths.audio_file.stat().st_size > 100_000
    assert (paths.video_dir / "original.mkv").is_file()
    assert steps[0][1] == 0.0 and steps[-1][1] == 1.0

    checksums = {path: path.read_bytes() for path in (paths.work_file, paths.audio_file)}
    skipped: list[str] = []
    fetch.fetch_work(str(sample_clip), work_dir, on_progress=lambda step, fraction: skipped.append(step))
    assert sum("se omite" in step for step in skipped) == 4
    assert all(path.read_bytes() == content for path, content in checksums.items())
