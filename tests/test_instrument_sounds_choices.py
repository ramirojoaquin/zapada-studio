"""The sounds a track can change to (its instrument family) and the streaming SFZ stage for live playback."""
from zapada.audio import instrument_sounds
from zapada.audio.instrument_sounds import GENERIC_FAMILY, PERCUSSION, instrument_sound, sound_choices
from zapada.instruments.catalog import load_catalog

# The General MIDI groups of 8 programs (counted from 1, as the MIDI Association publishes them) each catalog family
# may sound with: the accordions, the melodica, the bandoneon and the harmonicas are in the organ group; the harp in
# the strings; the voices in the ensembles; the banjo in the ethnic group.
PIANO, CHROMATIC_PERCUSSION, ORGAN, GUITAR, BASS, STRINGS, ENSEMBLE, BRASS, REED, PIPE, SYNTH_LEAD, SYNTH_PAD = (
    range(first, first + 8) for first in (1, 9, 17, 25, 33, 41, 49, 57, 65, 73, 81, 89))
ETHNIC = range(105, 113)
GM_GROUPS_OF_FAMILY = {
    "keyboard": (PIANO, ORGAN, STRINGS, SYNTH_LEAD, SYNTH_PAD),
    "fretted": (GUITAR, BASS, ETHNIC),
    "bowed": (STRINGS,),
    "woodwind": (REED, PIPE),
    "brass": (BRASS,),
    "harmonica": (ORGAN,),
    "percussion": (CHROMATIC_PERCUSSION, STRINGS),
    "voice": (ENSEMBLE,),
}


def test_every_catalog_instrument_sounds_by_default_as_its_own_family():
    """No instrument falls back to the sound of another family (a bass with a guitar's or an ukulele's sound): its
    default is its own sheet's, its General MIDI program is in its family's groups, the basses sound as basses, and
    the first choice of its sound menu is that same sound."""
    catalog = load_catalog()
    instruments = [each for each in catalog.instruments if each.family != GENERIC_FAMILY]
    assert len(instruments) > 70
    for instrument in instruments:
        sound = instrument_sound(instrument.id, instrument.family)
        assert sound is instrument_sounds.INSTRUMENT_SOUNDS[instrument.id], instrument.id
        if instrument.family == "percussion" and sound.is_percussion:
            assert sound.kit is not None, instrument.id
            if instrument.id in ("drum-kit", "percussion"):
                assert sound == PERCUSSION, instrument.id
        else:
            program = sound.gm_program + 1
            assert any(program in group for group in GM_GROUPS_OF_FAMILY[instrument.family]), instrument.id
        if instrument.family == "fretted":
            assert (sound.gm_program + 1 in BASS) == ("bass" in instrument.id), instrument.id
        first = sound_choices(instrument.id)[0]
        assert catalog.get(first.id).family == instrument.family, instrument.id
        assert instrument_sounds.INSTRUMENT_SOUNDS[first.id] == sound, instrument.id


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
