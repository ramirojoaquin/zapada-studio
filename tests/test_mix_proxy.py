"""Proxy de Optimizar: clave de la configuración, render con progreso, resultado igual a la mezcla y cancelación."""
import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile
from mix_work import RATE, make_mix_work

from zapada.audio import mix_proxy
from zapada.audio.equalizer import EqSettings
from zapada.audio.mix_proxy import build_arguments, proxy_key, render_proxy
from zapada.progress import PREFIX, ProgressReporter
from zapada.works.work import mix_proxy_path

SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"


def test_the_key_changes_with_anything_that_changes_the_sound():
    base = proxy_key({"a": 1.0, "b": 0.5}, 0.8, 0, False, 1)
    assert proxy_key({"b": 0.5, "a": 1.0}, 0.8, 0, False, 1) == base
    assert proxy_key({"a": 1.0, "b": 0.50001}, 0.8, 0, False, 1) == base
    others = [proxy_key({"a": 1.0, "b": 0.4}, 0.8, 0, False, 1), proxy_key({"a": 1.0, "b": 0.5}, 0.9, 0, False, 1),
              proxy_key({"a": 1.0, "b": 0.5}, 0.8, 2, False, 1), proxy_key({"a": 1.0, "b": 0.5}, 0.8, 0, True, 1),
              proxy_key({"a": 1.0, "b": 0.5}, 0.8, 0, False, 2)]
    assert len({base, *others}) == 6


def test_proxy_path_lives_in_the_proxy_folder_with_the_work_id_and_a_hash_of_its_folder(tmp_path, monkeypatch):

    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    path = mix_proxy_path(tmp_path / "obra", "abc", "0123456789ab")
    assert path.parent == tmp_path / "proxies"
    assert path.name.startswith("abc-") and path.name.endswith("-mix-0123456789ab.flac")
    assert mix_proxy_path(tmp_path / "obra", "abc", "0123456789ab") == path
    assert mix_proxy_path(tmp_path / "x" / ".." / "obra", "abc", "0123456789ab") == path


def test_two_works_with_the_same_id_keep_their_own_proxies(tmp_path, monkeypatch):
    """Dos obras importadas del mismo archivo en carpetas distintas: cada una lista y borra solo lo suyo; los proxies
    con el nombre anterior (solo el id) cuentan como restos de cualquiera de las dos."""
    from zapada.works import work

    proxies = tmp_path / "proxies"
    proxies.mkdir()
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(proxies))
    first, second = tmp_path / "a" / "cancion", tmp_path / "b" / "cancion"
    first_proxy = work.mix_proxy_path(first, "cancion", "111111111111")
    second_proxy = work.mix_proxy_path(second, "cancion", "222222222222")
    legacy = proxies / "cancion-mix-333333333333.flac"
    unrelated = [proxies / "cancion-mix-x.flac", proxies / "otra-mix-444444444444.flac"]
    for path in (first_proxy, second_proxy, legacy, *unrelated):
        path.write_text("mezcla")
    assert first_proxy != second_proxy
    assert work.mix_proxies(first, "cancion") == [first_proxy]
    assert work.mix_proxies(second, "cancion") == [second_proxy]
    assert work.legacy_mix_proxies("cancion") == [legacy]
    assert work.legacy_mix_proxies("otra") == [proxies / "otra-mix-444444444444.flac"]


def test_render_writes_the_stretched_mix_and_reports_progress(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=3.0)
    output = tmp_path / "proxies" / "obra-mix-x.flac"
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    reporter.start(mix_proxy.RENDER_STEP)
    render_proxy(paths.root, output, 0.8, 0, False, {"vocals": 1.0, "bass": 0.0, "guitar": 0.0}, reporter)
    audio, rate = soundfile.read(str(output), dtype="float32")
    assert rate == RATE and audio.shape[1] == 2
    assert len(audio) / RATE == pytest.approx(3.0 / 0.8, abs=0.1)
    spectrum = np.abs(np.fft.rfft(audio[RATE:2 * RATE, 0] * np.hanning(RATE)))
    assert np.fft.rfftfreq(RATE, 1 / RATE)[np.argmax(spectrum)] == pytest.approx(220, abs=5)
    events = [json.loads(line.removeprefix(PREFIX)) for line in stream.getvalue().splitlines()]
    assert events[-1]["event"] == "progress" and events[-1]["done"] == pytest.approx(3.0, abs=0.05)
    assert not list(output.parent.glob(".*.part"))


