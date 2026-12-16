"""The sounds a track can change to (its instrument family) and the streaming SFZ stage for live playback."""
from zapada.audio import instrument_sounds
from zapada.audio.instrument_sounds import GENERIC_FAMILY, sound_choices


def test_a_guitar_can_change_to_the_other_plucked_strings_and_its_own_sound_comes_first():
    ids = [choice.id for choice in sound_choices("guitar")]
    assert ids[0] == "guitar"
    assert {"ukulele", "banjo-5-string", "bass-4-string"} <= set(ids)
    assert len(ids) == len(set(ids))


def test_choices_of_a_generic_catalog_instrument_follow_the_family_of_the_track():
    ids = [choice.id for choice in sound_choices("roll", "keyboard")]
    assert "piano" in ids and "organ" in ids
    assert sound_choices("roll", "") == []


def test_an_unknown_instrument_uses_the_given_family_and_never_fails():
    assert sound_choices("no-such-instrument", "keyboard") == sound_choices("roll", "keyboard")
    assert GENERIC_FAMILY == "generic"


def test_every_choice_has_a_name_to_show():
    for choice in sound_choices("violin"):
        assert choice.name


def test_staging_for_live_playback_does_not_ask_sfizz_to_keep_the_samples_in_memory(tmp_path):
    folder = tmp_path / "library" / "kit"
    folder.mkdir(parents=True)
    root = folder / "kit.sfz"
    root.write_text("<region> sample=a.wav\n", encoding="utf-8")
    (folder / "a.wav").write_bytes(b"RIFF")
    sound = instrument_sounds.ResolvedSound(sound=instrument_sounds.DEFAULT_SOUND, sfz=root)
    scratch = tmp_path / "scratch"
    streamed = instrument_sounds.stage_sfz(sound, scratch, is_ram_based=False)
    in_memory = instrument_sounds.stage_sfz(sound, scratch)
    assert streamed != in_memory
    assert "hint_ram_based" not in streamed.read_text(encoding="utf-8")
    assert "hint_ram_based=1" in in_memory.read_text(encoding="utf-8")


def test_a_percussion_track_can_change_to_each_latin_instrument_and_keeps_the_kit_first():
    ids = [choice.id for choice in sound_choices("percussion")]
    assert ids[0] == "drum-kit" and "percussion" not in ids
    assert {"congas", "bongos", "timbales", "cajon", "bombo-leguero", "guiro-maracas-claves-cowbell"} <= set(ids)
    assert sound_choices("congas")[0].id == "congas"
