"""El punto de entrada único: ayuda, comando desconocido, despacho y códigos de salida."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from zapada import cli
from zapada.runtime import engines

STEP_IDS = (
    "fetch", "app", "analyze", "set-tempo", "score", "import-score", "mix-proxy", "separate-stems", "separate-vocals",
    "separate-drums", "separate-others", "lyrics", "transcribe-audio", "transcribe-piano-stem", "transcribe-track",
    "transcribe-tracks", "export-video", "export-audio", "export-work", "clean-audio", "render-parts", "detect-mode",
    "install-piano-sound", "install-tessdata", "install-desktop", "update-translations", "chords", "structure",
    "install-addon", "install-engines", "check-engines", "self-test",
)


def test_la_tabla_conserva_los_ids_de_paso():
    assert set(STEP_IDS) == set(cli.COMMANDS)


def test_cada_comando_se_escribe_con_su_nombre_primero():
    for name, command in cli.COMMANDS.items():
        assert command.usage.split()[0] == name


def test_sin_argumentos_muestra_la_ayuda_y_sale_con_1(capsys):
    assert cli.main([]) == cli.EXIT_USAGE
    assert "zapada-studio <comando>" in capsys.readouterr().out


@pytest.mark.parametrize("word", cli.HELP_WORDS)
def test_la_ayuda_lista_todos_los_comandos_y_sale_con_0(word, capsys):
    assert cli.main([word]) == 0
    output = capsys.readouterr().out
    assert all(name in output for name in cli.COMMANDS)


def test_un_comando_desconocido_sale_con_1_y_lo_dice_en_stderr(capsys):
    assert cli.main(["no-existe"]) == cli.EXIT_USAGE
    assert "Comando desconocido: no-existe" in capsys.readouterr().err


def test_despacha_el_comando_con_el_resto_de_los_argumentos(monkeypatch):
    received = []

    def run(arguments):
        received.append(list(arguments))
        return 7

    monkeypatch.setitem(cli.COMMANDS, "analyze", cli.Command("analyze", "x", run))
    assert cli.main(["analyze", "obra", "--x"]) == 7
    assert received == [["obra", "--x"]]


def test_fija_el_asignador_de_cuda_sin_pisar_el_del_usuario(monkeypatch):
    monkeypatch.setitem(cli.COMMANDS, "analyze", cli.Command("analyze", "x", lambda arguments: 0))
    monkeypatch.delenv(cli.CUDA_ALLOCATOR_VARIABLE, raising=False)
    cli.main(["analyze"])
    assert os.environ[cli.CUDA_ALLOCATOR_VARIABLE] == cli.CUDA_ALLOCATOR_DEFAULT
    monkeypatch.setenv(cli.CUDA_ALLOCATOR_VARIABLE, "otro")
    cli.main(["analyze"])
    assert os.environ[cli.CUDA_ALLOCATOR_VARIABLE] == "otro"


def test_un_modulo_devuelve_su_codigo_de_salida_y_restaura_argv(tmp_path, monkeypatch):
    (tmp_path / "salida_de_prueba.py").write_text("import sys\nsys.exit(int(sys.argv[1]))\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    before = list(sys.argv)
    assert cli.run_module("salida_de_prueba", ["5"]) == 5
    assert sys.argv == before


def test_un_modulo_que_termina_sin_salir_devuelve_0(tmp_path, monkeypatch):
    (tmp_path / "termina_bien.py").write_text("VALUE = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    assert cli.run_module("termina_bien", []) == 0


def test_una_salida_con_texto_lo_imprime_y_sale_con_1(capsys):
    assert cli.exit_code_of(SystemExit("falló")) == cli.EXIT_USAGE
    assert "falló" in capsys.readouterr().err
    assert cli.exit_code_of(SystemExit(None)) == 0


def test_python_m_zapada_es_el_mismo_punto_de_entrada():
    result = subprocess.run([*engines.CLI_PROGRAM, "--help"], capture_output=True, text=True, check=False,
                            env={**os.environ, "PYTHONPATH": str(engines.SOURCE_DIR)})
    assert result.returncode == 0 and "transcribe-audio" in result.stdout
