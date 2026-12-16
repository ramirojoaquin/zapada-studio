"""What the first start downloads besides the wheels: the plan of pending items (registry models, Whisper, alignment
models of the interface languages, add-ons), skipping what is there, the one total, the severity of each failure and
the top-up of an installed engine. Nothing reaches the network: the downloads are fakes."""
from __future__ import annotations

import json

import pytest

from zapada.errors import CodedError
from zapada.lyrics import align_models
from zapada.progress import PREFIX, ProgressReporter
from zapada.runtime import addons, engine_setup, first_start_downloads, model_downloads, sound_downloads, whisper_model
from zapada.runtime.first_start_downloads import ADDON, ALIGN, MODEL, SOUND, WHISPER, PendingDownload


@pytest.fixture
def environ(tmp_path, monkeypatch):
    """A machine with an empty data folder; the add-ons are not installed and have a fixed size."""
    monkeypatch.setattr(addons, "pending_bytes", lambda addon, platform=None, environ=None: 1000)
    data = tmp_path / "data"
    return {"ZAPADA_CONFIG_DIR": str(tmp_path / "config"), "ZAPADA_DATA_DIR": str(data),
            "ZAPADA_SEPARATOR_MODELS": str(data / "separation"), "ZAPADA_ALIGN_MODELS": str(data / "align"),
            "ZAPADA_TORCH_HOME": str(data / "torch"), "ZAPADA_HF_HOME": str(data / "huggingface"),
            "ZAPADA_ENGINES_DIR": str(data / "engines"), "ZAPADA_VENDOR_DIR": str(data / "vendor")}


def names(items, kind):
    return [item.name for item in items if item.kind == kind]


def test_every_registry_model_is_pending_once_and_beats_go_to_the_torch_folder(environ):
    items = first_start_downloads.model_downloads_pending(environ)
    registry = {model_id: model for model_id, model in model_downloads.load_models().items()
                if not model.is_on_demand}
    assert names(items, MODEL) == list(registry)
    assert {"bs-roformer-sw", "mdx23c-drumsep", "yourmt3-moe-multi", "beat-this-final0"} <= set(registry)
    beat_folder = model_downloads.model_directory("beat-this-final0", environ)
    assert beat_folder.parts[-2:] == ("torch", "beat_this") and beat_folder != model_downloads.model_directory(
        "bs-roformer-sw", environ)
    assert sum(item.size for item in items) == sum(file.size for model in registry.values() for file in model.files)


def test_our_classifiers_wait_for_their_first_use(environ):
    """The percussion classifier for the first percussion transcription, the track classifier for the first
    separation of the other instruments: never the first start."""
    items = first_start_downloads.model_downloads_pending(environ)
    for model_id in ("zapada-percussion-classifier", "zapada-track-classifier"):
        assert model_downloads.load_models()[model_id].is_on_demand
        assert model_id not in names(items, MODEL)


def test_what_is_already_downloaded_is_skipped(environ):
    registry = {model_id: model for model_id, model in model_downloads.load_models().items()
                if not model.is_on_demand}
    for file in registry["mdx23c-drumsep"].files:
        target = model_downloads.model_directory("mdx23c-drumsep", environ) / file.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
    items = first_start_downloads.model_downloads_pending(environ)
    assert "mdx23c-drumsep" not in names(items, MODEL) and len(items) == len(registry) - 1


def test_whisper_is_one_item_with_its_files_and_is_skipped_when_complete(environ):
    (item,) = first_start_downloads.whisper_pending(environ)
    assert item.kind == WHISPER and item.size == sum(file.size for file in whisper_model.FILES)
    folder = whisper_model.whisper_directory(environ)
    folder.mkdir(parents=True)
    for file in whisper_model.FILES:
        (folder / file.name).write_bytes(b"x")
    assert first_start_downloads.whisper_pending(environ) == []
    assert folder.parent.name == "huggingface"


