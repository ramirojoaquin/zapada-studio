"""The rule that turns the name our track classifier heard into a suggestion (fake names) and the curation file round
trip: re-curation derives the suggestion, a decision hides it."""
from __future__ import annotations

import json

import pytest
from curated_work import as_leaf, curation_payload

from zapada.separation import recuration
from zapada.separation.curated_tracks import (
    build_curated_tracks,
    instrument_for_choice,
    read_curated_tracks,
    record_curation_decision,
)
from zapada.separation.track_naming import (
    NameSuggestion,
    attach_suggestions,
    family_candidates,
    parse_suggestion,
    suggest_name,
)


def heard(head: str, confidence: float = 0.9) -> NameSuggestion:
    return NameSuggestion(head, confidence)


def test_an_instrument_heard_in_a_family_track_is_suggested():
    suggestion = suggest_name("woodwind", heard("saxophone"))
    assert suggestion is not None and (suggestion.head, suggestion.confidence) == ("saxophone", 0.9)
    assert suggest_name("wind", heard("trumpet")).head == "trumpet"
    assert suggest_name("bowed_strings", heard("cello")).head == "cello"


def test_a_narrower_family_is_suggested_to_a_broader_one():
    assert suggest_name("wind", heard("brass")).head == "brass"


def test_another_instrument_than_the_head_is_suggested():
    assert suggest_name("clarinet", heard("saxophone")).head == "saxophone"
    assert suggest_name("synth", heard("organ")).head == "organ"


def test_the_same_head_or_a_family_above_it_is_not_suggested():
    assert suggest_name("saxophone", heard("saxophone")) is None
    assert suggest_name("clarinet", heard("woodwind")) is None
    assert suggest_name("trumpet", heard("wind")) is None


def test_without_a_name_nothing_is_suggested():
    assert suggest_name("wind", None) is None


def test_a_name_of_an_unknown_head_is_refused():
    assert parse_suggestion(None) is None
    with pytest.raises(ValueError, match="kazoo"):
        parse_suggestion({"head": "kazoo", "confidence": 0.9})


def write_curation_file(directory, payload: dict):
    path = directory / "curation.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def naming_entry(head: str | None, confidence: float = 0.9) -> dict:
    """What the classifier left for a head in curation.json: its scores and, if it named it, the name."""
    entry = {"scores": {"saxophone": 0.95, "woodwind": 0.97}, "presence": 0.9, "windows": 3}
    return {**entry, "name": {"head": head, "confidence": confidence}} if head else entry


def naming_payload(head: str | None = "saxophone", confidence: float = 0.9) -> dict:
    """A work whose Woodwinds stayed as a whole family track, with what the classifier heard in it."""
    payload = curation_payload(with_question=False)
    payload["units"][0] = as_leaf(payload["units"][0])
    payload["naming"] = {"model": "zapada-track-classifier-1.npz",
                         "tracks": {"other/woodwind": naming_entry(head, confidence)}}
    return payload


def suggestion_of(payload: dict):
    attach_suggestions(payload["units"], payload["naming"])
    return build_curated_tracks(payload).unit("other/woodwind")


def test_a_family_track_gets_the_suggestion_in_the_curation():
    unit = suggestion_of(naming_payload("saxophone", 0.9))
    assert unit.suggestion.head == "saxophone"
    assert unit.suggestion.confidence == pytest.approx(0.9)


def test_the_scores_belong_to_the_mega_part_of_the_curation():
    assert "naming" in recuration.MEGA_FIELDS


def stored_nodes(units: list[dict]) -> list[dict]:
    return [node for unit in units for node in (unit, *stored_nodes(unit.get("children", [])))]


def test_only_whole_tracks_are_offered_a_name():
    """The leaves of the tree are: the organ and the trumpet inside Woodwinds; Woodwinds has members (it is offered
    the split instead) and the accordion is a doubt (it is asked its question)."""
    payload = curation_payload(with_question=True)
    payload["naming"] = {"model": "zapada-track-classifier-1.npz", "tracks": {
        key: naming_entry("saxophone")
        for key in ("other/woodwind", "other/organ", "other/accordion", "other/clarinet", "other/saxophone")}}
    attach_suggestions(payload["units"], payload["naming"])
    suggested = {node["key"] for node in stored_nodes(payload["units"]) if "suggestion" in node}
    assert suggested == {"other/organ", "other/clarinet"}  # the saxophone is only told its own name


