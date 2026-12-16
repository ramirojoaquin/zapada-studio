"""The track tree's rules (R1 to R8 of docs/formats.md, "Track tree") on fixture curations: nested families split level
by level with the split threshold and mode of the settings, a manual decision over the mode, the percussion of the
drums as lanes, the `other` stem with no units, the lines of a section, the names of every kind of node, the notes of
a node and the upgrade of a curation of the previous format without running the Mega again."""
from __future__ import annotations

import json
import os

import numpy as np
import pytest
import soundfile
from curated_work import WINDS_SPLIT, curation_payload, stem_curation_part, write_curation, write_stem_curation
from mix_work import RATE
from test_parts import make_work

from zapada.audio.mix_state import CuratedMix, MixState, TrackSettings, YourPart, line_fallback_gains, source_gains
from zapada.audio.track_tree import (
    AudioKind,
    GroupKind,
    NameKind,
    NodeKind,
    NodeName,
    build_track_tree,
    find_node,
    name_of,
    read_node_notes,
    read_work_tracks,
    shown_lines,
    walk,
)
from zapada.formats import CURATION_VERSION
from zapada.runtime import engines
from zapada.separation import curation, recuration
from zapada.separation.curated_tracks import build_curated_tracks, record_curation_decisions
from zapada.separation.grouping import (
    ASK_ONCE,
    DEFAULT_GROUPING,
    KEEP_TOGETHER,
    SPLIT_AUTOMATICALLY,
    SPLIT_MODE_ENV,
    SPLIT_THRESHOLD_ENV,
    GroupingSettings,
    grouping_environment,
    read_grouping_settings,
)
from zapada.separation.stems import ALL_STEMS, StemEntry, StemsManifest
from zapada.transcription.notes_io import write_notes_file
from zapada.transcription.track_notes import record_track, track_notes_file
from zapada.works.parts import available_parts, leaves_to_transcribe
from zapada.works.step_versions import STEP_VERSIONS
from zapada.works.work import WorkPaths

MANIFEST = StemsManifest(44100, [StemEntry(name, f"{name}.flac", "test", -20.0) for name in ALL_STEMS])
LEVELS = {name: -6.0 for name in ("vocals", "drums", "bass", "guitar", "piano", "other")}


def leaf(head: str, name: str, family: str, catalog: str | None = None) -> dict:
    return {"key": f"other/{head}", "head": head, "stem": "other", "name": name, "catalog": catalog,
            "family": family, "family_name": "", "level_db": -8.0, "active_seconds": 80.0, "active_pct": 26.0,
            "doubtful": False, "question": None, "candidates": [], "aliases": [], "also_in": [],
            "kind": "track", "group_kind": None, "children": []}


def family(node: dict, children: list[dict], explained: float) -> dict:
    shares = {child["key"]: round(1 / len(children), 2) for child in children}
    return {**node, "kind": "group", "group_kind": "family", "children": children,
            "subdivision": {"family": node["name"], "explained": explained, "shares": shares}}


def nested_strings(strings_explained: float = 0.97, bowed_explained: float = 0.9) -> dict:
    """Strings > (Bowed strings > Violin, Cello), Harp, as curation.json v5 nests it."""
    bowed = family(leaf("bowed_strings", "Bowed strings", "bowed"), [leaf("violin", "Violin", "bowed", "Violin"),
                                                                     leaf("cello", "Cello", "bowed", "Cello")],
                   bowed_explained)
    payload = curation_payload(with_question=False)
    payload["units"] = [family(leaf("strings", "Strings", "bowed"), [bowed, leaf("harp", "Harp", "fretted")],
                               strings_explained)]
    payload["heads"] += [{"key": f"other/{head}", "head": head, "stem": "other", "level_db": -8.0, "input_db": -25.9,
                          "file": f"heads/other/{head}.flac"}
                         for head in ("strings", "bowed_strings", "violin", "cello", "harp")]
    payload["user_decisions"] = []
    return payload


def tree_of(payload: dict, grouping: GroupingSettings = DEFAULT_GROUPING, **options):
    return build_track_tree(MANIFEST, frozenset(), build_curated_tracks(payload, grouping), **options)


