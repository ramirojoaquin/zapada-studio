"""The engine table and how each engine runs: interpreters, environments, validations, exit codes and signals."""
from __future__ import annotations

import hashlib
import os
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from zapada.runtime import engines
from zapada.transcription.notes_io import write_notes_file
from zapada.works.work import WorkPaths


def test_the_table_has_the_seven_engines_and_all_run_with_the_app_python():
    assert set(engines.ENGINES) == {"transkun", "yourmt3", "pitch", "omr", "separation", "lyrics"}
    for engine in engines.ENGINES.values():
        assert engine.interpreter({}) == Path(sys.executable)
        assert engine.directory.is_dir()
        assert engine.required_modules


def test_an_engine_is_available_if_its_modules_exist_or_the_other_python_exists(tmp_path):
    present = engines.Engine(tmp_path, ("json", "os"))
    missing = engines.Engine(tmp_path, ("json", "modulo_que_no_existe"))
    assert present.is_available({}) and not missing.is_available({})
    other = {engines.ENGINE_INTERPRETER_VARIABLE: str(tmp_path / "python")}
    assert not present.is_available(other)
    (tmp_path / "python").write_text("", encoding="utf-8")
    assert missing.is_available(other)


def test_the_engine_variable_replaces_the_app_python():
    environ = {engines.ENGINE_INTERPRETER_VARIABLE: "/other/python"}
    assert engines.ENGINES["lyrics"].interpreter(environ) == Path("/other/python")


def test_the_cli_is_launched_with_the_same_app_python():
    assert engines.cli_command("analyze", "work") == [sys.executable, "-m", "zapada", "analyze", "work"]


def test_prepend_path_puts_the_folders_first_and_keeps_what_was_there():
    joined = engines.prepend_path(Path("a"), Path("b"), environ={"PYTHONPATH": "c"})
    assert joined.split(os.pathsep) == ["a", "b", "c"]
    assert engines.prepend_path(Path("a"), environ={}) == "a"


def test_the_models_environment_puts_zapada_on_the_pythonpath_without_overriding_the_caches():
    environment = engines.model_environment({"HF_HOME": "/mi/cache"})
    assert environment["PYTHONPATH"].split(os.pathsep)[0] == str(engines.SOURCE_DIR)
    assert environment["PYTHONWARNINGS"] == "ignore"
    assert environment["HF_HOME"] == "/mi/cache"
    assert environment["TORCH_HOME"].endswith("torch")


def test_the_omr_environment_writes_everything_in_the_omr_state_location(tmp_path, monkeypatch):
    monkeypatch.setattr(engines, "ENGINES", {**engines.ENGINES, "omr": engines.Engine(tmp_path, ())})
    state = tmp_path / "omr-state"
    environment = engines.omr_environment({"ZAPADA_OMR_STATE_DIR": str(state)})
    assert environment["XDG_CONFIG_HOME"] == str(state / "config")
    assert environment["XDG_DATA_HOME"] == str(state / "data")
    assert environment["XDG_CACHE_HOME"] == str(state / "cache")
    assert f"-Dorg.bytedeco.javacpp.cachedir={state / 'javacpp'}" in environment["JAVA_TOOL_OPTIONS"]
    assert environment["QT_QPA_PLATFORM"] == "offscreen"
    assert str(state / "documents") in (state / "config" / "user-dirs.dirs").read_text(encoding="utf-8")
    assert environment["PYTHONPATH"].split(os.pathsep)[:2] == [str(tmp_path), str(engines.SOURCE_DIR)]


def test_the_omr_uses_the_installed_tessdata_and_otherwise_the_system_one(tmp_path, monkeypatch):
    monkeypatch.setattr(engines, "ENGINES", {**engines.ENGINES, "omr": engines.Engine(tmp_path, ())})
    monkeypatch.setattr(engines, "SYSTEM_TESSDATA", tmp_path / "system")
    monkeypatch.setattr(engines.addons, "DEVELOPMENT_VENDOR_DIR", tmp_path / "checkout-vendor")
    environ = {"ZAPADA_VENDOR_DIR": str(tmp_path / "vendor")}
    assert "TESSDATA_PREFIX" not in engines.omr_environment(environ)
    (tmp_path / "system").mkdir()
    assert engines.omr_environment(environ)["TESSDATA_PREFIX"] == str(tmp_path / "system")
    (tmp_path / "vendor" / "tessdata").mkdir(parents=True)
    (tmp_path / "vendor" / "tessdata" / "eng.traineddata").write_bytes(b"x")
    assert engines.omr_environment(environ)["TESSDATA_PREFIX"] == str(tmp_path / "vendor" / "tessdata")
    assert engines.omr_environment({**environ, "TESSDATA_PREFIX": "/mine"})["TESSDATA_PREFIX"] == "/mine"


