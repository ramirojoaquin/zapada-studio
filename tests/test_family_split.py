"""Splitting a family into its instruments (and a section into its lines) is the user's choice, per work and per
family: Woodwinds stays as one track until the user splits it, and joining it goes back. The choice lives in
curation.json (`split` and `join` in user_decisions)."""
from __future__ import annotations

import json
from types import SimpleNamespace

from curated_work import as_leaf, curation_payload, stem_curation_part, write_curation
from test_engine_devices import load_engine_module
from test_multitrack_model import make_work

from zapada.separation import grouping
from zapada.separation.curated_tracks import (
    build_curated_tracks,
    read_curated_tracks,
    record_curation_decision,
    split_sections,
)
from zapada.transcription.track_transcription import has_curated_children
from zapada.works.multitrack import build_lanes, lane_rows
from zapada.works.parts import available_parts

WINDS = "other/woodwind"
MEMBERS = ("other/clarinet", "other/saxophone")


def joined_band(tmp_path):
    paths = make_work(tmp_path, {"bass": -16.0, "piano": -30.0, "other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False, is_winds_split=False)
    return paths


def test_a_family_stays_one_track_with_its_instruments_as_members_until_split():
    curated = build_curated_tracks(curation_payload(is_winds_split=False))
    winds = curated.unit(WINDS)
    assert winds.is_family and not winds.is_split and winds.children == ()
    assert tuple(member.key for member in winds.members) == MEMBERS
    assert [unit.key for unit in curated.all_units()] == [WINDS, "other/organ", "other/accordion"]
    assert curated.unit("other/clarinet") is None and curated.families() == (winds,)
    assert "other/clarinet" not in curated.mix().parents and "other/clarinet" not in curated.source_files()


def test_splitting_makes_the_instruments_tracks_and_joining_goes_back(tmp_path):
    paths = joined_band(tmp_path)
    record_curation_decision(paths.curation_file, WINDS, "split")
    winds = read_curated_tracks(paths.curation_file).unit(WINDS)
    assert winds.is_split and tuple(child.key for child in winds.children) == MEMBERS
    assert read_curated_tracks(paths.curation_file).mix().parents["other/clarinet"] == WINDS
    record_curation_decision(paths.curation_file, WINDS, "join")
    curated = read_curated_tracks(paths.curation_file)
    assert not curated.unit(WINDS).is_split and curated.unit("other/clarinet") is None


def test_the_choice_is_saved_once_per_family_and_the_last_one_applies(tmp_path):
    paths = joined_band(tmp_path)
    for action in ("split", "join", "split"):
        record_curation_decision(paths.curation_file, WINDS, action)
    assert read_curated_tracks(paths.curation_file).unit(WINDS).is_split
    decisions = json.loads(paths.curation_file.read_text(encoding="utf-8"))["user_decisions"]
    assert [(item["key"], item["action"]) for item in decisions] == [(WINDS, "split")]


def test_a_joined_family_is_one_part_and_one_lane_and_split_its_instruments_are(tmp_path):
    paths = joined_band(tmp_path)
    tracks = [part.track for part in available_parts(paths.root)]
    assert WINDS in tracks and not set(MEMBERS) & set(tracks)
    assert [lane.track for lane in build_lanes(paths.root)] == ["bass", "piano", WINDS, "other/organ"]
    assert not any(row.is_family for row in lane_rows(paths.root, build_lanes(paths.root)) if row.track == WINDS)
    record_curation_decision(paths.curation_file, WINDS, "split")
    tracks = [part.track for part in available_parts(paths.root)]
    assert WINDS not in tracks and tracks[2:4] == list(MEMBERS)
    assert [lane.track for lane in build_lanes(paths.root)] == ["bass", "piano", *MEMBERS, "other/organ"]


def test_a_family_the_grouping_settings_join_is_one_lane(tmp_path, monkeypatch):
    """Without a decision the person's grouping settings decide, for the lanes as for the parts: asked once and not
    answered yet, the family is one track and one lane."""
    paths = joined_band(tmp_path)
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    payload["user_decisions"] = []
    paths.curation_file.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv(grouping.SPLIT_THRESHOLD_ENV, "70")
    monkeypatch.setenv(grouping.SPLIT_MODE_ENV, grouping.ASK_ONCE)
    assert [lane.track for lane in build_lanes(paths.root)] == ["bass", "piano", WINDS, "other/organ"]
    monkeypatch.setenv(grouping.SPLIT_MODE_ENV, grouping.SPLIT_AUTOMATICALLY)
    assert [lane.track for lane in build_lanes(paths.root)] == ["bass", "piano", *MEMBERS, "other/organ"]


def test_a_family_is_never_split_into_lines_split_or_joined(tmp_path):
    paths = joined_band(tmp_path)
    assert has_curated_children(paths, WINDS)
    record_curation_decision(paths.curation_file, WINDS, "split")
    assert has_curated_children(paths, WINDS) and not has_curated_children(paths, "other/clarinet")


def test_split_sections_come_from_the_decisions_also_without_the_mega_part():
    levels = {name: -6.0 for name in ("vocals", "drums", "bass", "guitar", "piano", "other")}
    payload = {"version": curation_payload()["version"], **stem_curation_part(levels),
               "user_decisions": [{"key": "vocals", "action": "split"}, {"key": "bass", "action": "split"},
                                  {"key": "bass", "action": "join"}]}
    assert split_sections(build_curated_tracks(payload)) == frozenset({"vocals"})
    assert split_sections(None) == frozenset()
    band = curation_payload()
    band["user_decisions"].append({"key": "other/clarinet", "action": "split"})
    assert build_curated_tracks(band).split_sections == frozenset({"other/clarinet"})


def test_a_new_mega_keeps_the_line_choices_of_the_sw_tracks_and_drops_those_of_its_heads(monkeypatch):
    separate = load_engine_module(monkeypatch, "separation/separate.py", "separate_family_split_under_test")
    previous = {"user_decisions": [{"key": "vocals", "action": "split"}, {"key": "mix/piano", "action": "recover"},
                                   {"key": WINDS, "action": "split"}, {"key": "other/clarinet", "action": "split"}]}
    manifest = SimpleNamespace(entry=lambda _stem: SimpleNamespace(file="other.flac"))
    payload = separate.mega_payload(previous, manifest, {}, -20.0, {})
    assert [item["key"] for item in payload["user_decisions"]] == ["vocals", "mix/piano"]


def test_a_family_with_instruments_is_offered_the_split_never_a_name():
    """The name suggestion is only for a family heard as a single instrument: one where the separation found 2 or
    more is offered the split, joined or split, and the 2 questions never land on the same track."""
    payload = curation_payload(is_winds_split=False)
    payload["units"][0]["suggestion"] = {"head": "saxophone", "confidence": 0.91}
    winds = build_curated_tracks(payload).unit(WINDS)
    assert winds.members and winds.suggestion is None
    assert WINDS not in [unit.key for unit in build_curated_tracks(payload).questions()]
    alone = curation_payload(is_winds_split=False)
    alone["units"][0] = {**as_leaf(alone["units"][0]), "suggestion": {"head": "saxophone", "confidence": 0.91}}
    curated = build_curated_tracks(alone)
    assert curated.unit(WINDS).suggestion.head == "saxophone" and not curated.unit(WINDS).members
