"""Track tree with the curated Others units and Play along on a
unit: the units hang from Others with the same parent and children logic as Voices and Drums."""
from __future__ import annotations

from curated_work import curation_payload, stem_curation_part

from zapada.audio.mix_state import MixState, TrackSettings, meter_gains, source_gains
from zapada.audio.track_tree import (
    CatalogInstrument,
    audible_tracks,
    build_track_tree,
    choose_instrument,
    find_node,
    is_inherited_mute,
    part_choice,
    selectable_parts,
    track_ids,
    walk,
)
from zapada.separation.curated_tracks import build_curated_tracks
from zapada.separation.stems import ALL_STEMS, StemEntry, StemsManifest

MANIFEST = StemsManifest(44100, [StemEntry(name, f"{name}.flac", "test", -20.0) for name in ALL_STEMS])


def decided(*decisions: dict):
    payload = curation_payload()
    payload["user_decisions"] += list(decisions)
    return build_curated_tracks(payload)


def band_tree(*decisions: dict):
    return build_track_tree(MANIFEST, frozenset(), decided(*decisions))


def test_curated_units_hang_from_other_and_the_family_from_its_children():
    tree = band_tree()
    other = find_node(tree, "other")
    assert [child.id for child in other.children] == ["other/wind", "other/organ", "other/accordion"]
    wind = find_node(tree, "other/wind")
    assert [child.id for child in wind.children] == ["other/trumpet", "other/saxophone"]
    saxophone = find_node(tree, "other/saxophone")
    assert saxophone.parent == "other/wind" and saxophone.ancestors == ("other/wind", "other")
    assert saxophone.depth() == 2 and saxophone.unit.name == "Saxophone"
    assert other.ids() == ("other", "other/wind", "other/trumpet", "other/saxophone", "other/organ", "other/accordion")
    assert [node.id for node in walk(tree)][-6:] == list(other.ids())


def test_without_curation_other_has_no_children():
    tree = build_track_tree(MANIFEST)
    assert find_node(tree, "other").children == ()
    assert "other/wind" not in track_ids(tree)


def test_discarded_heads_are_not_tracks_until_recovered():
    tree = band_tree()
    assert "other/viola" not in track_ids(tree)
    tree = band_tree({"key": "other/viola", "action": "recover", "at": "2026-12-03T10:00:00"})
    viola = find_node(tree, "other/viola")
    assert viola is not None and viola.parent == "other" and viola.unit.is_recovered and viola.unit.is_doubtful


def test_a_removed_unit_leaves_the_tree_and_its_sound_stays_in_its_mother():
    tree = band_tree({"key": "other/saxophone", "action": "remove", "at": "2026-12-03T10:00:00"})
    assert find_node(tree, "other/saxophone") is None
    assert [child.id for child in find_node(tree, "other/wind").children] == ["other/trumpet"]


def test_muting_other_or_the_family_mutes_the_grandchildren():
    tree = band_tree()
    saxophone = find_node(tree, "other/saxophone")
    assert is_inherited_mute(MixState(tracks={"other": TrackSettings(is_muted=True)}), saxophone)
    assert is_inherited_mute(MixState(tracks={"other/wind": TrackSettings(is_muted=True)}), saxophone)
    assert not is_inherited_mute(MixState(tracks={"other/organ": TrackSettings(is_muted=True)}), saxophone)


def test_units_can_be_my_part_after_other_and_suggest_their_instrument():
    tree = band_tree()
    parts = selectable_parts(tree)
    assert parts[-6:] == ("other", "other/wind", "other/trumpet", "other/saxophone", "other/organ", "other/accordion")
    choice = part_choice(find_node(tree, "other/trumpet"))
    assert choice.track == "other/trumpet" and choice.instrument == "trumpet-bb" and choice.sounds_inside is None
    assert part_choice(find_node(tree, "bass")).instrument is None


def test_choosing_an_instrument_uses_its_curated_unit_and_otherwise_sounds_inside_other():
    """the sax of a band work has a unit; a violin does not, it sounds inside Others with the notice."""
    tree = band_tree()
    tenor = choose_instrument(CatalogInstrument("tenor-sax", "Tenor saxophone", "woodwind"), tree)
    assert tenor.track == "other/saxophone" and tenor.instrument == "tenor-sax" and tenor.sounds_inside is None
    violin = choose_instrument(CatalogInstrument("violin", "Violin", "bowed"), tree)
    assert violin.track == "other" and violin.sounds_inside == "other"


def test_an_answered_doubt_makes_its_answer_the_suggested_instrument():
    tree = band_tree({"key": "other/accordion", "action": "answer", "choice": "Bandoneon", "instrument": "bandoneon",
                      "at": "2026-12-03T10:00:00"})
    accordion = find_node(tree, "other/accordion")
    assert accordion.unit.name == "Bandoneon" and part_choice(accordion).instrument == "bandoneon"
    choice = choose_instrument(CatalogInstrument("bandoneon", "Bandoneon", "keyboard"), tree)
    assert choice.track == "other/accordion"


def test_audible_curated_units_follow_the_mix_gains():
    curated = decided()
    tree = build_track_tree(MANIFEST, frozenset(), curated)
    names = [name for name in ALL_STEMS]

    def audible(state: MixState) -> frozenset[str]:
        mix = curated.mix()
        return audible_tracks(tree, source_gains(state, names, mix), meter_gains(state, names, mix))

    units = {"other/wind", "other/trumpet", "other/saxophone", "other/organ", "other/accordion"}
    assert units <= audible(MixState())
    saxophone_muted = audible(MixState(tracks={"other/saxophone": TrackSettings(is_muted=True)}))
    assert "other/saxophone" not in saxophone_muted and {"other/trumpet", "other/wind"} <= saxophone_muted
    wind_muted = audible(MixState(tracks={"other/wind": TrackSettings(is_muted=True)}))
    assert not {"other/wind", "other/trumpet", "other/saxophone"} & wind_muted and "other/organ" in wind_muted
    organ_at_0 = audible(MixState(tracks={"other/organ": TrackSettings(volume_percent=0)}))
    assert "other/organ" not in organ_at_0 and "other/accordion" in organ_at_0


def sw_tree(discarded: tuple[str, ...] = (), drums_kind: str | None = None, *decisions: dict):
    levels = {name: -6.0 for name in ("vocals", "drums", "bass", "guitar", "piano", "other")}
    payload = {**curation_payload(), **stem_curation_part(levels, discarded, drums_kind)}
    payload["user_decisions"] = list(decisions)
    return build_track_tree(MANIFEST, frozenset(), build_curated_tracks(payload))


def test_a_discarded_sw_track_is_not_a_row_until_recovered():
    assert find_node(sw_tree(("piano",)), "piano") is None
    assert find_node(sw_tree(("piano",), None, {"key": "mix/piano", "action": "recover"}), "piano") is not None


def test_percussion_is_one_track_without_drum_pieces():
    drums = find_node(sw_tree((), "percussion"), "drums")
    assert drums.is_percussion and drums.children == ()
    drums = find_node(sw_tree((), "drum-kit"), "drums")
    assert not drums.is_percussion and [child.id for child in drums.children][:2] == ["kick", "snare"]
    answered = sw_tree((), "doubtful", {"key": "mix/drums", "action": "answer", "choice": "Percussion"})
    assert find_node(answered, "drums").is_percussion
