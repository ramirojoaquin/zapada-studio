"""La tabla de motores y lo que hacían los run.sh: intérpretes, entornos, validaciones, códigos de salida y señales."""
from __future__ import annotations

import os
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from zapada import engines
from zapada.notes_io import write_notes_file


def test_el_interprete_del_entorno_depende_de_la_plataforma(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert engines.venv_python(Path("motor") / ".venv") == Path("motor") / ".venv" / "Scripts" / "python.exe"
    monkeypatch.setattr(sys, "platform", "linux")
    assert engines.venv_python(Path("motor") / ".venv") == Path("motor") / ".venv" / "bin" / "python"
    monkeypatch.setattr(sys, "platform", "darwin")
    assert engines.venv_python(Path("motor") / ".venv") == Path("motor") / ".venv" / "bin" / "python"


def test_la_tabla_trae_los_siete_motores_con_su_variable():
    assert set(engines.ENGINES) == {"transkun", "yourmt3", "pitch", "omr", "separation", "tagging", "lyrics"}
    assert engines.ENGINES["separation"].interpreter_variable == "ZAPADA_SEPARATION_PYTHON"
    assert engines.ENGINES["tagging"].interpreter_variable == "ZAPADA_TAGGING_PYTHON"
    assert engines.ENGINES["lyrics"].interpreter_variable == "ZAPADA_LYRICS_PYTHON"
    assert engines.ENGINES["transkun"].interpreter_variable is None


def test_la_variable_del_motor_reemplaza_el_interprete_por_omision():
    engine = engines.ENGINES["separation"]
    assert engine.interpreter({}) == engine.default_interpreter
    assert engine.interpreter({"ZAPADA_SEPARATION_PYTHON": "/otro/python"}) == Path("/otro/python")


def test_el_cli_se_lanza_con_el_mismo_python_de_la_app():
    assert engines.cli_command("analyze", "obra") == [sys.executable, "-m", "zapada", "analyze", "obra"]


def test_prepend_path_pone_las_carpetas_primero_y_conserva_lo_que_habia():
    joined = engines.prepend_path(Path("a"), Path("b"), environ={"PYTHONPATH": "c"})
    assert joined.split(os.pathsep) == ["a", "b", "c"]
    assert engines.prepend_path(Path("a"), environ={}) == "a"


def test_el_entorno_de_los_modelos_pone_zapada_en_el_pythonpath_sin_pisar_las_cachas():
    environment = engines.model_environment({"HF_HOME": "/mi/cache"})
    assert environment["PYTHONPATH"].split(os.pathsep)[0] == str(engines.SOURCE_DIR)
    assert environment["PYTHONWARNINGS"] == "ignore"
    assert environment["HF_HOME"] == "/mi/cache"
    assert environment["TORCH_HOME"].endswith("torch")


def test_el_entorno_del_omr_lleva_todo_adentro_del_motor(tmp_path, monkeypatch):
    monkeypatch.setattr(engines, "ENGINES", {**engines.ENGINES, "omr": engines.Engine(tmp_path, tmp_path / "python")})
    environment = engines.omr_environment({})
    state = tmp_path / "state"
    assert environment["XDG_CONFIG_HOME"] == str(state / "config")
    assert environment["XDG_DATA_HOME"] == str(state / "data")
    assert environment["XDG_CACHE_HOME"] == str(state / "cache")
    assert f"-Dorg.bytedeco.javacpp.cachedir={state / 'javacpp'}" in environment["JAVA_TOOL_OPTIONS"]
    assert environment["QT_QPA_PLATFORM"] == "offscreen"
    assert str(state / "documents") in (state / "config" / "user-dirs.dirs").read_text(encoding="utf-8")
    assert environment["PYTHONPATH"].split(os.pathsep)[:2] == [str(tmp_path), str(engines.SOURCE_DIR)]


def test_el_omr_usa_el_tessdata_instalado_y_si_no_el_del_sistema(tmp_path, monkeypatch):
    monkeypatch.setattr(engines, "ENGINES", {**engines.ENGINES, "omr": engines.Engine(tmp_path, tmp_path / "python")})
    monkeypatch.setattr(engines, "SYSTEM_TESSDATA", tmp_path / "sistema")
    assert "TESSDATA_PREFIX" not in engines.omr_environment({})
    (tmp_path / "sistema").mkdir()
    assert engines.omr_environment({})["TESSDATA_PREFIX"] == str(tmp_path / "sistema")
    (tmp_path / "vendor" / "tessdata").mkdir(parents=True)
    (tmp_path / "vendor" / "tessdata" / "eng.traineddata").write_bytes(b"x")
    assert engines.omr_environment({})["TESSDATA_PREFIX"] == str(tmp_path / "vendor" / "tessdata")
    assert engines.omr_environment({"TESSDATA_PREFIX": "/mio"})["TESSDATA_PREFIX"] == "/mio"


def test_una_invocacion_de_motor_usa_su_interprete_su_script_y_sus_argumentos():
    invocation = engines.script_invocation("transkun", "transcribe_audio.py", ["a", "b"])
    assert invocation.command == [str(engines.ENGINES["transkun"].interpreter()),
                                  str(engines.ENGINES["transkun"].directory / "transcribe_audio.py"), "a", "b"]
    assert invocation.environment["PYTHONPATH"].split(os.pathsep)[0] == str(engines.SOURCE_DIR)


def python_invocation(code: str) -> engines.Invocation:
    return engines.Invocation([sys.executable, "-c", code], dict(os.environ))


def test_el_codigo_de_salida_del_motor_se_propaga():
    assert engines.run_invocation(python_invocation("import sys; sys.exit(3)")) == 3
    assert engines.run_invocation(python_invocation("pass")) == 0


def test_un_motor_que_no_existe_sale_con_127(capsys, tmp_path):
    invocation = engines.Invocation([str(tmp_path / "no-existe")], dict(os.environ))
    assert engines.run_invocation(invocation) == engines.EXIT_NOT_FOUND
    assert "No se encontró" in capsys.readouterr().err


def test_un_motor_que_no_se_puede_ejecutar_sale_con_126(capsys, tmp_path):
    archive = tmp_path / "datos"
    archive.write_text("no es un programa", encoding="utf-8")
    assert engines.run_invocation(engines.Invocation([str(archive)], dict(os.environ))) == engines.EXIT_NOT_EXECUTABLE
    assert "No se pudo ejecutar" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform == "win32", reason="las señales entre procesos son de POSIX")