def test_the_score_engine_runs_with_the_code_folder_read_only(tmp_path, monkeypatch):
    """An installed app lives in a read-only folder (a mounted AppImage, a signed .app, Program Files): preparing the
    score engine and installing tessdata write only in the data and cache locations."""
    code = tmp_path / "install" / "engines" / "omr"
    code.mkdir(parents=True)
    monkeypatch.setattr(engines, "ENGINES", {**engines.ENGINES, "omr": engines.Engine(code, ())})
    monkeypatch.setattr(engines.addons, "DEVELOPMENT_VENDOR_DIR", code / "vendor")
    content = b"full model"
    monkeypatch.setattr(engines.addons, "TESSDATA_FILE", engines.addons.ModelFile(
        "eng.traineddata", hashlib.sha256(content).hexdigest(), len(content), ("https://example.invalid/x",)))

    def fake_download(model_file, directory, on_bytes, connections):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / model_file.name).write_bytes(content)
        return directory / model_file.name

    monkeypatch.setattr(engines.addons, "download_model_file", fake_download)
    environ = {"ZAPADA_OMR_STATE_DIR": str(tmp_path / "cache" / "omr-state"),
               "ZAPADA_VENDOR_DIR": str(tmp_path / "data" / "vendor")}
    for key, value in environ.items():
        monkeypatch.setenv(key, value)
    (tmp_path / "install").chmod(0o555)
    code.chmod(0o555)
    try:
        engines.prepare_omr_state()
        tessdata = engines.addons.install_tessdata()
        environment = engines.omr_environment()
    finally:
        code.chmod(0o755)
        (tmp_path / "install").chmod(0o755)
    assert tessdata == tmp_path / "data" / "vendor" / "tessdata" / "eng.traineddata"
    assert environment["TESSDATA_PREFIX"] == str(tessdata.parent)
    assert environment["XDG_CONFIG_HOME"] == str(tmp_path / "cache" / "omr-state" / "config")
    assert not any(code.iterdir())


def test_an_engine_invocation_uses_its_interpreter_its_script_and_its_arguments():
    invocation = engines.script_invocation("transkun", "transcribe_audio.py", ["a", "b"])
    assert invocation.command == [str(engines.ENGINES["transkun"].interpreter()),
                                  str(engines.ENGINES["transkun"].directory / "transcribe_audio.py"), "a", "b"]
    assert invocation.environment["PYTHONPATH"].split(os.pathsep)[0] == str(engines.SOURCE_DIR)


def python_invocation(code: str) -> engines.Invocation:
    return engines.Invocation([sys.executable, "-c", code], dict(os.environ))


def test_the_engine_exit_code_is_propagated():
    assert engines.run_invocation(python_invocation("import sys; sys.exit(3)")) == 3
    assert engines.run_invocation(python_invocation("pass")) == 0


def test_a_missing_engine_exits_with_127(capsys, tmp_path):
    invocation = engines.Invocation([str(tmp_path / "missing")], dict(os.environ))
    assert engines.run_invocation(invocation) == engines.EXIT_NOT_FOUND
    assert "Not found" in capsys.readouterr().err


def test_an_engine_that_cannot_run_exits_with_126(capsys, tmp_path):
    archive = tmp_path / "data"
    archive.write_text("not a program", encoding="utf-8")
    assert engines.run_invocation(engines.Invocation([str(archive)], dict(os.environ))) == engines.EXIT_NOT_EXECUTABLE
    assert "Could not run" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform == "win32", reason="signals between processes are POSIX")