def shape(nodes) -> list:
    return [(node.id, shape(node.children)) if node.children else node.id for node in nodes]


def units_of(tree) -> list:
    return shape([node for node in tree if node.id.startswith("other/")])


# ---------------------------------------------------------------- R1, R3, R4, R7: families

def test_a_nested_family_splits_level_by_level_and_its_children_are_disjoint():
    tree = tree_of(nested_strings())
    assert units_of(tree) == [("other/strings", [("other/bowed_strings", ["other/violin", "other/cello"]),
                                                 "other/harp"])]
    ids = [node.id for node in walk(tree)]
    assert len(ids) == len(set(ids)) and "other" not in ids
    violin = find_node(tree, "other/violin")
    assert violin.ancestors == ("other/bowed_strings", "other/strings") and violin.kind == NodeKind.LEAF
    strings = find_node(tree, "other/strings")
    assert (strings.kind, strings.group_kind, strings.audio_kind) == (NodeKind.GROUP, GroupKind.FAMILY, AudioKind.OWN)


def winds_tree(*decisions: dict, grouping: GroupingSettings = DEFAULT_GROUPING, unexplained: float = 0.0,
               has_woodwinds: bool = True):
    """The tree of a work whose separation found Winds, Brass and its instruments and, with `has_woodwinds`,
    Woodwinds and its instruments, as the curation writes it. `unexplained` adds to the Winds head a sound its
    children do not hold (1.0 leaves them explaining about half of it)."""
    trumpet, trombone = random_band(30, 0, 10), random_band(31, 10, 20)
    saxophone, flute = random_band(32, 20, 30), random_band(33, 30, 40)
    bands = {"brass": trumpet + trombone, "trumpet": trumpet, "trombone": trombone}
    if has_woodwinds:
        bands |= {"woodwind": saxophone + flute, "saxophone": saxophone, "flute": flute}
    bands["wind"] = sum(bands[head] for head in bands if not curation.TAXONOMY[head].is_family)
    bands["wind"] = bands["wind"] + random_band(40, 0, 40) * unexplained
    levels = {"wind": -3.0, "brass": -4.0, "woodwind": -4.5, "trumpet": -6.0, "trombone": -6.5, "saxophone": -7.0,
              "flute": -7.5}
    heads = {f"other/{head}": curation.Head(f"other/{head}", head, "other", levels[head], -20.0, band, None, 150.0,
                                            50.0)
             for head, band in bands.items()}
    result = curation.curate(heads)
    payload = curation_payload(with_question=False)
    payload.update(units=result["units"], discarded=result["discarded"], folds=[], user_decisions=list(decisions))
    payload["heads"] = [{"key": key, "head": head.head, "stem": "other", "level_db": head.level_db, "input_db": -20.0,
                         "file": f"heads/other/{head.head}.flac"} for key, head in heads.items()]
    return build_curated_tracks(payload, grouping), tree_of(payload, grouping)


def random_band(seed: int, low: int, high: int, frames: int = 120) -> np.ndarray:
    rng = np.random.default_rng(seed)
    band = np.zeros((frames, curation.BAND_COUNT), dtype=np.float32)
    band[:, low:high] = rng.random((frames, high - low)) + 0.2
    return band


def top_units(tree) -> list[str]:
    return [node.id for node in tree if node.id.startswith("other/")]


@pytest.mark.parametrize("mode", [SPLIT_AUTOMATICALLY, ASK_ONCE, KEEP_TOGETHER])
def test_brass_and_woodwinds_told_apart_are_two_families_and_never_a_winds_group(mode):
    """Decision 6: when Brass and Woodwinds explain the Winds head at least as much as the split threshold, they
    replace it at the top level whatever the split mode (it applies below them: a joined Brass is one track, never
    joined with Woodwinds)."""
    curated, tree = winds_tree(grouping=GroupingSettings(split_mode=mode))
    assert find_node(tree, "other/wind") is None and curated.unit("other/wind") is None
    assert top_units(tree) == ["other/brass", "other/woodwind"]
    assert [name_of(node).english for node in tree if node.id.startswith("other/")] == ["Brass", "Woodwinds"]
    replaced = {item.key: item for item in curated.discarded}["other/wind"]
    assert (replaced.kind, replaced.is_recoverable) == ("redundant", False)
    _, joined = winds_tree({"key": "other/brass", "action": "join"})
    assert units_of(joined) == ["other/brass", ("other/woodwind", ["other/saxophone", "other/flute"])]


