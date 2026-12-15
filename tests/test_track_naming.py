"""The rule that suggests a name for a family track from what EfficientAT hears (fake scores), the scores measured
from probabilities and the curation file round trip: re-curation derives the suggestion, a decision hides it."""
from __future__ import annotations

import json

import numpy as np
import pytest
from curated_work import curation_payload

from zapada.separation import recuration, track_naming
from zapada.separation.curated_tracks import (
    build_curated_tracks,
    instrument_for_choice,
    read_curated_tracks,
    record_curation_decision,
)
from zapada.separation.track_naming import (
    LABELS,
    SUGGESTION_MIN_CONFIDENCE,
    attach_suggestions,
    family_candidates,
    label_scores,
    select_windows,
    suggest_name,
)


def scores_with(**values: float) -> dict[str, float]:
    rest = (1.0 - sum(values.values())) / (len(LABELS) - len(values))
    return {label: values.get(label, rest) for label in LABELS}


def test_a_sure_instrument_of_the_family_is_suggested():
    suggestion = suggest_name("woodwind", scores_with(saxophone=0.9))
    assert suggestion is not None and suggestion.head == "saxophone"
    assert suggestion.confidence == pytest.approx(0.9)


def test_the_family_may_be_a_branch_above_the_instrument():
    assert suggest_name("wind", scores_with(trumpet=0.85)).head == "trumpet"
    assert suggest_name("brass", scores_with(trumpet=0.85)).head == "trumpet"
    assert suggest_name("bowed_strings", scores_with(cello=0.85)).head == "cello"


def test_below_the_threshold_nothing_is_suggested():
    assert suggest_name("woodwind", scores_with(saxophone=SUGGESTION_MIN_CONFIDENCE - 0.01)) is None
    assert suggest_name("woodwind", scores_with(saxophone=SUGGESTION_MIN_CONFIDENCE)) is not None


def test_an_instrument_outside_the_family_is_not_suggested():
    assert suggest_name("woodwind", scores_with(violin=0.95)) is None
    assert suggest_name("brass", scores_with(saxophone=0.95)) is None


def test_a_label_that_never_names_a_track_is_not_suggested():
    assert suggest_name("wind", scores_with(voice=0.95)) is None
    assert suggest_name("strings", scores_with(guitar=0.95)) is None


def test_without_scores_nothing_is_suggested():
    assert suggest_name("wind", {}) is None


def test_the_labels_are_the_29_of_the_measurement():
    assert len(LABELS) == 29
    classes = [index for _, indices in LABELS.values() for index in indices]
    assert len(classes) == len(set(classes))


def test_scores_are_the_normalized_share_of_each_label():
    probabilities = np.zeros((2, 527))
    probabilities[:, 197] = [0.9, 0.6]
    probabilities[:, 196] = [0.1, 0.2]
    scores = label_scores(probabilities)
    assert scores["saxophone"] == pytest.approx((0.9 + 0.75) / 2, abs=1e-3)
    assert scores["flute"] == pytest.approx((0.1 + 0.25) / 2, abs=1e-3)
    assert sum(scores.values()) == pytest.approx(1.0, abs=2e-3)


def test_only_the_windows_that_sound_are_read():
    rate, window = track_naming.SAMPLE_RATE, track_naming.SAMPLE_RATE * track_naming.WINDOW_SECONDS
    loud = np.full(window, 0.1, dtype=np.float32)
    quiet = np.full(window, 0.0001, dtype=np.float32)
    signal = np.concatenate([loud, quiet, loud, np.zeros(window, dtype=np.float32)])
    assert select_windows(signal).shape == (2, window)
    assert select_windows(np.zeros(rate, dtype=np.float32)).shape[0] == 0
    assert select_windows(loud[:rate]).shape == (1, window)


def write_curation_file(directory, payload: dict):
    path = directory / "curation.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def naming_payload(**scores: float) -> dict:
    """A work whose Winds stayed as a whole family track, with what EfficientAT heard in it."""
    payload = curation_payload(with_question=False)
    payload["units"][0] = {"kind": "track", "track": {**payload["units"][0]["track"]}}
    payload["naming"] = {"model": "fake.pt", "tracks": {"other/wind": {"scores": scores_with(**scores), "windows": 3}}}
    return payload


def suggestion_of(payload: dict):
    attach_suggestions(payload["units"], payload["naming"])
    return build_curated_tracks(payload).unit("other/wind")


def test_a_family_track_gets_the_suggestion_in_the_curation():
    unit = suggestion_of(naming_payload(saxophone=0.9))
    assert unit.suggestion.head == "saxophone"
    assert unit.suggestion.confidence == pytest.approx(0.9)


def test_the_scores_belong_to_the_mega_part_of_the_curation():
    assert "naming" in recuration.MEGA_FIELDS


def test_only_whole_family_tracks_are_offered_a_name():
    payload = curation_payload(with_question=False)
    payload["naming"] = {"model": "fake.pt", "tracks": {
        key: {"scores": scores_with(saxophone=0.95), "windows": 1} for key in ("other/wind", "other/organ")}}
    attach_suggestions(payload["units"], payload["naming"])
    assert all("suggestion" not in unit["track"] for unit in payload["units"])
    assert all("suggestion" not in child for unit in payload["units"] for child in unit.get("children", ()))


def test_a_new_curation_replaces_the_suggestions():
    payload = naming_payload(saxophone=0.9)
    attach_suggestions(payload["units"], payload["naming"])
    assert "suggestion" in payload["units"][0]["track"]
    payload["naming"]["tracks"]["other/wind"]["scores"] = scores_with(saxophone=0.3)
    attach_suggestions(payload["units"], payload["naming"])
    assert "suggestion" not in payload["units"][0]["track"]


def test_the_suggestion_is_a_question_until_answered_or_declined(tmp_path):
    payload = naming_payload(saxophone=0.9)
    attach_suggestions(payload["units"], payload["naming"])
    path = write_curation_file(tmp_path, payload)
    curated = read_curated_tracks(path)
    unit = curated.unit("other/wind")
    assert unit.suggestion.head == "saxophone" and unit in curated.questions() and not unit.is_confirmed

    record_curation_decision(path, "other/wind", "decline")
    declined = read_curated_tracks(path).unit("other/wind")
    assert declined.suggestion is None and declined not in read_curated_tracks(path).questions()
    assert declined.name == "Winds"
    assert json.loads(path.read_text(encoding="utf-8"))["user_decisions"][-1]["action"] == "decline"


def test_answering_yes_names_the_track_and_picks_the_instrument(tmp_path):
    payload = naming_payload(saxophone=0.9)
    attach_suggestions(payload["units"], payload["naming"])
    path = write_curation_file(tmp_path, payload)
    record_curation_decision(path, "other/wind", "answer", "Saxophone", instrument_for_choice("Saxophone"))
    unit = read_curated_tracks(path).unit("other/wind")
    assert (unit.name, unit.instrument, unit.suggestion, unit.is_confirmed) == ("Saxophone", "alto-sax", None, True)


def test_the_choice_resolves_to_catalog_entries():
    assert instrument_for_choice("Saxophone") == "alto-sax"
    assert instrument_for_choice("Trumpet") == "trumpet-bb"
    assert instrument_for_choice("Bandoneon") == "bandoneon"
    assert instrument_for_choice("Nothing") is None


def test_the_candidates_to_choose_another_are_the_instruments_of_the_family():
    assert {"flute", "clarinet", "saxophone", "trumpet"} <= set(family_candidates("wind"))
    assert "violin" not in family_candidates("wind")
    assert "wind" not in family_candidates("wind")