def test_la_cancelacion_se_reenvia_al_motor_y_se_espera_a_que_termine():
    child = ("import signal, sys, time\n"
             "signal.signal(signal.SIGTERM, lambda *_: sys.exit(41))\n"
             "print('listo', flush=True)\ntime.sleep(30)\n")
    threading.Timer(1.0, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
    started = time.monotonic()
    assert engines.run_invocation(python_invocation(child)) == 41
    assert time.monotonic() - started < 20


@pytest.mark.skipif(sys.platform == "win32", reason="las señales entre procesos son de POSIX")
def test_un_motor_muerto_por_una_senal_sale_con_128_mas_la_senal():
    assert engines.run_invocation(python_invocation("import os, signal; os.kill(os.getpid(), signal.SIGKILL)")) == 128 + 9


def test_la_carpeta_de_la_obra_exige_exactamente_un_argumento(capsys, tmp_path):
    assert engines.work_argument([], "uso") is None
    assert engines.work_argument(["a", "b"], "uso") is None
    assert "Uso: uso" in capsys.readouterr().err
    assert engines.work_argument([str(tmp_path)], "uso") == tmp_path.resolve()


def test_transcribe_audio_valida_los_argumentos_y_pide_el_paso_previo(capsys, tmp_path):
    assert engines.run_transkun([]) == engines.EXIT_FAILURE
    assert engines.run_transkun([str(tmp_path), "video"]) == engines.EXIT_FAILURE
    assert "Fuente desconocida: video" in capsys.readouterr().err
    assert engines.run_transkun([str(tmp_path)]) == engines.EXIT_FAILURE
    assert "corré primero zapada-studio fetch" in capsys.readouterr().err
    assert engines.run_transkun([str(tmp_path), "piano-stem"]) == engines.EXIT_FAILURE
    assert "corré primero zapada-studio separate-stems" in capsys.readouterr().err
    assert engines.run_transkun_piano_stem([]) == engines.EXIT_FAILURE


def test_transcribe_audio_deja_las_notas_y_el_midi_o_el_codigo_del_motor(tmp_path, monkeypatch, capsys):
    audio = tmp_path / "Transcripcion" / "audio.wav"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"")
    ran = []

    def fake_engine(invocation):
        ran.append(invocation.command[2:])
        notes_path = Path(invocation.command[3])
        write_notes_file(notes_path, "audio", [{"pitch": 60, "start": 0.0, "end": 0.5, "velocity": 80}], [])
        return 0

    monkeypatch.setattr(engines, "run_invocation", fake_engine)
    assert engines.run_transkun([str(tmp_path)]) == 0
    midi_dir = tmp_path / "Transcripcion" / "midi"
    assert (midi_dir / "audio.mid").is_file() and (midi_dir / "audio.notes.json").is_file()
    assert not (midi_dir / "audio.notes.json.tmp").exists()
    assert ran[0][0] == str(audio) and ran[0][-2:] == ["--source", "audio"]
    monkeypatch.setattr(engines, "run_invocation", lambda invocation: 9)
    assert engines.run_transkun([str(tmp_path)]) == 9
    assert "@@zapada-progress" in capsys.readouterr().out