@pytest.mark.parametrize("mode", [SPLIT_AUTOMATICALLY, ASK_ONCE, KEEP_TOGETHER])
def test_a_trumpet_is_never_listed_under_the_woodwinds(mode):
    """A trumpet is brass: whatever the split mode, and also after joining the brass, it never lands in the Woodwinds
    unit and the saxophone and flute never land in the Brass one."""
    for decisions in ((), ({"key": "other/brass", "action": "join"},)):
        _, tree = winds_tree(*decisions, grouping=GroupingSettings(split_mode=mode))
        members = {node.id: [child.id for child in node.children] for node in tree if node.id.startswith("other/")}
        assert "other/trumpet" not in members.get("other/woodwind", [])
        assert not {"other/saxophone", "other/flute"} & set(members.get("other/brass", []))


def test_winds_not_told_apart_is_one_track_and_never_a_group():
    """When Brass and Woodwinds explain the Winds head less than the threshold, it is one Winds track (a leaf): no
    Brass or Woodwinds under it, and a Split on it does not make it a group."""
    curated, tree = winds_tree(unexplained=1.0)
    assert units_of(tree) == ["other/wind"] and name_of(find_node(tree, "other/wind")).english == "Winds"
    assert curated.unit("other/wind").members == ()
    assert {"other/brass", "other/trumpet", "other/woodwind"} <= {item.key for item in curated.discarded}
    _, split = winds_tree({"key": "other/wind", "action": "split"}, unexplained=1.0)
    assert units_of(split) == ["other/wind"]
    _, lower = winds_tree(grouping=GroupingSettings(split_threshold_percent=40), unexplained=1.0)
    assert top_units(lower) == ["other/brass", "other/woodwind"]


def test_a_winds_head_with_one_family_leaves_that_family_alone():
    _, tree = winds_tree(has_woodwinds=False)
    assert units_of(tree) == [("other/brass", ["other/trumpet", "other/trombone"])]


def test_a_level_under_the_threshold_stays_one_track_with_its_instruments_inside():
    tree = tree_of(nested_strings(bowed_explained=0.6))
    assert units_of(tree) == [("other/strings", ["other/bowed_strings", "other/harp"])]
    assert find_node(tree, "other/violin") is None


@pytest.mark.parametrize(("threshold", "expected"), [
    (70, [("other/strings", [("other/bowed_strings", ["other/violin", "other/cello"]), "other/harp"])]),
    (80, ["other/strings"]),
])
def test_the_split_threshold_of_the_settings_decides_a_family(threshold, expected):
    tree = tree_of(nested_strings(strings_explained=0.74), GroupingSettings(split_threshold_percent=threshold))
    assert units_of(tree) == expected


@pytest.mark.parametrize(("mode", "is_split", "asks"), [
    (SPLIT_AUTOMATICALLY, True, False), (ASK_ONCE, False, True), (KEEP_TOGETHER, False, False)])
def test_the_split_mode_splits_by_itself_asks_once_or_keeps_the_family_together(mode, is_split, asks):
    grouping = GroupingSettings(split_mode=mode)
    curated = build_curated_tracks(nested_strings(), grouping)
    strings = find_node(build_track_tree(MANIFEST, frozenset(), curated), "other/strings")
    assert bool(strings.children) is is_split
    assert bool(curated.split_question()) is asks
    if asks:
        assert {unit.key for unit in curated.split_question()} == {"other/strings", "other/bowed_strings"}


@pytest.mark.parametrize("mode", [SPLIT_AUTOMATICALLY, ASK_ONCE, KEEP_TOGETHER])
def test_a_manual_decision_wins_over_every_mode(mode):
    grouping = GroupingSettings(split_mode=mode)
    joined = {**nested_strings(strings_explained=0.95), "user_decisions": [{"key": "other/strings", "action": "join"}]}
    assert find_node(tree_of(joined, grouping), "other/strings").children == ()
    split = {**nested_strings(strings_explained=0.2), "user_decisions": [{"key": "other/strings", "action": "split"}]}
    assert [child.id for child in find_node(tree_of(split, grouping), "other/strings").children] == [
        "other/bowed_strings", "other/harp"]
    assert "other/strings" not in {unit.key for unit in build_curated_tracks(split, grouping).split_question()}