def test_cancellation_is_forwarded_to_the_engine_and_its_end_is_awaited():
    child = ("import signal, sys, time\n"
             "signal.signal(signal.SIGTERM, lambda *_: sys.exit(41))\n"
             "print('ready', flush=True)\ntime.sleep(30)\n")
    threading.Timer(1.0, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
    started = time.monotonic()
    assert engines.run_invocation(python_invocation(child)) == 41
    assert time.monotonic() - started < 20


@pytest.mark.skipif(sys.platform == "win32", reason="signals between processes are POSIX")
def test_an_engine_killed_by_a_signal_exits_with_128_plus_the_signal():
    invocation = python_invocation("import os, signal; os.kill(os.getpid(), signal.SIGKILL)")
    assert engines.run_invocation(invocation) == 128 + 9


def test_the_work_folder_requires_exactly_one_argument(capsys, tmp_path):
    assert engines.work_argument([], "usage") is None
    assert engines.work_argument(["a", "b"], "usage") is None
    assert "Usage: usage" in capsys.readouterr().err
    assert engines.work_argument([str(tmp_path)], "usage") == tmp_path.resolve()


def test_the_piano_transcription_validates_the_arguments_and_requires_the_previous_step(capsys, tmp_path):
    with pytest.raises(SystemExit):
        engines.run_transkun_piano_stem([])
    with pytest.raises(SystemExit):
        engines.run_transkun_piano_stem([str(tmp_path), "--audio", "video"])
    assert engines.run_transkun_piano_stem([str(tmp_path), "--audio", "mix"]) == engines.EXIT_FAILURE
    assert "run zapada-studio fetch first" in capsys.readouterr().err
    assert engines.run_transkun_piano_stem([str(tmp_path)]) == engines.EXIT_FAILURE
    assert "run zapada-studio separate-stems first" in capsys.readouterr().err


def fake_transkun(ran: list):
    def run(invocation):
        ran.append(invocation.command[2:])
        notes_path = Path(invocation.command[3])
        write_notes_file(notes_path, "piano-stem", [{"pitch": 60, "start": 0.0, "end": 0.5, "velocity": 80}], [])
        return 0
    return run


def test_the_piano_transcription_leaves_the_piano_notes_and_the_midi_or_the_engine_code(tmp_path, monkeypatch,
                                                                                        capsys):
    paths = WorkPaths(tmp_path)
    paths.stem_file("piano").parent.mkdir(parents=True)
    paths.stem_file("piano").write_bytes(b"")
    ran = []
    monkeypatch.setattr(engines, "run_invocation", fake_transkun(ran))
    assert engines.run_transkun_piano_stem([str(tmp_path)]) == 0
    midi_dir = tmp_path / "Transcription" / "midi"
    assert (midi_dir / "piano-stem.mid").is_file() and (midi_dir / "piano-stem.notes.json").is_file()
    assert not (midi_dir / "piano-stem.notes.json.tmp").exists()
    assert ran[0][0] == str(paths.stem_file("piano"))
    monkeypatch.setattr(engines, "run_invocation", lambda invocation: 9)
    assert engines.run_transkun_piano_stem([str(tmp_path)]) == 9
    assert "@@zapada-progress" in capsys.readouterr().out


def test_a_solo_piano_is_transcribed_from_the_mix_into_the_piano_notes(tmp_path, monkeypatch):
    paths = WorkPaths(tmp_path)
    paths.audio_file.parent.mkdir(parents=True)
    paths.audio_file.write_bytes(b"")
    monkeypatch.setattr(engines, "default_piano_audio", lambda _paths: engines.PIANO_AUDIO_MIX)
    ran = []
    monkeypatch.setattr(engines, "run_invocation", fake_transkun(ran))
    assert engines.run_transkun_piano_stem([str(tmp_path)]) == 0
    assert ran[0][0] == str(paths.audio_file)
    assert paths.notes_file("piano-stem").is_file() and paths.midi_file("piano-stem").is_file()


def test_write_midi_reports_the_failure_with_its_code(tmp_path, capsys):
    assert engines.write_midi(tmp_path / "missing.notes.json", tmp_path / "x.mid") == engines.EXIT_FAILURE
    output = capsys.readouterr()
    assert engines.WRITE_MIDI_FAILED in output.out and "Error" in output.err


def test_separation_requires_the_previous_steps(capsys, tmp_path):
    assert engines.run_separation("separate-stems", []) == engines.EXIT_FAILURE
    assert engines.run_separation("separate-stems", [str(tmp_path)]) == engines.EXIT_FAILURE
    assert "run zapada-studio fetch first" in capsys.readouterr().err
    assert engines.run_separation("separate-drums", [str(tmp_path)]) == engines.EXIT_FAILURE
    assert "run zapada-studio separate-stems first" in capsys.readouterr().err


def test_separation_runs_the_stage_with_the_engine_script(tmp_path, monkeypatch):
    stems = tmp_path / "Transcription" / "stems"
    stems.mkdir(parents=True)
    (stems / "stems.json").write_text("{}", encoding="utf-8")
    seen = []
    monkeypatch.setattr(engines, "run_invocation", lambda invocation: seen.append(invocation.command[1:]) or 0)
    assert engines.run_separation("separate-vocals", [str(tmp_path)]) == 0
    assert seen == [[str(engines.ENGINES["separation"].directory / "separate.py"), "vocals", str(stems)]]


def test_lyrics_and_import_score_validate_their_arguments(capsys, tmp_path):
    assert engines.run_lyrics([]) == engines.EXIT_FAILURE
    assert engines.run_lyrics([str(tmp_path)]) == engines.EXIT_FAILURE
    assert "run zapada-studio separate-stems first" in capsys.readouterr().err
    assert engines.run_import_score(["solo-one"]) == engines.EXIT_FAILURE
    assert engines.run_score([]) == engines.EXIT_FAILURE


def test_lyrics_accept_the_flag_to_override_the_corrected_text_and_pass_it_to_the_engine(monkeypatch, tmp_path):
    manifest = tmp_path / "Transcription" / "stems" / "stems.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}", encoding="utf-8")
    seen = []
    monkeypatch.setattr(engines, "run_invocation", lambda invocation: seen.append(invocation.command[2:]) or 0)
    assert engines.run_lyrics([str(tmp_path), "--provided", "--replace-edited"]) == 0
    assert engines.run_lyrics([str(tmp_path), "--replace-edited"]) == 0
    assert seen == [[str(tmp_path.resolve()), "--provided", "--replace-edited"],
                    [str(tmp_path.resolve()), "--replace-edited"]]
    assert engines.run_lyrics([str(tmp_path), "--replace-edited", "--replace-edited", "--provided",
                               "x"]) == engines.EXIT_FAILURE


