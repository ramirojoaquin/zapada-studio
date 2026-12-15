"""Mixer track tree and Play along rules, without Qt."""
from __future__ import annotations

from zapada.audio.mix_state import MixPreset, MixState, PartMode, TrackSettings, YourPart, meter_gains, source_gains
from zapada.audio.track_tree import (
    OTHER,
    CatalogInstrument,
    PartChoice,
    TrackNode,
    TreeRow,
    active_preset,
    audible_tracks,
    build_track_tree,
    can_play_along,
    choose_instrument,
    family_counts,
    find_node,
    has_mixer,
    is_inherited_mute,
    normalized,
    search_instruments,
    selectable_parts,
    track_ids,
    tree_rows,
    visible_nodes,
)
from zapada.separation.curated_tracks import build_curated_tracks
from zapada.separation.stems import ALL_STEMS, STEMS_FROM_MIX, StemEntry, StemsManifest

ALTO_SAX = CatalogInstrument("alto-sax", "Alto saxophone", "woodwind")
VIOLIN = CatalogInstrument("violin", "Violin", "bowed")
TWELVE_STRING = CatalogInstrument("guitar-12-string", "12-string guitar", "fretted")
SOPRANO = CatalogInstrument("soprano", "Soprano", "voice")
CHOIR = CatalogInstrument("choir", "Choir", "voice")
CATALOG = (ALTO_SAX, VIOLIN, TWELVE_STRING, SOPRANO, CHOIR)


def manifest(*names: str) -> StemsManifest:
    return StemsManifest(44100, [StemEntry(name, f"{name}.flac", "model", -20.0) for name in names])


def full_tree():
    return build_track_tree(manifest(*ALL_STEMS), frozenset({"piano"}))


def test_a_work_without_separation_has_no_tracks_and_no_mixer():
    assert build_track_tree(None) == ()
    assert not has_mixer(build_track_tree(None))
    assert not has_mixer(build_track_tree(manifest("piano")))


def sw_curated(discarded: tuple[str, ...], *decisions: dict):
    from curated_work import stem_curation_part
    payload = {"version": 1, "user_decisions": list(decisions),
               **stem_curation_part({name: -6.0 for name in STEMS_FROM_MIX}, discarded)}
    return build_curated_tracks(payload)


def test_play_along_needs_two_kept_tracks_and_the_mixer_stays_to_recover_them():
    """Play along only with at least 2 remaining tracks, in any mode; with a single one (a lone piano where the rest
    was discarded) the Tracks panel stays, to recover from Discarded or raise the Sensitivity."""
    others = tuple(name for name in STEMS_FROM_MIX if name != "piano")
    curated = sw_curated(others)
    tree = build_track_tree(manifest(*STEMS_FROM_MIX), frozenset(), curated)
    assert [node.id for node in tree] == ["piano"]
    assert has_mixer(tree, curated) and not can_play_along(tree)
    curated = sw_curated(others, {"key": "mix/bass", "action": "recover"})
    tree = build_track_tree(manifest(*STEMS_FROM_MIX), frozenset(), curated)
    assert [node.id for node in tree] == ["bass", "piano"] and can_play_along(tree)
    nothing_kept = sw_curated(STEMS_FROM_MIX)
    assert build_track_tree(manifest(*STEMS_FROM_MIX), frozenset(), nothing_kept) == ()
    assert has_mixer((), nothing_kept) and not can_play_along(())
    assert can_play_along(full_tree())


def test_tracks_follow_the_panel_order_with_drum_pieces_and_voices_as_children():
    tree = full_tree()
    assert [node.id for node in tree] == ["vocals", "drums", "bass", "guitar", "piano", "other"]
    drums = find_node(tree, "drums")
    assert [child.id for child in drums.children] == ["kick", "snare", "toms", "hi_hat", "ride", "crash"]
    assert all(child.parent == "drums" for child in drums.children)
    assert [child.id for child in find_node(tree, "vocals").children] == ["lead_vocals", "backing_vocals"]
    assert has_mixer(tree) and len(track_ids(tree)) == 14


def test_only_the_stems_in_the_manifest_become_tracks_and_notes_mark_the_part():
    tree = build_track_tree(manifest("vocals", "piano", "kick"), frozenset({"piano"}))
    assert [node.id for node in tree] == ["vocals", "piano"]
    assert find_node(tree, "vocals").children == ()
    assert find_node(tree, "piano").has_notes and not find_node(tree, "vocals").has_notes
    assert find_node(tree, "kick") is None


