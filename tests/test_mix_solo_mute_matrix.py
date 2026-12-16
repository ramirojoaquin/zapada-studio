"""M and S on every kind of track of the band, checked with the gains the mix computes (not by eye): a child's solo
makes only that child audible, a group's solo its whole subtree, and a mute silences exactly the subtree it is
on. The kinds: voices children, family children (Trumpet, Saxophone), section lines, drum kit pieces and percussion
instruments, which sound inside their group's recording until they play as MIDI."""
from __future__ import annotations

from dataclasses import replace

import pytest
from band_tree import PERCUSSION_LANES, band_curated, band_tree

from zapada.audio.mix_state import (
    CuratedMix,
    MixState,
    TrackSettings,
    TrackSource,
    is_inside_recording,
    part_gains,
    part_term,
    playback_mix,
    with_track_solo,
)
from zapada.audio.track_tree import TrackNode, walk
from zapada.separation.stems import ALL_STEMS

SECTION_LINES = {"other/trumpet~1": "other/trumpet", "other/trumpet~2": "other/trumpet",
                 "backing_vocals~1": "backing_vocals", "backing_vocals~2": "backing_vocals"}
SHAKERS = "drums/shakers"


def curated_mix(verdict: str) -> CuratedMix:
    shared = {node.id: node.parent for node in walk(band_tree(verdict)) if node.is_shared}
    return replace(band_curated(verdict).mix(), shared=shared, lines=dict(SECTION_LINES))


def heard(state: MixState, mix: CuratedMix, tracks: list[str]) -> set[str]:
    """The tracks that sound, by the gain each is heard with (`part_gains`: its level times its groups', 0 if the mix
    leaves it out), which is what its meter and its MIDI render follow."""
    gains = part_gains(state, ALL_STEMS, tuple(tracks), mix)
    return {track for track in tracks if gains[track] > 1e-9}


def subtree(node: TrackNode, mix: CuratedMix, tracks: list[str]) -> set[str]:
    """The tracks of the matrix inside `node`: itself, its descendants and the lines of any of them."""
    ids = {inner.id for inner in walk((node,))}
    return (ids | {line for line, owner in mix.lines.items() if owner in ids}) & set(tracks)


@pytest.fixture(params=["percussion", "drum-kit"])
def band(request):
    verdict = request.param
    tree = band_tree(verdict)
    mix = curated_mix(verdict)
    # A section is heard line by line: its lines stand for it.
    tracks = [node.id for node in walk(tree) if node.id not in mix.lines.values()] + list(mix.lines)
    return tree, mix, tracks


def test_a_track_of_every_kind_is_in_the_matrix(band):
    _, mix, tracks = band
    assert {"lead_vocals", "other/trombone", "other/saxophone", "other/trumpet~1", "backing_vocals~2"} <= set(tracks)
    assert SHAKERS in mix.shared and SHAKERS in tracks


def test_nothing_on_solo_or_mute_plays_every_track(band):
    _, mix, tracks = band
    assert heard(MixState(), mix, tracks) == set(tracks)


def test_the_solo_of_a_track_leaves_only_its_subtree_audible(band):
    tree, mix, tracks = band
    for node in walk(tree):
        state = with_track_solo(MixState(), node.id, True, mix)
        inside = subtree(node, mix, tracks)
        # A group above a soloed track keeps its own render on (it is its container), no other track sounds.
        assert heard(state, mix, tracks) - set(node.ancestors) == inside, node.id
        files, _, _ = playback_mix(state, ALL_STEMS, [], mix)
        ids = {inner.id for inner in walk((node,))}
        folded = {fold for fold, stem in mix.folds.items() if stem in ids}
        assert {name for name, gain in files.items() if gain > 1e-9} <= inside | ids | folded, node.id


def test_the_solo_of_a_section_line_leaves_only_that_line(band):
    _, mix, tracks = band
    for line in mix.lines:
        state = with_track_solo(MixState(), line, True, mix)
        assert heard(state, mix, tracks) == {line}, line


def test_the_mute_of_a_track_silences_exactly_its_subtree(band):
    tree, mix, tracks = band
    for node in walk(tree):
        state = MixState()
        if node.is_shared:
            state.tracks[node.parent] = TrackSettings(source=TrackSource.MIDI)
        state.tracks[node.id] = replace(state.settings(node.id), is_muted=True)
        assert heard(state, mix, tracks) == set(tracks) - subtree(node, mix, tracks), node.id


def test_soloing_a_percussion_instrument_plays_it_as_midi_and_nothing_else():
    mix = curated_mix("percussion")
    for lane in PERCUSSION_LANES:
        track = f"drums/{lane}"
        assert is_inside_recording(MixState(), track, mix)
        state = with_track_solo(MixState(), track, True, mix)
        assert state.settings(track).source == TrackSource.MIDI
        assert state.settings("drums").source == TrackSource.ORIGINAL
        gains, _, _ = playback_mix(state, ALL_STEMS, [track], mix)
        sounding = {name for name, gain in gains.items() if gain > 1e-9}
        assert sounding == {part_term(track)}, track


def test_taking_the_solo_off_a_percussion_instrument_leaves_it_as_midi_and_the_group_untouched():
    mix = curated_mix("percussion")
    soloed = with_track_solo(MixState(), SHAKERS, True, mix)
    freed = with_track_solo(soloed, SHAKERS, False, mix)
    assert not freed.settings(SHAKERS).is_soloed and freed.settings(SHAKERS).source == TrackSource.MIDI
    assert freed.settings("drums") == TrackSettings()


def test_a_percussion_instrument_already_as_midi_or_under_a_midi_group_keeps_its_source():
    mix = curated_mix("percussion")
    under_midi = MixState(tracks={"drums": TrackSettings(source=TrackSource.MIDI)})
    assert not is_inside_recording(under_midi, SHAKERS, mix)
    assert with_track_solo(under_midi, SHAKERS, True, mix).settings(SHAKERS).source == TrackSource.ORIGINAL
    own_midi = MixState(tracks={SHAKERS: TrackSettings(source=TrackSource.MIDI)})
    assert not is_inside_recording(own_midi, SHAKERS, mix)


def test_a_track_with_a_file_of_its_own_never_changes_source_on_solo():
    mix = curated_mix("percussion")
    for track in ("drums", "other/trumpet", "lead_vocals", "other/trumpet~1"):
        assert not is_inside_recording(MixState(), track, mix)
        assert with_track_solo(MixState(), track, True, mix).settings(track).source == TrackSource.ORIGINAL
