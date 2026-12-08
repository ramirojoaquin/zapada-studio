"""Migración de las ubicaciones de versiones anteriores a config.toml. Todo ocurre dentro de un home temporal: las
carpetas viejas se arman con los componentes de legacy_locations y la migración nunca mueve ni borra nada."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from zapada.runtime import legacy_locations, locations


@pytest.fixture
def home(tmp_path) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    return folder


@pytest.fixture
def root(tmp_path) -> Path:
    """La raíz del sistema simulada: los proxies viejos de Linux viven fuera del home y no deben leerse de la máquina."""
    folder = tmp_path / "root"
    folder.mkdir()
    return folder


@pytest.fixture
def environment(tmp_path, home) -> dict[str, str]:
    return {locations.CONFIG_DIR_VARIABLE: str(tmp_path / "config"), "XDG_CACHE_HOME": str(home / "cache-xdg")}


def make_work(folder: Path, name: str = "obra") -> Path:
    work_file = folder.joinpath(name, *legacy_locations.WORK_FILE)
    work_file.parent.mkdir(parents=True)
    work_file.write_text("{}", encoding="utf-8")
    return work_file


def snapshot(folder: Path) -> list[tuple[str, int]]:
    return sorted((str(path.relative_to(folder)), path.stat().st_size) for path in folder.rglob("*"))


def test_sin_carpetas_viejas_no_escribe_nada(home, environment, root):
    assert legacy_locations.migrate_legacy_locations(home, environment, root) is None
    assert not locations.config_file(environment).exists()


def test_apunta_a_las_carpetas_viejas_que_existen(home, environment, root):
    make_work(home.joinpath(*legacy_locations.LEGACY_PROJECTS), "uno")
    make_work(home.joinpath(*legacy_locations.LEGACY_QUICK), "dos")
    sounds = home.joinpath(*legacy_locations.LEGACY_RESOURCES)
    (sounds / "piano").mkdir(parents=True)
    (sounds / legacy_locations.LEGACY_ALIGN).mkdir()
    written = legacy_locations.migrate_legacy_locations(home, environment, root)
    assert written == locations.config_file(environment)
    assert locations.read_configured_paths(environment) == {
        locations.PROJECTS: home.joinpath(*legacy_locations.LEGACY_PROJECTS),
        locations.QUICK: home.joinpath(*legacy_locations.LEGACY_QUICK),
        locations.SOUNDS: sounds,
        locations.ALIGN_MODELS: sounds / legacy_locations.LEGACY_ALIGN,
    }


def test_una_carpeta_vieja_sin_obras_no_se_toma_por_la_biblioteca(home, environment, root):
    (home.joinpath(*legacy_locations.LEGACY_PROJECTS) / "documentos-sueltos").mkdir(parents=True)
    assert legacy_locations.migrate_legacy_locations(home, environment, root) is None


def test_los_modelos_viejos_se_buscan_en_la_cache_xdg(home, environment, root):
    models = Path(environment["XDG_CACHE_HOME"]).joinpath(*legacy_locations.LEGACY_MODELS_CACHE)
    models.mkdir(parents=True)
    legacy_locations.migrate_legacy_locations(home, environment, root)
    assert locations.read_configured_paths(environment) == {locations.MODELS: models}


@pytest.mark.skipif(sys.platform != "linux", reason="los proxies viejos iban a un volumen aparte solo en Linux")
def test_los_proxies_viejos_van_a_la_raiz_en_linux(home, root):
    assert legacy_locations.legacy_proxies_folder(home) == Path(os.sep, *legacy_locations.LEGACY_PROXIES)
    proxies = root.joinpath(*legacy_locations.LEGACY_PROXIES)
    proxies.mkdir(parents=True)
    assert legacy_locations.find_legacy_paths(home, root=root) == {locations.PROXIES: proxies}


def test_no_hace_nada_si_ya_hay_config_toml(home, environment, root, tmp_path):
    make_work(home.joinpath(*legacy_locations.LEGACY_PROJECTS))
    locations.write_configured_paths({locations.LIBRARY: tmp_path / "elegida"}, environment)
    before = locations.config_file(environment).read_text(encoding="utf-8")
    assert legacy_locations.migrate_legacy_locations(home, environment, root) is None
    assert locations.config_file(environment).read_text(encoding="utf-8") == before


def test_es_idempotente_y_no_toca_los_datos(home, environment, root):
    make_work(home.joinpath(*legacy_locations.LEGACY_PROJECTS))
    sounds = home.joinpath(*legacy_locations.LEGACY_RESOURCES, "piano")
    sounds.mkdir(parents=True)
    (sounds / "muestra.sfz").write_bytes(b"x" * 10)
    before = snapshot(home)
    assert legacy_locations.migrate_legacy_locations(home, environment, root) is not None
    assert legacy_locations.migrate_legacy_locations(home, environment, root) is None
    assert snapshot(home) == before


def test_con_la_configuracion_migrada_la_biblioteca_lista_las_mismas_obras(home, environment, root):
    from zapada.works import library

    for name in ("a", "b"):
        make_work(home.joinpath(*legacy_locations.LEGACY_PROJECTS), name)
    make_work(home.joinpath(*legacy_locations.LEGACY_QUICK), "c")
    legacy_locations.migrate_legacy_locations(home, environment, root)
    assert locations.projects_dir(environment) == home.joinpath(*legacy_locations.LEGACY_PROJECTS)
    found = library.find_works(locations.projects_dir(environment)) + library.find_works(locations.quick_dir(environment))
    assert sorted(entry.root.name for entry in found) == ["a", "b", "c"]


def test_las_carpetas_viejas_de_programas_y_bibliotecas_se_apuntan_si_tienen_sfizz(home, environment, root):
    local = home.joinpath(*legacy_locations.LEGACY_LOCAL)
    (local / "bin").mkdir(parents=True)
    (local / "lib").mkdir()
    assert legacy_locations.migrate_legacy_locations(home, environment, root) is None
    (local / "bin" / "sfizz_render").write_bytes(b"")
    (local / "lib" / "libsfizz.so.1").write_bytes(b"")
    legacy_locations.migrate_legacy_locations(home, environment, root)
    assert locations.read_configured_paths(environment) == {locations.BIN: local / "bin", locations.LIB: local / "lib"}


def test_una_configuracion_guardada_con_el_otro_nombre_de_carpeta_se_recupera(home, tmp_path, root, monkeypatch):
    monkeypatch.delenv(locations.CONFIG_DIR_VARIABLE, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("HOME", str(home))
    environment = {"XDG_CACHE_HOME": str(home / "cache-xdg")}
    other = locations.system_config_dir(locations.OTHER_APPLICATION_NAME)
    assert other != locations.system_config_dir()
    other.mkdir(parents=True)
    chosen = tmp_path / "elegida"
    (other / locations.CONFIG_FILE_NAME).write_text(f'[paths]\nlibrary = "{chosen}"\n', encoding="utf-8")
    written = legacy_locations.migrate_legacy_locations(home, environment, root)
    assert written == locations.system_config_dir() / locations.CONFIG_FILE_NAME
    assert locations.read_configured_paths(environment) == {locations.LIBRARY: chosen}
    assert (other / locations.CONFIG_FILE_NAME).exists()


def make_legacy_programs(home: Path) -> tuple[Path, Path]:
    """Las carpetas viejas de programas y bibliotecas, con lo que dejaba la instalación anterior."""
    bin_folder = home.joinpath(*legacy_locations.LEGACY_LOCAL, "bin")
    lib_folder = home.joinpath(*legacy_locations.LEGACY_LOCAL, "lib")
    bin_folder.mkdir(parents=True)
    lib_folder.mkdir(parents=True)
    (bin_folder / "sfizz_render").write_bytes(b"x")
    (lib_folder / "libsfizz.so").write_bytes(b"x")
    return bin_folder, lib_folder


def test_con_config_toml_suma_solo_bin_y_lib_que_faltan(home, environment, root, tmp_path):
    bin_folder, lib_folder = make_legacy_programs(home)
    make_work(home.joinpath(*legacy_locations.LEGACY_PROJECTS))
    chosen = tmp_path / "elegida"
    locations.write_configured_paths({locations.LIBRARY: chosen}, environment)
    assert legacy_locations.migrate_legacy_locations(home, environment, root) == locations.config_file(environment)
    assert locations.read_configured_paths(environment) == {
        locations.LIBRARY: chosen, locations.BIN: bin_folder, locations.LIB: lib_folder}
    assert legacy_locations.migrate_legacy_locations(home, environment, root) is None


def test_con_config_toml_no_pisa_una_clave_ya_escrita(home, environment, root, tmp_path):
    _, lib_folder = make_legacy_programs(home)
    own_bin = tmp_path / "mi-bin"
    locations.write_configured_paths({locations.BIN: own_bin}, environment)
    legacy_locations.migrate_legacy_locations(home, environment, root)
    assert locations.read_configured_paths(environment) == {locations.BIN: own_bin, locations.LIB: lib_folder}