def test_write_midi_informa_el_fallo_con_su_codigo(tmp_path, capsys):
    assert engines.write_midi(tmp_path / "falta.notes.json", tmp_path / "x.mid") == engines.EXIT_FAILURE
    output = capsys.readouterr()
    assert engines.WRITE_MIDI_FAILED in output.out and "Error" in output.err


def test_la_separacion_pide_los_pasos_previos(capsys, tmp_path):
    assert engines.run_separation("separate-stems", []) == engines.EXIT_FAILURE
    assert engines.run_separation("separate-stems", [str(tmp_path)]) == engines.EXIT_FAILURE
    assert "corré primero zapada-studio fetch" in capsys.readouterr().err
    assert engines.run_separation("separate-drums", [str(tmp_path)]) == engines.EXIT_FAILURE
    assert "corré primero zapada-studio separate-stems" in capsys.readouterr().err


def test_la_separacion_corre_la_etapa_con_el_script_del_motor(tmp_path, monkeypatch):
    stems = tmp_path / "Transcripcion" / "stems"
    stems.mkdir(parents=True)
    (stems / "stems.json").write_text("{}", encoding="utf-8")
    seen = []
    monkeypatch.setattr(engines, "run_invocation", lambda invocation: seen.append(invocation.command[1:]) or 0)
    assert engines.run_separation("separate-vocals", [str(tmp_path)]) == 0
    assert seen == [[str(engines.ENGINES["separation"].directory / "separate.py"), "vocals", str(stems)]]


def test_letra_e_importar_partitura_validan_sus_argumentos(capsys, tmp_path):
    assert engines.run_lyrics([]) == engines.EXIT_FAILURE
    assert engines.run_lyrics([str(tmp_path)]) == engines.EXIT_FAILURE
    assert "corré primero zapada-studio separate-vocals" in capsys.readouterr().err
    assert engines.run_import_score(["solo-uno"]) == engines.EXIT_FAILURE
    assert engines.run_score([]) == engines.EXIT_FAILURE
