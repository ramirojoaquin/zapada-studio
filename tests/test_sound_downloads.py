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
PACK_OF_LIBRARY = {"naked-drums": "drums", "shinyguitar": "guitar", "black-and-blue-basses": "bass",
                   "dsmolken-double-bass": "double-bass", "caveman-cosmonaut": "synth"}
# Every percussion kit, whatever library its pieces come from, is in the drums pack.
KITS_PACK = "drums"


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
        library = next(library["id"] for library in manifest_libraries() if sound.sampled.startswith(library["folder"]))
        pack_id = KITS_PACK if sound.kit is not None else PACK_OF_LIBRARY.get(library) or PACK_OF_FAMILY[
            families[instrument_id]]
        names = {model_file.name for model_file in packs[pack_id].files}
        assert sound.sampled in names, instrument_id
        if sound.kit is not None:
            assert {piece.sfz for _, piece in sound.kit.flat_pieces()} <= names, instrument_id


def test_the_first_start_lists_only_the_packs_that_were_chosen_until_they_are_installed(environ):
    assert first_start_downloads.sounds_pending((), environ) == []
    pending = first_start_downloads.sounds_pending(["drums", "woodwinds"], environ)
    assert [(item.kind, item.name) for item in pending] == [(first_start_downloads.SOUND, "woodwinds"),
                                                           (first_start_downloads.SOUND, "drums")]
    assert all(item.is_optional for item in pending)
    pack = sound_downloads.load_packs()["woodwinds"]
    assert pending[0].size == pack.size
    directory = sound_downloads.locations.sounds_dir(environ)
    for model_file in pack.files:
        target = directory / model_file.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"")
    assert [item.name for item in first_start_downloads.sounds_pending(["woodwinds", "drums"], environ)] == ["drums"]


def fake_pack(tmp_path, monkeypatch, content=b"sample data"):
    source = tmp_path / "origin" / "x.wav"
    source.parent.mkdir()
    source.write_bytes(content)
    model_file = ModelFile("lib/Folder/x.wav", hashlib.sha256(content).hexdigest(), len(content), (source.as_uri(),))
    pack = sound_downloads.SoundPack("test", "Test", (), (model_file,))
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


def test_every_library_the_instruments_map_is_downloadable_with_its_license_file():
    """No instrument depends on a library the app cannot download: each mapped SFZ is in a pack, with its license."""
    packs = sound_downloads.load_packs()
    libraries = {entry["id"]: entry for entry in manifest_libraries()}
    for instrument_id, sound in INSTRUMENT_SOUNDS.items():
        if sound.sampled and not sound.sampled.startswith("piano/"):
            assert sound_downloads.pack_providing(sound.sampled) is not None, instrument_id
    assert set(PACK_OF_LIBRARY) <= set(libraries)
    for library_id, pack_id in PACK_OF_LIBRARY.items():
        library = libraries[library_id]
        # The drums pack also brings the VCSL strokes of the percussion kits.
        assert set(packs[pack_id].libraries) - {library_id} == ({"vcsl"} if pack_id == KITS_PACK else set())
        licenses = {model_file.name.lower() for model_file in packs[pack_id].files}
        assert f"{library['folder']}/license" in licenses
        assert library["license"] in {"CC0-1.0", "CC-BY-4.0"} and library["repository"].startswith("sfzinstruments/")


def test_no_pack_file_goes_out_of_the_sounds_folder_or_is_listed_twice():
    for pack in sound_downloads.load_packs().values():
        names = [model_file.name for model_file in pack.files]
        assert len(names) == len(set(names)), pack.id
        assert all("//" not in name and "/./" not in name and "\\" not in name for name in names), pack.id
