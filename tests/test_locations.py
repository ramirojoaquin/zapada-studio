"""Ubicaciones de la app (zapada.runtime.locations): prioridad variable, archivo y defecto; claves derivadas; escritura
atómica y entorno de los motores. Contrato en docs/formats.md, "Ubicaciones y configuración". Todo en carpetas
temporales."""
from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

import pytest

from zapada.runtime import locations


@pytest.fixture
def environment(tmp_path) -> dict[str, str]:
    """Un entorno vacío salvo la carpeta de configuración: ni variables ni config.toml de la máquina."""
    return {locations.CONFIG_DIR_VARIABLE: str(tmp_path / "config")}


def write_config(environment: dict[str, str], text: str) -> None:
    folder = Path(environment[locations.CONFIG_DIR_VARIABLE])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / locations.CONFIG_FILE_NAME).write_text(text, encoding="utf-8")


def test_la_variable_gana_al_archivo_y_el_archivo_al_defecto(environment, tmp_path):
    default = locations.resolve(locations.PROXIES, environment)
    write_config(environment, f"[paths]\nproxies = {json.dumps(str(tmp_path / 'archivo'))}\n")
    assert locations.resolve(locations.PROXIES, environment) == tmp_path / "archivo" != default
    environment["ZAPADA_PROXY_ROOT"] = str(tmp_path / "variable")
    assert locations.resolve(locations.PROXIES, environment) == tmp_path / "variable"


def test_las_carpetas_derivadas_siguen_a_la_carpeta_de_la_que_salen(environment, tmp_path):
    environment["ZAPADA_LIBRARY_DIR"] = str(tmp_path / "biblioteca")
    assert locations.projects_dir(environment) == tmp_path / "biblioteca" / locations.PROJECTS_FOLDER_NAME
    assert locations.quick_dir(environment) == tmp_path / "biblioteca" / locations.QUICK_FOLDER_NAME
    environment["ZAPADA_DATA_DIR"] = str(tmp_path / "datos")
    assert locations.sounds_dir(environment) == tmp_path / "datos" / "sounds"
    assert locations.models_dir(environment) == tmp_path / "datos" / "models" / "separation"
    assert locations.resolve(locations.HF_HOME, environment) == tmp_path / "datos" / "models" / "huggingface"
    environment["ZAPADA_CACHE_DIR"] = str(tmp_path / "cache")
    assert locations.proxies_dir(environment) == tmp_path / "cache" / "proxies"
    assert locations.observed_costs_file(environment) == tmp_path / "cache" / "observed-costs.json"


def test_la_carpeta_de_sonidos_se_cambia_sola_sin_mover_la_de_datos(environment, tmp_path):
    environment["ZAPADA_SOUNDS_DIR"] = str(tmp_path / "sonidos")
    assert locations.piano_dir(environment) == tmp_path / "sonidos" / "piano"
    assert locations.models_dir(environment).is_relative_to(locations.resolve(locations.DATA, environment))


def test_una_entrada_invalida_del_archivo_se_ignora_y_se_avisa(environment, tmp_path, caplog):
    write_config(environment, f'[paths]\nproxies = "relativa/carpeta"\nclave_que_no_existe = "{tmp_path}"\n'
                              f'quick = 3\ncache = "{tmp_path / "cache"}"\n')
    with caplog.at_level("WARNING"):
        configured = locations.read_configured_paths(environment)
    assert configured == {locations.CACHE: tmp_path / "cache"}
    assert len(caplog.records) == 3


def test_un_archivo_ilegible_se_ignora_entero_y_se_avisa(environment, caplog):
    write_config(environment, "esto no es [toml")
    with caplog.at_level("WARNING"):
        assert locations.read_configured_paths(environment) == {}
    assert "ilegible" in caplog.text


def test_sin_archivo_la_configuracion_esta_vacia(environment):
    assert locations.read_configured_paths(environment) == {}


