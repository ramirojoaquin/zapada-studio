"""Sound packs: the manifest is consistent with the sounds the instruments map, the first start lists the woodwinds
pack until it is there, and a pack downloads, verifies and skips what exists. Nothing reaches the network."""
from __future__ import annotations

import hashlib
import json
import re
from types import SimpleNamespace

import pytest

from zapada.audio.instrument_sounds import INSTRUMENT_SOUNDS
from zapada.errors import CodedError
from zapada.instruments.catalog import load_catalog
from zapada.runtime import first_start_downloads, sound_downloads
from zapada.runtime.model_downloads import ModelFile

PACK_OF_FAMILY = {"woodwind": "woodwinds", "harmonica": "woodwinds", "brass": "brass", "bowed": "strings",
                  "keyboard": "keys-and-mallets", "percussion": "keys-and-mallets"}


def manifest_libraries():
    return json.loads(sound_downloads.MANIFEST_PATH.read_text(encoding="utf-8"))["libraries"]


@pytest.fixture
def environ(tmp_path):
    return {"ZAPADA_DATA_DIR": str(tmp_path / "data"), "ZAPADA_CONFIG_DIR": str(tmp_path / "config")}


def test_every_file_has_a_pinned_url_a_sha256_and_a_library_with_a_free_license():
    libraries = {entry["id"]: SimpleNamespace(**entry) for entry in manifest_libraries()}
    assert {library.license for library in libraries.values()} == {"CC0-1.0", "CC-BY-4.0"}
    for pack in sound_downloads.load_packs().values():
        assert set(pack.libraries) <= set(libraries)
        for model_file in pack.files:
            assert re.fullmatch(r"[0-9a-f]{64}", model_file.sha256) and model_file.size > 0
            commit = next(library.commit for library in libraries.values() if library.repository in model_file.urls[0])
            assert f"/{commit}/" in model_file.urls[0], model_file.name
            assert not model_file.name.startswith("/") and ".." not in model_file.name.split("/")


def test_each_mapped_sfz_of_a_downloadable_library_is_in_the_pack_of_its_family():
    families = {instrument.id: instrument.family for instrument in load_catalog().instruments}
    packs = sound_downloads.load_packs()
    folders = [library["folder"] for library in manifest_libraries()]
    for instrument_id, sound in INSTRUMENT_SOUNDS.items():
        if not sound.sampled or not any(sound.sampled.startswith(folder) for folder in folders):
            continue
        pack = packs[PACK_OF_FAMILY[families[instrument_id]]]
        assert sound.sampled in {model_file.name for model_file in pack.files}, instrument_id


def test_the_first_start_lists_only_the_woodwinds_pack_until_it_is_installed(environ):
    pending = first_start_downloads.sounds_pending(environ)
    assert [(item.kind, item.name) for item in pending] == [(first_start_downloads.SOUND, "woodwinds")]
    assert pending[0].is_optional
    pack = sound_downloads.load_packs()["woodwinds"]
    assert pending[0].size == pack.size
    directory = sound_downloads.locations.sounds_dir(environ)
    for model_file in pack.files:
        target = directory / model_file.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"")
    assert first_start_downloads.sounds_pending(environ) == []


def fake_pack(tmp_path, monkeypatch, content=b"sample data"):
    source = tmp_path / "origin" / "x.wav"
    source.parent.mkdir()
    source.write_bytes(content)
    model_file = ModelFile("lib/Folder/x.wav", hashlib.sha256(content).hexdigest(), len(content), (source.as_uri(),))
    pack = sound_downloads.SoundPack("test", "Test", False, (), (model_file,))
    monkeypatch.setattr(sound_downloads, "load_packs", lambda: {"test": pack})
    return model_file


def test_ensure_pack_downloads_into_the_sounds_folder_and_a_second_run_does_nothing(tmp_path, monkeypatch, environ):
    fake_pack(tmp_path, monkeypatch)
    paths = sound_downloads.ensure_pack("test", environ=environ)
    assert paths[0].read_bytes() == b"sample data" and paths[0].parts[-3:] == ("lib", "Folder", "x.wav")
    assert sound_downloads.missing_files(sound_downloads.load_packs()["test"], environ) == []
    reported = []
    sound_downloads.ensure_pack("test", lambda done, total: reported.append(done), environ)
    assert reported == []


def test_ensure_pack_refuses_a_file_with_another_sha256(tmp_path, monkeypatch, environ):
    fake_pack(tmp_path, monkeypatch)
    (tmp_path / "origin" / "x.wav").write_bytes(b"changed on the origin")
    with pytest.raises(CodedError) as error:
        sound_downloads.ensure_pack("test", environ=environ)
    assert error.value.info.code in {"model-hash", "model-download"}


def test_install_sounds_rejects_an_unknown_pack(capsys):
    assert sound_downloads.run_install_sounds(["nope"]) == 1
    assert "Unknown pack" in capsys.readouterr().err
