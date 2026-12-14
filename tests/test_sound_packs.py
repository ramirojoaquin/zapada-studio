"""Sound packs inside the app: the part that is read as another instrument sounds as that instrument (its render and
its render key), the pack a part needs is found when missing, and a pack is removed without touching the rest."""
from __future__ import annotations

from test_part_audio import make_band

from zapada.audio import part_audio
from zapada.audio.instrument_sounds import instrument_sound, missing_sound_pack
from zapada.runtime import sound_downloads
from zapada.works.view_state import VIEW_FILE_NAME, ViewSettings, write_view_file


def read_as(paths, tracks: dict[str, str]) -> None:
    write_view_file(paths.transcription_dir / VIEW_FILE_NAME, ViewSettings(read_as=tracks))


def test_a_track_read_as_another_instrument_is_rendered_with_that_sound_and_the_stems_stay(tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_SOUNDS_DIR", str(tmp_path / "sounds"))
    paths = make_band(tmp_path / "work")
    stem = paths.stems_dir / "bass.flac"
    stem_bytes = stem.read_bytes()
    before = {part.track: part for part in part_audio.list_note_parts(paths.root)}
    read_as(paths, {"bass": "flute"})
    after = {part.track: part for part in part_audio.list_note_parts(paths.root)}
    assert after["bass"].instrument == "flute" and before["bass"].instrument != "flute"
    assert after["bass"].family == before["bass"].family
    assert after["drums"].instrument == before["drums"].instrument
    assert part_audio.resolve_part_sound(after["bass"]).sound == instrument_sound("flute")
    keys = [part_audio.render_key(part, part_audio.resolve_part_sound(part), 44100)
            for part in (before["bass"], after["bass"])]
    assert keys[0] != keys[1]
    assert stem.read_bytes() == stem_bytes


def test_the_pack_of_a_missing_sound_is_found_until_its_library_is_there(tmp_path):
    environ = {"ZAPADA_SOUNDS_DIR": str(tmp_path)}
    pack = missing_sound_pack("flute", environ=environ)
    assert pack is not None and pack.id == "woodwinds"
    sfz = tmp_path / instrument_sound("flute").sampled
    sfz.parent.mkdir(parents=True)
    sfz.write_text("")
    assert missing_sound_pack("flute", environ=environ) is None


def test_the_parts_read_as_a_missing_pack_ask_for_it_once(tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_SOUNDS_DIR", str(tmp_path / "sounds"))
    paths = make_band(tmp_path / "work")
    read_as(paths, {"bass": "flute", "drums": "oboe"})
    parts = part_audio.list_note_parts(paths.root)
    assert part_audio.missing_sound_packs(parts)[0] == "woodwinds"
    assert part_audio.missing_sound_packs(parts).count("woodwinds") == 1


def test_removing_a_pack_deletes_its_files_and_empty_folders_but_not_other_files(tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_SOUNDS_DIR", str(tmp_path))
    pack = sound_downloads.load_packs()["woodwinds"]
    for model_file in pack.files[:3]:
        (tmp_path / model_file.name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / model_file.name).write_bytes(b"x")
    mine = tmp_path / "mine" / "keep.sfz"
    mine.parent.mkdir()
    mine.write_text("")
    assert sound_downloads.remove_pack("woodwinds") == 3
    assert mine.is_file()
    assert [path for path in tmp_path.iterdir()] == [tmp_path / "mine"]
    assert not sound_downloads.is_installed(pack)