def test_se_escribe_un_toml_valido_con_rutas_con_comillas_y_acentos(environment, tmp_path):
    awkward = tmp_path / 'Música "en vivo" \\ 1'
    target = locations.write_configured_paths({locations.LIBRARY: awkward}, environment)
    assert tomllib.loads(target.read_text(encoding="utf-8")) == {"paths": {"library": str(awkward)}}
    assert locations.read_configured_paths(environment) == {locations.LIBRARY: awkward}
    assert [path.name for path in target.parent.iterdir()] == [locations.CONFIG_FILE_NAME]


def test_no_se_escriben_claves_desconocidas_ni_rutas_relativas(environment, tmp_path):
    with pytest.raises(KeyError):
        locations.write_configured_paths({"nada": tmp_path}, environment)
    with pytest.raises(ValueError):
        locations.write_configured_paths({locations.LIBRARY: Path("relativa")}, environment)
    assert not locations.config_file(environment).exists()


def test_actualizar_cambia_unas_claves_y_none_vuelve_al_defecto(environment, tmp_path):
    locations.update_configured_paths({locations.LIBRARY: tmp_path / "a", locations.CACHE: tmp_path / "c"}, environment)
    locations.update_configured_paths({locations.LIBRARY: tmp_path / "b", locations.CACHE: None}, environment)
    assert locations.read_configured_paths(environment) == {locations.LIBRARY: tmp_path / "b"}
    locations.update_configured_paths({locations.LIBRARY: None}, environment)
    assert locations.read_configured_paths(environment) == {}


def test_la_tilde_se_expande_en_variables_y_archivo(environment):
    environment["ZAPADA_CACHE_DIR"] = "~/cache-de-prueba"
    assert locations.resolve(locations.CACHE, environment) == Path("~/cache-de-prueba").expanduser()
    write_config(environment, '[paths]\nquick = "~/rapidas"\n')
    assert locations.quick_dir(environment) == Path("~/rapidas").expanduser()


def test_los_motores_reciben_cada_ubicacion_resuelta_y_los_hogares_de_torch_y_huggingface(environment, tmp_path):
    environment["ZAPADA_DATA_DIR"] = str(tmp_path / "datos")
    exported = locations.environment_for_engines(environment)
    assert {location.variable for location in locations.LOCATIONS} <= set(exported)
    assert exported["TORCH_HOME"] == exported["ZAPADA_TORCH_HOME"] == str(tmp_path / "datos" / "models" / "torch")
    assert exported["HF_HOME"] == exported["ZAPADA_HF_HOME"]
    assert exported["ZAPADA_ALIGN_MODELS"] == str(tmp_path / "datos" / "models" / "align")


def test_un_motor_con_ese_entorno_resuelve_lo_mismo_sin_config_toml(environment, tmp_path):
    write_config(environment, f'[paths]\nlibrary = {json.dumps(str(tmp_path / "biblioteca"))}\n')
    exported = locations.environment_for_engines(environment)
    exported[locations.CONFIG_DIR_VARIABLE] = str(tmp_path / "otra-carpeta-vacia")
    for location in locations.LOCATIONS:
        assert locations.resolve(location.key, exported) == locations.resolve(location.key, environment)


def test_programas_y_bibliotecas_viven_bajo_la_carpeta_de_datos(environment, tmp_path):
    environment[locations.LOCATIONS_BY_KEY[locations.DATA].variable] = str(tmp_path / "datos")
    assert locations.bin_dir(environment) == tmp_path / "datos" / "bin"
    assert locations.lib_dir(environment) == tmp_path / "datos" / "lib"


def test_el_nombre_de_la_carpeta_sigue_la_costumbre_del_sistema():
    expected = "zapada-studio" if sys.platform.startswith("linux") else "Zapada Studio"
    assert expected == locations.APPLICATION_NAME
    assert expected != locations.OTHER_APPLICATION_NAME


def test_environment_for_engines_reads_config_toml_once(tmp_path, monkeypatch):
    config_reads = []
    original = locations.read_configured_paths
    monkeypatch.setattr(locations, "read_configured_paths",
                        lambda environ=None: config_reads.append(1) or original(environ))
    locations.environment_for_engines({"ZAPADA_CONFIG_DIR": str(tmp_path), "HOME": str(tmp_path)})
    assert len(config_reads) == 1
