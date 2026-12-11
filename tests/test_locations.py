"""The app's locations (zapada.runtime.locations): variable, file and default priority; derived keys; atomic writing
and the engines' environment. Contract in docs/formats.md, "Locations and configuration". All in temporary folders."""
from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

import pytest

from zapada.runtime import locations


@pytest.fixture
def environment(tmp_path) -> dict[str, str]:
    """An environment empty except for the settings folder: no variables and no config.toml of the machine."""
    return {locations.CONFIG_DIR_VARIABLE: str(tmp_path / "config")}


def write_config(environment: dict[str, str], text: str) -> None:
    folder = Path(environment[locations.CONFIG_DIR_VARIABLE])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / locations.CONFIG_FILE_NAME).write_text(text, encoding="utf-8")


def test_the_variable_wins_over_the_file_and_the_file_over_the_default(environment, tmp_path):
    default = locations.resolve(locations.PROXIES, environment)
    write_config(environment, f"[paths]\nproxies = {json.dumps(str(tmp_path / 'archivo'))}\n")
    assert locations.resolve(locations.PROXIES, environment) == tmp_path / "archivo" != default
    environment["ZAPADA_PROXY_ROOT"] = str(tmp_path / "variable")
    assert locations.resolve(locations.PROXIES, environment) == tmp_path / "variable"


def test_derived_folders_follow_the_folder_they_come_from(environment, tmp_path):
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


def test_the_sounds_folder_changes_alone_without_moving_the_data_folder(environment, tmp_path):
    environment["ZAPADA_SOUNDS_DIR"] = str(tmp_path / "sonidos")
    assert locations.piano_dir(environment) == tmp_path / "sonidos" / "piano"
    assert locations.models_dir(environment).is_relative_to(locations.resolve(locations.DATA, environment))


def test_an_invalid_entry_of_the_file_is_ignored_with_a_warning(environment, tmp_path, caplog):
    write_config(environment, f'[paths]\nproxies = "relativa/carpeta"\n'
                              f'clave_que_no_existe = {json.dumps(str(tmp_path))}\n'
                              f'quick = 3\ncache = {json.dumps(str(tmp_path / "cache"))}\n')
    with caplog.at_level("WARNING"):
        configured = locations.read_configured_paths(environment)
    assert configured == {locations.CACHE: tmp_path / "cache"}
    assert len(caplog.records) == 3


def test_an_unreadable_file_is_ignored_whole_with_a_warning(environment, caplog):
    write_config(environment, "this is not [toml")
    with caplog.at_level("WARNING"):
        assert locations.read_configured_paths(environment) == {}
    assert "Unreadable configuration" in caplog.text


def test_without_a_file_the_settings_are_empty(environment):
    assert locations.read_configured_paths(environment) == {}


def test_a_valid_toml_is_written_with_quotes_and_accents_in_paths(environment, tmp_path):
    awkward = tmp_path / 'Música "en vivo" \\ 1'
    target = locations.write_configured_paths({locations.LIBRARY: awkward}, environment)
    assert tomllib.loads(target.read_text(encoding="utf-8")) == {"paths": {"library": str(awkward)}}
    assert locations.read_configured_paths(environment) == {locations.LIBRARY: awkward}
    assert [path.name for path in target.parent.iterdir()] == [locations.CONFIG_FILE_NAME]


def test_unknown_keys_and_relative_paths_are_not_written(environment, tmp_path):
    with pytest.raises(KeyError):
        locations.write_configured_paths({"nada": tmp_path}, environment)
    with pytest.raises(ValueError):
        locations.write_configured_paths({locations.LIBRARY: Path("relativa")}, environment)
    assert not locations.config_file(environment).exists()


def test_updating_changes_some_keys_and_none_returns_to_the_default(environment, tmp_path):
    locations.update_configured_paths({locations.LIBRARY: tmp_path / "a", locations.CACHE: tmp_path / "c"}, environment)
    locations.update_configured_paths({locations.LIBRARY: tmp_path / "b", locations.CACHE: None}, environment)
    assert locations.read_configured_paths(environment) == {locations.LIBRARY: tmp_path / "b"}
    locations.update_configured_paths({locations.LIBRARY: None}, environment)
    assert locations.read_configured_paths(environment) == {}


def test_the_tilde_is_expanded_in_variables_and_file(environment):
    environment["ZAPADA_CACHE_DIR"] = "~/cache-de-prueba"
    assert locations.resolve(locations.CACHE, environment) == Path("~/cache-de-prueba").expanduser()
    write_config(environment, '[paths]\nquick = "~/rapidas"\n')
    assert locations.quick_dir(environment) == Path("~/rapidas").expanduser()


def test_engines_receive_every_resolved_location_and_the_torch_and_hugging_face_homes(environment, tmp_path):
    environment["ZAPADA_DATA_DIR"] = str(tmp_path / "datos")
    exported = locations.environment_for_engines(environment)
    assert {location.variable for location in locations.LOCATIONS} <= set(exported)
    assert exported["TORCH_HOME"] == exported["ZAPADA_TORCH_HOME"] == str(tmp_path / "datos" / "models" / "torch")
    assert exported["HF_HOME"] == exported["ZAPADA_HF_HOME"]
    assert exported["ZAPADA_ALIGN_MODELS"] == str(tmp_path / "datos" / "models" / "align")


def test_an_engine_with_that_environment_resolves_the_same_without_config_toml(environment, tmp_path):
    write_config(environment, f'[paths]\nlibrary = {json.dumps(str(tmp_path / "biblioteca"))}\n')
    exported = locations.environment_for_engines(environment)
    exported[locations.CONFIG_DIR_VARIABLE] = str(tmp_path / "otra-carpeta-vacia")
    for location in locations.LOCATIONS:
        assert locations.resolve(location.key, exported) == locations.resolve(location.key, environment)


def test_programs_and_libraries_live_under_the_data_folder(environment, tmp_path):
    environment[locations.LOCATIONS_BY_KEY[locations.DATA].variable] = str(tmp_path / "datos")
    assert locations.bin_dir(environment) == tmp_path / "datos" / "bin"
    assert locations.lib_dir(environment) == tmp_path / "datos" / "lib"


def test_the_folder_name_follows_the_system_convention():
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