def test_only_the_interface_language_and_english_have_their_alignment_model_downloaded(environ):
    items = first_start_downloads.align_pending(["es_AR", "en"], environ)
    assert names(items, ALIGN) == ["es", "en"]
    assert [item.size for item in items] == [align_models.align_model_for(code).weights_bytes for code in ("es", "en")]
    assert names(first_start_downloads.align_pending(["nb"], environ), ALIGN) == ["no", "en"]
    assert names(first_start_downloads.align_pending([], environ), ALIGN) == ["en"]


def test_an_alignment_model_that_is_there_is_not_pending(environ, monkeypatch):
    monkeypatch.setattr(align_models, "is_downloaded", lambda model, directory: model.language == "en")
    assert names(first_start_downloads.align_pending(["es"], environ), ALIGN) == ["es"]


def test_an_add_on_without_a_package_for_this_system_is_left_out(environ, monkeypatch):
    def pending_bytes(addon, platform=None, environ=None):
        if addon == addons.MUSESCORE:
            raise CodedError("addon-unsupported", addon=addon, platform="plan9")
        return 500

    monkeypatch.setattr(addons, "pending_bytes", pending_bytes)
    assert names(first_start_downloads.addons_pending("plan9", environ), ADDON) == [addons.AUDIVERIS]


def test_the_pending_set_lists_the_required_items_before_the_optional_ones(environ):
    kinds = [item.kind for item in first_start_downloads.pending_downloads(["es"], environ, sounds=["woodwinds"])]
    assert kinds == sorted(kinds, key=[MODEL, WHISPER, ALIGN, ADDON, SOUND].index)
    assert {MODEL, WHISPER, ALIGN, ADDON, SOUND} == set(kinds)


