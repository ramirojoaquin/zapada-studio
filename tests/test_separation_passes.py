"""Explicit passes of the karaoke model: the separator receives overlap 4 and the other models their
default."""
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from zapada.runtime import engine_options

SEPARATE_PATH = Path(__file__).resolve().parent.parent / "engines" / "separation" / "separate.py"


@pytest.fixture
def separate_module(monkeypatch):
    spec = importlib.util.spec_from_file_location("separate_under_test", SEPARATE_PATH)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    created = []

    class FakeSeparator:
        torch_device = None

        def __init__(self, **kwargs):
            created.append(kwargs)

    audio_separator = types.ModuleType("audio_separator")
    separator_package = types.ModuleType("audio_separator.separator")
    separator_package.Separator = FakeSeparator
    monkeypatch.setitem(sys.modules, "audio_separator", audio_separator)
    monkeypatch.setitem(sys.modules, "audio_separator.separator", separator_package)
    module.created_separators = created
    return module


def test_karaoke_model_runs_with_four_explicit_passes(separate_module):
    passes = separate_module.pass_count(separate_module.VOCALS_MODEL)
    separate_module.build_separator(Path("unused-output"), passes)
    mdxc = separate_module.created_separators[-1]["mdxc_params"]
    assert passes == 4
    assert mdxc["overlap"] == 4


def test_other_models_keep_the_model_default_overlap(separate_module):
    assert separate_module.pass_count(separate_module.DRUMS_MODEL) is None
    assert separate_module.pass_count(separate_module.MIX_MODEL) is None
    separate_module.build_separator(Path("unused-output"), None)
    assert separate_module.created_separators[-1]["mdxc_params"]["overlap"] is None


def test_the_karaoke_and_the_other_models_follow_the_quality(separate_module, monkeypatch):
    karaoke, drums = separate_module.VOCALS_MODEL, separate_module.DRUMS_MODEL
    assert (separate_module.pass_count(karaoke), separate_module.pass_count(drums)) == (4, None)
    monkeypatch.setenv(engine_options.QUALITY_ENV, "balanced")
    assert (separate_module.pass_count(karaoke), separate_module.pass_count(drums)) == (2, 2)
    monkeypatch.setenv(engine_options.QUALITY_ENV, "fast")
    separate_module.build_separator(separate_module.Path("unused-output"), separate_module.pass_count(drums))
    assert separate_module.created_separators[-1]["mdxc_params"]["overlap"] == 1