def test_every_family_and_each_child_can_be_my_part_in_the_tree_order():
    """A family means its whole track, a child that child alone: both are listed, each once."""
    tree = full_tree()
    assert selectable_parts(tree) == ("vocals", "lead_vocals", "backing_vocals", "drums", "kick", "snare", "toms",
                                      "hi_hat", "ride", "crash", "bass", "guitar", "piano", "other")
    assert selectable_parts(build_track_tree(manifest("vocals", "bass"))) == ("vocals", "bass")


def test_the_visible_tracks_are_the_top_level_ones_and_the_children_of_open_families():
    tree = full_tree()
    closed = ("vocals", "drums", "bass", "guitar", "piano", "other")
    assert [node.id for node in visible_nodes(tree, ())] == list(closed)
    assert [node.id for node in visible_nodes(tree, {"drums"})] == [
        "vocals", "drums", "kick", "snare", "toms", "hi_hat", "ride", "crash", "bass", "guitar", "piano", "other"]
    # A grandchild shows only with all its families open.
    trumpet = TrackNode("other/trumpet", parent="other/wind", ancestors=("other/wind", "other"))
    wind = TrackNode("other/wind", children=(trumpet,), parent="other")
    nested = (TrackNode("other", children=(wind,)),)
    assert [node.id for node in visible_nodes(nested, {"other/wind"})] == ["other"]
    assert [node.id for node in visible_nodes(nested, {"other"})] == ["other", "other/wind"]
    assert [node.id for node in visible_nodes(nested, {"other", "other/wind"})] == [
        "other", "other/wind", "other/trumpet"]


def test_an_instrument_without_its_own_track_sounds_inside_other():
    assert choose_instrument(ALTO_SAX, full_tree()) == PartChoice(OTHER, "alto-sax", OTHER)
    assert choose_instrument(ALTO_SAX, build_track_tree(manifest("piano", "bass"))) == PartChoice(None, "alto-sax")


def test_an_instrument_of_a_track_the_song_has_uses_that_track_without_notice():
    assert choose_instrument(TWELVE_STRING, full_tree()) == PartChoice("guitar", "guitar-12-string")
    assert choose_instrument(SOPRANO, full_tree()) == PartChoice("lead_vocals", "soprano")
    assert choose_instrument(SOPRANO, build_track_tree(manifest("vocals", "bass"))) == PartChoice("vocals", "soprano")
    assert choose_instrument(CHOIR, full_tree()) == PartChoice("backing_vocals", "choir")


def test_a_curated_unit_with_the_instrument_id_wins():
    """The curated units are added to the tree: an isolated sax turns off alone, without touching Others."""
    curated = (*build_track_tree(manifest("other", "piano")), TrackNode("alto-sax"))
    assert choose_instrument(ALTO_SAX, curated) == PartChoice("alto-sax", "alto-sax")


def test_search_ignores_accents_and_case_and_needs_every_word():
    assert normalized("Violín") == "violin"
    assert search_instruments(CATALOG, "violin") == (VIOLIN,)
    assert search_instruments(CATALOG, "SAXOPHONE") == (ALTO_SAX,)
    assert search_instruments(CATALOG, "guitar 12") == (TWELVE_STRING,)
    assert search_instruments(CATALOG, "guitar 7") == ()
    assert search_instruments(CATALOG, "   ") == ()


def test_family_counts_keep_the_given_order_and_zeroes():
    counts = family_counts(CATALOG, ("keyboard", "voice", "woodwind"))
    assert list(counts.items()) == [("keyboard", 0), ("voice", 2), ("woodwind", 1)]


def test_muting_a_parent_mutes_its_children_but_not_the_other_way():
    tree = full_tree()
    kick, snare = find_node(tree, "kick"), find_node(tree, "snare")
    state = MixState(tracks={"drums": TrackSettings(is_muted=True)})
    assert is_inherited_mute(state, kick) and is_inherited_mute(state, snare)
    state = MixState(tracks={"kick": TrackSettings(is_muted=True)})
    assert not is_inherited_mute(state, snare) and not is_inherited_mute(state, find_node(tree, "drums"))