def fake(kind, name, size, error=None, log=None):
    def download(on_bytes):
        on_bytes(size // 2, size)
        if error:
            raise error
        on_bytes(size, size)
        if log is not None:
            log.append(name)

    return PendingDownload(kind, name, size, download)


def test_one_total_adds_up_every_item_and_ends_complete():
    reports, log = [], []
    items = [fake(MODEL, "a", 100, log=log), fake(WHISPER, "b", 300, log=log), fake(ADDON, "c", 600, log=log)]
    failed = first_start_downloads.download_all(items, lambda done, total: reports.append((done, total)))
    assert failed == [] and sorted(log) == ["a", "b", "c"]
    assert {total for _done, total in reports} == {1000} and reports[-1] == (1000, 1000)


def test_an_optional_item_that_fails_is_reported_and_the_rest_goes_on():
    log = []
    broken = CodedError("model-download", name="x", url="http://127.0.0.1/x", detail="timeout")
    items = [fake(ALIGN, "es", 100, error=broken), fake(MODEL, "a", 100, log=log),
             fake(ADDON, "musescore", 100, log=log)]
    failed = first_start_downloads.download_all(items, lambda done, total: None)
    assert [(item.kind, item.name, item.code) for item in failed] == [(ALIGN, "es", "model-download")]
    assert sorted(log) == ["a", "musescore"]


def test_a_required_item_that_fails_fails_the_run():
    broken = CodedError("model-download", name="x", url="http://127.0.0.1/x", detail="timeout")
    with pytest.raises(CodedError):
        first_start_downloads.download_all([fake(MODEL, "a", 100, error=broken)], lambda done, total: None)


def installed_state(environ, **extra):
    engine_setup.write_state({"status": "installed", "variant": "cpu", "backend": "cpu", **extra}, environ)


def test_the_top_up_plan_counts_everything_pending_and_the_space(environ, monkeypatch):
    monkeypatch.setattr(engine_setup, "free_space", lambda environ=None: 10**12)
    plan = engine_setup.make_top_up_plan(["es"], environ)
    expected = sum(item.size for item in first_start_downloads.pending_downloads(["es"], environ))
    assert plan.download_bytes == expected and plan.installed_bytes == 2000 and plan.has_space
    assert plan.to_payload()["mode"] == "top-up"
    # What stays on disk is the installed engine plus everything downloaded (not only the engine).
    assert plan.to_payload()["disk_bytes"] == 2000 + expected
    monkeypatch.setattr(engine_setup, "free_space", lambda environ=None: expected)
    assert not engine_setup.make_top_up_plan(["es"], environ).has_space


def test_the_chosen_sound_packs_enter_the_plan_and_the_install_refuses_an_unknown_one(environ, monkeypatch, capsys):
    monkeypatch.setattr(engine_setup, "free_space", lambda environ=None: 10**12)
    packs = sound_downloads.load_packs()
    without = engine_setup.make_top_up_plan(["es"], environ)
    chosen = engine_setup.make_top_up_plan(["es"], environ, sounds=["drums", "synth"])
    assert chosen.download_bytes - without.download_bytes == packs["drums"].size + packs["synth"].size
    assert [item.name for item in chosen.downloads if item.kind == SOUND] == ["drums", "synth"]
    monkeypatch.setattr(engine_setup, "free_space", lambda environ=None: without.needed_bytes + packs["drums"].size)
    assert engine_setup.make_top_up_plan(["es"], environ, sounds=["drums"]).has_space
    assert not engine_setup.make_top_up_plan(["es"], environ, sounds=["drums", "synth"]).has_space
    assert not [item for item in without.downloads if item.kind == SOUND]
    with pytest.raises(SystemExit):
        engine_setup.run_install_engines(["--plan", "--top-up", "--sounds", "drums,nothing"])
    assert "unknown sound pack 'nothing'" in capsys.readouterr().err


def test_the_top_up_downloads_only_the_set_and_records_what_failed(environ, monkeypatch, capsys):
    installed_state(environ, device="cpu")
    log = []
    broken = CodedError("model-download", name="x", url="http://127.0.0.1/x", detail="timeout")
    items = [fake(MODEL, "a", 100, log=log), fake(ALIGN, "es", 50, error=broken)]
    plan = engine_setup.TopUpPlan(items, 150, 0, 10**12)
    state = engine_setup.top_up(plan, ProgressReporter(), environ)
    assert log == ["a"] and state["status"] == "installed" and state["variant"] == "cpu"
    assert state["failed_downloads"] == [{"kind": "align", "name": "es", "code": "model-download"}]
    assert engine_setup.read_state(environ)["failed_downloads"] == state["failed_downloads"]
    steps = [json.loads(line.removeprefix(PREFIX)) for line in capsys.readouterr().out.splitlines()
             if line.startswith(PREFIX)]
    assert [step["id"] for step in steps if step["event"] == "plan" for step in step["steps"]] == ["download-models"]
    top_up_again = engine_setup.top_up(engine_setup.TopUpPlan([], 0, 0, 10**12), ProgressReporter(), environ)
    assert top_up_again["failed_downloads"] == []


def test_the_top_up_without_space_fails_before_downloading(environ):
    installed_state(environ)
    log = []
    plan = engine_setup.TopUpPlan([fake(MODEL, "a", 100, log=log)], 100, 0, 0)
    with pytest.raises(CodedError) as error:
        engine_setup.top_up(plan, ProgressReporter(), environ)
    assert error.value.info.code == "engine-no-space" and log == []


def test_the_top_up_needs_an_installed_engine(environ):
    with pytest.raises(CodedError):
        engine_setup.top_up(engine_setup.TopUpPlan([], 0, 0, 10**12), ProgressReporter(), environ)


def test_the_setup_mode_is_install_top_up_or_none(environ, tmp_path, monkeypatch):
    manifests = tmp_path / "manifests"
    manifests.mkdir()
    environ = {**environ, engine_setup.MANIFEST_VARIABLE: str(manifests)}
    assert engine_setup.setup_mode(["es"], environ) == "install"
    monkeypatch.setattr(engine_setup, "needs_setup", lambda environ=None: False)
    assert engine_setup.setup_mode(["es"], environ) == "top-up"
    monkeypatch.setattr(first_start_downloads, "pending_downloads", lambda *arguments, **keywords: [])
    assert engine_setup.setup_mode(["es"], environ) is None
    without_manifests = {key: value for key, value in environ.items() if key != engine_setup.MANIFEST_VARIABLE}
    assert engine_setup.setup_mode(["es"], without_manifests) is None