def test_winds_that_do_not_tell_brass_from_woodwind_apart_are_one_track_the_classifier_may_name():
    """Rule 6: Winds whose children do not explain it stays one track (a leaf of the tree); it is offered the
    instrument the classifier heard. Told apart, Winds is no track and its suggestion is never read."""
    payload = curation_payload(with_question=False)
    winds = {**payload["units"][0], "key": "other/wind", "head": "wind", "name": "Winds",
             "subdivision": {"family": "Winds", "explained": 0.2, "shares": {}}}
    payload["units"][0] = winds
    payload["heads"].append({"key": "other/wind", "head": "wind", "stem": "other", "level_db": -8.0,
                             "input_db": -25.9, "file": "heads/other/wind.flac"})
    payload["naming"] = {"model": "zapada-track-classifier-1.npz", "tracks": {"other/wind": naming_entry("saxophone")}}
    attach_suggestions(payload["units"], payload["naming"])
    unit = build_curated_tracks(payload).unit("other/wind")
    assert unit is not None and not unit.children and unit.suggestion.head == "saxophone"
    winds["subdivision"]["explained"] = 0.95
    assert build_curated_tracks(payload).unit("other/wind") is None


def test_a_naming_of_an_older_build_suggests_nothing():
    payload = naming_payload()
    payload["naming"] = {"model": "mn10_as.pt", "tracks": {"other/woodwind": {"scores": {"saxophone": 0.9},
                                                                             "windows": 3}}}
    attach_suggestions(payload["units"], payload["naming"])
    assert "suggestion" not in payload["units"][0]


def test_a_new_curation_replaces_the_suggestions():
    payload = naming_payload("saxophone", 0.9)
    attach_suggestions(payload["units"], payload["naming"])
    assert "suggestion" in payload["units"][0]
    payload["naming"]["tracks"]["other/woodwind"] = naming_entry(None)
    attach_suggestions(payload["units"], payload["naming"])
    assert "suggestion" not in payload["units"][0]


def test_the_suggestion_is_a_question_until_answered_or_declined(tmp_path):
    payload = naming_payload("saxophone", 0.9)
    attach_suggestions(payload["units"], payload["naming"])
    path = write_curation_file(tmp_path, payload)
    curated = read_curated_tracks(path)
    unit = curated.unit("other/woodwind")
    assert unit.suggestion.head == "saxophone" and unit in curated.questions() and not unit.is_confirmed

    record_curation_decision(path, "other/woodwind", "decline")
    declined = read_curated_tracks(path).unit("other/woodwind")
    assert declined.suggestion is None and declined not in read_curated_tracks(path).questions()
    assert declined.name == "Woodwinds"
    assert json.loads(path.read_text(encoding="utf-8"))["user_decisions"][-1]["action"] == "decline"


def test_answering_yes_names_the_track_and_picks_the_instrument(tmp_path):
    payload = naming_payload("saxophone", 0.9)
    attach_suggestions(payload["units"], payload["naming"])
    path = write_curation_file(tmp_path, payload)
    record_curation_decision(path, "other/woodwind", "answer", "Saxophone", instrument_for_choice("Saxophone"))
    unit = read_curated_tracks(path).unit("other/woodwind")
    assert (unit.name, unit.instrument, unit.suggestion, unit.is_confirmed) == ("Saxophone", "alto-sax", None, True)


def test_the_choice_resolves_to_catalog_entries():
    assert instrument_for_choice("Saxophone") == "alto-sax"
    assert instrument_for_choice("Trumpet") == "trumpet-bb"
    assert instrument_for_choice("Bandoneon") == "bandoneon"
    assert instrument_for_choice("Nothing") is None


def test_the_candidates_to_choose_another_are_the_instruments_of_the_family():
    assert {"flute", "clarinet", "saxophone", "trumpet"} <= set(family_candidates("wind", "saxophone"))
    assert "violin" not in family_candidates("wind")
    assert "wind" not in family_candidates("wind")


def test_the_candidates_of_an_instrument_are_those_of_the_family_it_shares_with_the_suggestion():
    assert family_candidates("clarinet", "saxophone") == ("flute", "clarinet", "oboe", "bassoon", "saxophone")
    assert {"trumpet", "flute"} <= set(family_candidates("clarinet", "trumpet"))  # both winds
    assert set(family_candidates("synth", "organ")) == {"piano", "digital-piano", "organ", "harpsichord", "synth"}


def test_without_a_shared_family_the_candidates_are_both_heads():
    assert family_candidates("accordion", "harmonica") == ("harmonica", "accordion")
    assert family_candidates("organ", "woodwind") == ("organ",)