def test_arguments_round_trip_through_the_command_line(tmp_path, monkeypatch, capsys):
    paths = make_mix_work(tmp_path / "obra", seconds=1.0)
    output = tmp_path / "proxy.flac"
    arguments = build_arguments(paths.root, output, 1.25, -2, True, {"vocals": 0.3, "bass": 1.0, "guitar": 0.0},
                                {"vocals": -0.5, "bass": 0.0}, {"bass": (EqSettings(high_db=5.0),)})
    assert arguments[0] == mix_proxy.STAGE_ID
    captured = {}
    monkeypatch.setattr(mix_proxy, "render_proxy", lambda *values: captured.setdefault("values", values))
    assert mix_proxy.main(arguments[1:]) == 0
    work_root, target, speed, pitch, is_coupled, gains, _reporter, pans, eqs = captured["values"]
    assert (work_root, target, speed, pitch, is_coupled) == (paths.root, output, 1.25, -2, True)
    assert gains == {"vocals": 0.3, "bass": 1.0, "guitar": 0.0}
    assert pans == {"vocals": -0.5}
    assert eqs == {"bass": (EqSettings(high_db=5.0),)}
    assert '"event": "done"' in capsys.readouterr().out


def test_a_missing_manifest_fails_with_a_coded_error(tmp_path, capsys):
    (tmp_path / "obra" / "Transcripcion").mkdir(parents=True)
    assert mix_proxy.main([str(tmp_path / "obra"), "--output", str(tmp_path / "p.flac")]) == 1
    assert '"event": "fail"' in capsys.readouterr().out


def test_cancelling_removes_the_half_written_file(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=120.0, tones={"vocals": 220.0})
    output = tmp_path / "proxies" / "obra-mix-x.flac"
    environment = {**os.environ, "PYTHONPATH": str(SOURCE_ROOT)}
    process = subprocess.Popen(
        [sys.executable, "-m", "zapada.audio.mix_proxy", str(paths.root), "--output", str(output), "--speed", "0.5"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
    for line in process.stdout:
        if '"event": "progress"' in line:
            break
    process.send_signal(signal.SIGTERM)
    assert process.wait(10) == 1
    process.stdout.close()
    process.stderr.close()
    deadline = time.monotonic() + 2
    while list(output.parent.glob(".*.part")) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not output.exists()
    assert not list(output.parent.glob(".*.part"))


def test_the_key_changes_with_the_pan_but_not_when_everything_is_centered():
    base = proxy_key({"a": 1.0}, 0.8, 0, False, 1)
    assert proxy_key({"a": 1.0}, 0.8, 0, False, 1, {"a": 0.0}) == base
    assert proxy_key({"a": 1.0}, 0.8, 0, False, 1, {"a": 0.3}) != base
    assert proxy_key({"a": 1.0}, 0.8, 0, False, 1, {"a": 0.3}) != proxy_key({"a": 1.0}, 0.8, 0, False, 1, {"a": -0.3})


def test_the_rendered_proxy_honors_the_pan(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=2.0)
    output = tmp_path / "proxies" / "obra-mix-pan.flac"
    reporter = ProgressReporter(io.StringIO())
    reporter.start(mix_proxy.RENDER_STEP)
    render_proxy(paths.root, output, 1.0, 0, False, {"vocals": 1.0, "bass": 0.0, "guitar": 0.0}, reporter,
                 {"vocals": -1.0})
    audio, _rate = soundfile.read(str(output), dtype="float32")
    assert np.max(np.abs(audio[RATE // 2:, 0])) > 0.1
    assert np.max(np.abs(audio[RATE // 2:, 1])) < 1e-3