def test_active_preset_describes_the_state():
    assert active_preset(MixState()) is MixPreset.ALL
    assert active_preset(MixState(tracks={"bass": TrackSettings()})) is MixPreset.ALL
    part = YourPart("bass")
    assert active_preset(MixState(your_part=part, is_your_part_enabled=True)) is MixPreset.WITHOUT_MY_PART
    assert active_preset(MixState(tracks={"bass": TrackSettings(is_soloed=True)}, your_part=part)) \
        is MixPreset.ONLY_MY_PART
    assert active_preset(MixState(tracks={"bass": TrackSettings(volume_percent=60)})) is None
    assert active_preset(MixState(tracks={"drums": TrackSettings(is_muted=True)})) is None
    assert active_preset(MixState(tracks={"drums": TrackSettings(is_soloed=True)}, your_part=part)) is None


def audible(state: MixState, tree) -> frozenset[str]:
    """The tracks that sound according to the real mix gains (the only rule)."""
    names = [node.id for node in tree_nodes(tree) if node.unit is None]
    return audible_tracks(tree, source_gains(state, names), meter_gains(state, names))


def tree_nodes(tree):
    for node in tree:
        yield node
        yield from tree_nodes(node.children)


def test_audible_tracks_follow_mute_solo_and_play_along():
    tree = full_tree()
    everything = set(track_ids(tree))
    assert audible(MixState(), tree) == everything
    muted = audible(MixState(tracks={"drums": TrackSettings(is_muted=True)}), tree)
    assert muted == everything - {"drums", "kick", "snare", "toms", "hi_hat", "ride", "crash"}
    # With an S the track sounds, its parent (through it) and nothing else; an S on the parent makes its children sound.
    assert audible(MixState(tracks={"lead_vocals": TrackSettings(is_soloed=True)}), tree) == {
        "vocals", "lead_vocals"}
    assert audible(MixState(tracks={"vocals": TrackSettings(is_soloed=True)}), tree) == {
        "vocals", "lead_vocals", "backing_vocals"}
    playing = MixState(your_part=YourPart("bass", PartMode.MUTED), is_your_part_enabled=True)
    assert audible(playing, tree) == everything - {"bass"}
    guided = MixState(your_part=YourPart("bass", PartMode.GUIDE), is_your_part_enabled=True)
    assert audible(guided, tree) == everything


def test_a_track_at_volume_0_is_not_audible():
    tree = full_tree()
    assert "guitar" not in audible(MixState(tracks={"guitar": TrackSettings(volume_percent=0)}), tree)
    guided_at_0 = MixState(your_part=YourPart("bass", PartMode.GUIDE, guide_percent=0), is_your_part_enabled=True)
    assert "bass" not in audible(guided_at_0, tree)


def test_top_level_order_and_children_come_from_the_stems_module():
    from zapada.audio import track_tree
    from zapada.separation import stems

    assert track_tree.TOP_LEVEL_ORDER == ("vocals", "drums", "bass", "guitar", "piano", "other")
    assert set(track_tree.TOP_LEVEL_ORDER) == set(stems.STEMS_FROM_MIX)
    assert track_tree.CHILDREN_OF is stems.STEM_CHILDREN


def test_tree_rows_indent_each_child_and_title_a_family_that_is_not_offered():
    tree = build_track_tree(manifest(*ALL_STEMS))
    rows = tree_rows(tree, ["bass", "lead_vocals", "backing_vocals", "drums", "piano"])
    assert rows == (TreeRow("vocals", 0, True), TreeRow("lead_vocals", 1), TreeRow("backing_vocals", 1),
                    TreeRow("drums", 0), TreeRow("bass", 0), TreeRow("piano", 0))


def test_tree_rows_nest_curated_families_and_keep_unknown_tracks_last():
    from curated_work import curation_payload
    tree = build_track_tree(manifest("bass", "other"), curated=build_curated_tracks(curation_payload(False)))
    rows = tree_rows(tree, ["other/trumpet", "bass", "other/organ", "lost"])
    assert rows == (TreeRow("bass", 0), TreeRow("other", 0, True), TreeRow("other/wind", 1, True),
                    TreeRow("other/trumpet", 2), TreeRow("other/organ", 1), TreeRow("lost", 0))
    assert tree_rows((), ["piano"]) == (TreeRow("piano", 0),)