GRANDCHILD_ENGINE = (
    "import pathlib, subprocess, sys, tempfile, time\n"
    "from zapada.errors import run_cli\n"
    "def main():\n"
    "    marker = pathlib.Path(sys.argv[1])\n"
    "    with tempfile.TemporaryDirectory(dir=marker.parent) as scratch:\n"
    "        helper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    "        marker.write_text(f'{helper.pid} {scratch}')\n"
    "        helper.wait()\n"
    "    return 0\n"
    "raise SystemExit(run_cli(main))\n")


def is_process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.skipif(sys.platform == "win32", reason="process groups and signals are POSIX")
def test_cancelling_an_engine_ends_its_children_and_runs_its_cleanup(tmp_path):
    marker = tmp_path / "marker.txt"
    environment = dict(os.environ, PYTHONPATH=str(engines.SOURCE_DIR))
    invocation = engines.Invocation([sys.executable, "-c", GRANDCHILD_ENGINE, str(marker)], environment)

    def cancel_when_running() -> None:
        deadline = time.monotonic() + 20
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=cancel_when_running, daemon=True).start()
    assert engines.run_invocation(invocation) == engines.SIGNAL_EXIT_OFFSET + signal.SIGTERM
    helper_pid, scratch = marker.read_text(encoding="utf-8").split(maxsplit=1)
    deadline = time.monotonic() + 10
    while is_process_alive(int(helper_pid)) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not is_process_alive(int(helper_pid))
    assert not Path(scratch).exists()


def test_on_windows_cancelling_walks_the_process_tree_with_taskkill(monkeypatch):
    calls: list[list[str]] = []
    process = type("Process", (), {"pid": 4242, "poll": lambda self: None})()
    monkeypatch.setattr(engines.sys, "platform", "win32")
    monkeypatch.setattr(engines, "hidden_window_options", dict)
    monkeypatch.setattr(engines.subprocess, "run", lambda command, **_options: calls.append(command))
    engines.terminate_process_tree(process)
    engines.terminate_process_tree(process, force=True)
    assert calls == [["taskkill", "/PID", "4242", "/T"], ["taskkill", "/PID", "4242", "/T", "/F"]]


def test_lyrics_arguments_accept_the_valid_forms_and_reject_the_rest(capsys):
    parse = engines.parse_lyrics_arguments
    assert parse(["work"]).work_folder == "work"
    assert parse(["work", "--provided", "--replace-edited"]).provided is True
    assert parse(["work", "--realign-verse", "3"]).realign_verse == [3]
    assert parse(["work", "--realign-verse", "3", "--realign-verse", "5"]).realign_verse == [3, 5]
    for invalid in ([], ["work", "--realign-verse"], ["work", "--realign-verse", "x"],
                    ["work", "--provided", "--realign-verse", "2"], ["work", "--unknown"]):
        assert parse(invalid) is None
    assert "Usage: lyrics" in capsys.readouterr().err
