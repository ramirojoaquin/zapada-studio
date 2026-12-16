"""The sounds a track can change to (any pitched sound, or only kits for the unpitched percussion) and the streaming
SFZ stage for live playback."""
from zapada.audio import instrument_sounds
from zapada.audio.instrument_sounds import GENERIC_FAMILY, PERCUSSION, instrument_sound, sound_choices
from zapada.instruments.catalog import load_catalog
from zapada.instruments.model import FAMILIES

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
    assert not any(choice.is_of_own_family for choice in sound_choices("roll", "")[1:])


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


def test_a_vocal_track_gets_its_own_sounds_first_and_then_every_pitched_family_without_repeats():
    choices = sound_choices("voice", "voice")
    ids = [choice.id for choice in choices]
    assert len(ids) == len(set(ids))
    assert ids[0] in ("soprano", "choir") and choices[0].is_of_own_family
    own = [choice for choice in choices if choice.is_of_own_family]
    assert {choice.family for choice in own} == {"voice"} and {"soprano", "choir"} <= {choice.id for choice in own}
    others = [choice for choice in choices if not choice.is_of_own_family]
    assert "voice" not in {choice.family for choice in others}
    # The other families come in the catalog's order, each with its sounds together.
    families = list(dict.fromkeys(choice.family for choice in others))
    assert families == [family for family in FAMILIES if family in families]
    assert {"keyboard", "fretted", "bowed", "woodwind", "brass", "harmonica", "percussion"} <= set(families)
    assert {"piano", "bass-4-string", "violin", "trumpet-bb", "marimba"} <= set(ids)
    assert not any(instrument_sound(choice.id).is_percussion for choice in choices)


def test_an_unpitched_percussion_track_can_only_choose_percussion_kits():
    for track in ("drum-kit", "percussion", "congas"):
        choices = sound_choices(track, "percussion")
        assert choices and choices[0].id == (track if track != "percussion" else "drum-kit")
        assert all(instrument_sound(choice.id).is_percussion for choice in choices)
        assert {choice.family for choice in choices} == {"percussion"}
        assert all(choice.is_of_own_family for choice in choices)


def test_pitched_percussion_counts_as_pitched_and_can_take_any_pitched_sound():
    ids = [choice.id for choice in sound_choices("marimba", "percussion")]
    assert ids[0] == "marimba" and {"vibraphone", "timpani", "piano", "violin"} <= set(ids)
    assert not {"drum-kit", "congas"} & set(ids)


def test_a_sound_of_another_family_keeps_its_own_range_and_offset_for_the_notes_of_the_track():
    """A vocal line played with the bass: its notes are brought into the bass's sampled range by octaves and then moved
    by the library's offset, as for a bass track."""
    bass = instrument_sound("bass-4-string")
    assert (bass.sampled_range, bass.note_offset) == ((23, 64), 12)
    assert instrument_sounds.sampled_note(bass, 60) == 72
    assert instrument_sounds.sampled_note(bass, 76) == 64 + 12
    assert instrument_sounds.sampled_note(bass, 30) == 42
    piccolo = instrument_sound("piccolo")
    assert instrument_sounds.sampled_note(piccolo, 60) == 84 - 12