def test_answering_the_question_once_records_a_decision_for_each_family(tmp_path):
    paths = make_work(tmp_path, {"other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    record_curation_decisions(paths.curation_file, [("other/saxophone", "join"), ("other/organ", "confirm")])
    decisions = json.loads(paths.curation_file.read_text(encoding="utf-8"))["user_decisions"]
    assert [(item["key"], item["action"]) for item in decisions][-2:] == [("other/saxophone", "join"),
                                                                          ("other/organ", "confirm")]


# ---------------------------------------------------------------- R2: promotion

def test_a_family_left_with_one_instrument_is_one_track_or_that_instrument_if_the_person_split_it():
    """R2: no group of one. Without a decision a family left with one instrument is one track (the split rule needs 2
    children); split by the person, it shows as that instrument in its place."""
    payload = nested_strings()
    payload["user_decisions"] = [{"key": "other/cello", "action": "remove"}]
    assert units_of(tree_of(payload)) == [("other/strings", ["other/bowed_strings", "other/harp"])]
    payload["user_decisions"].append({"key": "other/bowed_strings", "action": "split"})
    tree = tree_of(payload)
    assert units_of(tree) == [("other/strings", ["other/violin", "other/harp"])]
    assert find_node(tree, "other/violin").parent == "other/strings"


# ---------------------------------------------------------------- R6: drums

def drums_payload(verdict: str, *decisions: dict) -> dict:
    return {**curation_payload(), **stem_curation_part(LEVELS, (), verdict),
            "user_decisions": list(decisions)}


def test_percussion_is_a_set_of_its_instruments_with_enough_hits_sharing_the_drums_audio():
    lanes = {"shakers": 390, "cowbell-agogo": 402, "hand-drums": 369, "claves-wood-block": 5}
    drums = find_node(tree_of(drums_payload("percussion"), percussion_lanes=lanes), "drums")
    assert (drums.group_kind, name_of(drums)) == (GroupKind.PERCUSSION_SET,
                                                  NodeName(NameKind.GROUP_KIND, "percussion", "Percussion"))
    assert [child.id for child in drums.children] == ["drums/shakers", "drums/cowbell-agogo", "drums/hand-drums"]
    assert all(child.audio_kind == AudioKind.SHARED and child.kind == NodeKind.LEAF for child in drums.children)
    assert [name_of(child).english for child in drums.children] == [
        "Shakers or tambourine", "Cowbell or agogo", "Hand drums"]


def test_before_its_transcription_the_drums_are_one_track_named_by_the_verdict():
    percussion = find_node(tree_of(drums_payload("percussion")), "drums")
    assert percussion.children == () and name_of(percussion).english == "Percussion"
    doubtful = find_node(tree_of(drums_payload("doubtful"), percussion_lanes={"congas": 40, "cowbell": 30}), "drums")
    assert doubtful.children == () and name_of(doubtful).english == "Drum kit or percussion (doubtful)"


def test_a_drum_kit_holds_its_pieces_and_the_percussion_beside_it():
    lanes = {"congas": 50, "cowbell": 20, "snare": 90, "triangle": 3}
    drums = find_node(tree_of(drums_payload("drum-kit"), percussion_lanes=lanes), "drums")
    assert drums.group_kind == GroupKind.DRUM_KIT and name_of(drums).english == "Drum kit"
    assert shape(drums.children) == ["kick", "snare", "toms", "hi_hat", "ride", "crash",
                                     ("drums/percussion", ["drums/cowbell", "drums/congas"])]
    percussion = find_node((drums,), "drums/percussion")
    assert (percussion.group_kind, percussion.audio_kind) == (GroupKind.PERCUSSION_SET, AudioKind.SHARED)
    single = find_node(tree_of(drums_payload("drum-kit"), percussion_lanes={"congas": 50}), "drums")
    assert [child.id for child in single.children][-1] == "drums/congas"


# ---------------------------------------------------------------- R8: the other stem

def test_other_with_no_units_is_one_track_of_unidentified_instruments():
    tree = build_track_tree(MANIFEST, frozenset(), None)
    other = find_node(tree, "other")
    assert other.kind == NodeKind.LEAF
    assert name_of(other) == NodeName(NameKind.UNIDENTIFIED, "other", "Unidentified instruments")


def test_with_units_other_is_a_hidden_residue_and_no_track(tmp_path):
    paths = make_work(tmp_path, {"bass": -16.0, "other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    work = read_work_tracks(paths.root)
    assert find_node(work.tree, "other") is None and work.curated_mix().residue == "other"
    assert "other" not in [part.track for part in available_parts(paths.root, with_groups=True)]


# ---------------------------------------------------------------- R5: lines

def lines_manifest(*is_clean: bool) -> dict:
    return {"tracks": {f"backing_vocals~{number}": {"origin": {"kind": "section-line", "section": "backing_vocals"},
                                                    "is_clean": clean}
                       for number, clean in enumerate(is_clean, start=1)}}


def test_clean_lines_split_by_themselves_and_unclean_ones_on_demand():
    curated = build_curated_tracks(drums_payload("drum-kit"))
    lines, dirty = shown_lines(curated, lines_manifest(True, True))
    assert lines == {"backing_vocals~1": "backing_vocals", "backing_vocals~2": "backing_vocals"} and not dirty
    assert shown_lines(curated, lines_manifest(True, False)) == ({}, frozenset())
    split = build_curated_tracks(drums_payload("drum-kit", {"key": "backing_vocals", "action": "split"}))
    assert shown_lines(split, lines_manifest(True, False))[1] == frozenset({"backing_vocals~2"})
    joined = build_curated_tracks(drums_payload("drum-kit", {"key": "backing_vocals", "action": "join"}))
    assert shown_lines(joined, lines_manifest(True, True)) == ({}, frozenset())
    kept = GroupingSettings(split_mode=KEEP_TOGETHER)
    assert shown_lines(curated, lines_manifest(True, True), kept) == ({}, frozenset())


def test_a_section_shown_as_its_lines_is_a_section_group_named_by_its_lines():
    curated = build_curated_tracks(drums_payload("drum-kit"))
    lines, _ = shown_lines(curated, lines_manifest(True, True))
    backing = find_node(build_track_tree(MANIFEST, frozenset(), curated, lines), "backing_vocals")
    assert backing.group_kind == GroupKind.SECTION
    assert [name_of(child) for child in backing.children] == [
        NodeName(NameKind.LINE, "backing_vocals~1", "Backing vocals 1", 1, name_of(backing)),
        NodeName(NameKind.LINE, "backing_vocals~2", "Backing vocals 2", 2, name_of(backing))]


# ---------------------------------------------------------------- the mixer: residue and shared nodes

def test_the_residue_of_other_sounds_with_no_strip_and_stays_silent_under_a_solo():
    mix = build_curated_tracks(curation_payload()).mix()
    names = ["bass", "other", "other/woodwind", "other/clarinet", "other/saxophone", "other/organ", "other/accordion"]
    assert source_gains(MixState(), names, mix)["other"] == 1.0
    assert source_gains(MixState(tracks={"other": TrackSettings(is_muted=True)}), names, mix)["other"] == 1.0
    assert source_gains(MixState(tracks={"bass": TrackSettings(is_soloed=True)}), names, mix)["other"] == 0.0


def test_playing_a_percussion_instrument_mutes_the_drums_and_its_siblings_play_as_midi():
    shared = {"drums/congas": "drums", "drums/cowbell": "drums"}
    mix = CuratedMix(parents=dict(shared), folds={}, shared=shared)
    state = MixState(your_part=YourPart(track="drums/congas"), is_your_part_enabled=True)
    assert source_gains(state, ["drums", "bass"], mix) == {"drums": 0.0, "bass": 1.0}
    assert line_fallback_gains(state, ["drums", "bass"], mix) == {"drums/cowbell": 1.0}
    beside_kit = source_gains(state, ["drums", "kick", "snare", "bass"], mix)
    assert beside_kit == {"drums": 0.0, "kick": 1.0, "snare": 1.0, "bass": 1.0}


# ---------------------------------------------------------------- names

def test_every_kind_of_node_has_its_name():
    payload = drums_payload("drum-kit", {"key": "other/organ", "action": "answer", "choice": "Organ",
                                         "instrument": "organ"},
                            {"key": "other/accordion", "action": "answer", "choice": "Concertina",
                             "instrument": None})
    tree = tree_of(payload)
    names = {node.id: name_of(node) for node in walk(tree)}
    assert names["vocals"] == NodeName(NameKind.STEM, "vocals", "Vocals")
    assert names["bass"] == NodeName(NameKind.STEM, "bass", "Bass")
    assert names["hi_hat"] == NodeName(NameKind.DRUM_PIECE, "hi_hat", "Hi-hat")
    assert names["drums"] == NodeName(NameKind.GROUP_KIND, "drum-kit", "Drum kit")
    assert names["other/clarinet"] == NodeName(NameKind.HEAD, "clarinet", "Clarinet")
    assert names["other/organ"] == NodeName(NameKind.CATALOG, "organ", "Organ")
    assert names["other/accordion"] == NodeName(NameKind.ANSWER, "accordion", "Concertina")


# ---------------------------------------------------------------- settings

def test_the_grouping_settings_travel_in_the_environment_and_bad_values_fall_back():
    settings = GroupingSettings(split_threshold_percent=55, split_mode=ASK_ONCE)
    environment = grouping_environment(settings)
    assert environment == {SPLIT_THRESHOLD_ENV: "55", SPLIT_MODE_ENV: ASK_ONCE}
    assert read_grouping_settings(environment) == settings
    assert read_grouping_settings({}) == DEFAULT_GROUPING == GroupingSettings(70, SPLIT_AUTOMATICALLY)
    assert read_grouping_settings({SPLIT_THRESHOLD_ENV: "nope", SPLIT_MODE_ENV: "sometimes"}) == DEFAULT_GROUPING
    assert read_grouping_settings({SPLIT_THRESHOLD_ENV: "140"}) == DEFAULT_GROUPING
    with pytest.raises(ValueError):
        GroupingSettings(split_mode="sometimes")


def test_changing_the_settings_lists_the_new_leaves_to_transcribe(tmp_path):
    paths = make_work(tmp_path, {"other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False, explained=0.74)
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    paths.curation_file.write_text(json.dumps({**payload, "user_decisions": []}), encoding="utf-8")
    assert leaves_to_transcribe(paths.root, GroupingSettings(split_threshold_percent=80)) == (
        "other/woodwind", "other/organ")
    paths.midi_dir.mkdir(parents=True, exist_ok=True)
    track_notes_file(paths, "other/clarinet").write_text("{}", encoding="utf-8")
    assert leaves_to_transcribe(paths.root, GroupingSettings(split_threshold_percent=70)) == (
        "other/saxophone", "other/organ")


# ---------------------------------------------------------------- notes of a node

def test_the_notes_of_a_percussion_instrument_are_its_lane_of_the_drums(tmp_path):
    paths = make_work(tmp_path, {"drums": -10.0})
    write_stem_curation(paths, {"drums": -6.0}, drums_kind="percussion")
    paths.midi_dir.mkdir(parents=True, exist_ok=True)
    notes = [{"pitch": 63, "start": 0.0, "end": 0.1, "velocity": 90, "lane": "congas"},
             {"pitch": 56, "start": 0.5, "end": 0.6, "velocity": 90, "lane": "cowbell"},
             {"pitch": 75, "start": 0.7, "end": 0.8, "velocity": 90, "lane": "claves"}]
    write_notes_file(track_notes_file(paths, "drums"), "track-drums", notes, [])
    record_track(paths, "drums", {"instrument": "percussion", "lanes": {"congas": 10, "cowbell": 9, "claves": 1}})
    tree = read_work_tracks(paths.root).tree
    drums = find_node(tree, "drums")
    assert [child.id for child in drums.children] == ["drums/cowbell", "drums/congas"]
    tagged = read_node_notes(paths, drums, tree)
    assert [(note["pitch"], note["leaf"]) for note in tagged] == [
        (63, "drums/congas"), (56, "drums/cowbell"), (75, "drums")]
    congas = read_node_notes(paths, find_node(tree, "drums/congas"), tree)
    assert [note["pitch"] for note in congas] == [63]


# ---------------------------------------------------------------- curation.json v4 to v5

def write_tone(path, frequency: float, seconds: float = 0.5) -> None:
    t = np.arange(int(seconds * RATE)) / RATE
    tone = (0.1 * np.sin(2 * np.pi * frequency * t)).astype(np.float32)
    soundfile.write(str(path), np.stack([tone, tone], axis=1), RATE, subtype="PCM_16")


def as_previous_format(unit: dict) -> dict:
    """A unit as curation.json v4 wrote it: the track apart from its children and a suggested subdivision."""
    track = {name: value for name, value in unit.items() if name not in ("kind", "group_kind", "children",
                                                                        "subdivision")}
    if not unit["children"]:
        return {"kind": "track", "track": track}
    return {"kind": "family", "track": track, "children": [as_previous_format(child)["track"]
                                                           for child in unit["children"]],
            "suggested": "children", "subdivision": unit["subdivision"]}


def previous_format_work(tmp_path) -> WorkPaths:
    paths = make_work(tmp_path, {"bass": -16.0, "other": -20.0})
    for stem, frequency in (("bass", 110.0), ("other", 330.0)):
        write_tone(paths.stems_dir / f"{stem}.flac", frequency)
    write_curation(paths, seconds=0.5, with_question=False)
    write_stem_curation(paths, {"bass": -6.0, "other": -6.0})
    recuration.write_features(recuration.stem_features_file(paths.stems_dir), {
        f"mix/{stem}": recuration.measure_file(paths.stems_dir / f"{stem}.flac")[1:] for stem in ("bass", "other")})
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    payload.update(version=4, units=[as_previous_format(unit) for unit in payload["units"]])
    paths.curation_file.write_text(json.dumps(payload), encoding="utf-8")
    later = os.path.getmtime(paths.stems_dir / "other.flac") + 5
    for marker in (recuration.stem_features_file(paths.stems_dir), recuration.head_features_file(paths.stems_dir)):
        os.utime(marker, (later, later))
    return paths


def test_a_curation_of_the_previous_format_is_curated_again_from_its_measures(tmp_path):
    paths = previous_format_work(tmp_path)
    assert recuration.upgrade_outdated_curation(paths.stems_dir)
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    assert payload["version"] == CURATION_VERSION == 5
    assert payload["user_decisions"] == [WINDS_SPLIT] and payload["heads"]
    for node in recuration.curation.iterate_tracks(payload["units"]):
        assert node["kind"] in ("track", "group") and isinstance(node["children"], list) and "track" not in node
    assert not recuration.upgrade_outdated_curation(paths.stems_dir)
    assert read_work_tracks(paths.root).curated is not None


def test_the_separation_steps_curate_a_previous_format_again_instead_of_separating(tmp_path):
    paths = previous_format_work(tmp_path)
    assert engines.recurates_instead(paths, "curate-stems")
    assert json.loads(paths.curation_file.read_text(encoding="utf-8"))["version"] == CURATION_VERSION
    assert engines.recurates_instead(paths, "separate-others")
    paths.step_record_file("separate-others").parent.mkdir(parents=True, exist_ok=True)
    paths.step_record_file("separate-others").write_text(
        json.dumps({"version": STEP_VERSIONS["separate-others"].version}), encoding="utf-8")
    assert not engines.recurates_instead(paths, "separate-others")


def test_a_stale_mega_part_is_not_upgraded_and_the_step_separates_again(tmp_path):
    """The tracks were separated again and curate-stems measured them, but the Mega part is of the previous ones."""
    paths = previous_format_work(tmp_path)
    later = os.path.getmtime(recuration.head_features_file(paths.stems_dir)) + 5
    os.utime(paths.stems_dir / "other.flac", (later, later))
    os.utime(recuration.stem_features_file(paths.stems_dir), (later + 5, later + 5))
    assert recuration.upgrade_outdated_curation(paths.stems_dir)
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    assert "heads" not in payload and not payload.get("units")
    assert not engines.recurates_instead(paths, "separate-others")
