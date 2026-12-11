"""Reading the official separation model YAMLs: `!!python/tuple` is accepted and no other Python tag is."""
import pytest
import yaml
from test_engine_devices import load_engine_module

from zapada.runtime.model_downloads import load_models, models_directory


@pytest.fixture
def mega_model(monkeypatch):
    return load_engine_module(monkeypatch, "separation/mega_model.py", "mega_model_config_under_test")


def test_a_python_tuple_in_the_config_is_read_as_a_tuple(mega_model, tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text("model:\n  freqs_per_bands: !!python/tuple\n  - 2\n  - 4\n"
                           "training:\n  instruments: [vocals, other]\n", encoding="utf-8")
    config = mega_model.read_config(config_path)
    assert config["model"]["freqs_per_bands"] == (2, 4)
    assert mega_model.read_head_names(config_path) == ["vocals", "other"]


def test_other_python_tags_are_still_refused(mega_model, tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text("model: !!python/object/apply:os.getcwd []\n", encoding="utf-8")
    with pytest.raises(yaml.constructor.ConstructorError):
        mega_model.read_config(config_path)


def test_the_tuple_constructor_does_not_leak_into_the_plain_safe_loader():
    with pytest.raises(yaml.constructor.ConstructorError):
        yaml.safe_load("value: !!python/tuple [1, 2]")


@pytest.mark.needs_media
def test_every_installed_model_config_is_readable(mega_model):
    config_paths = [models_directory() / model_file.name for model in load_models().values()
                    for model_file in model.files if model_file.name.endswith((".yaml", ".yml"))]
    installed = [path for path in config_paths if path.is_file()]
    if not installed:
        pytest.skip("no model config is installed")
    for config_path in installed:
        assert isinstance(mega_model.read_config(config_path), dict), config_path
