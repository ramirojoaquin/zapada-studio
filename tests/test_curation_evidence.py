"""Tests of the classifier's evidence in the curation (zapada.separation.head_evidence and its use in
zapada.separation.curation): among heads that hold the same sound, the one the classifier hears names the unit, and no
unit is named after an instrument it does not hear. Generated bands and scores only."""
import numpy as np

from zapada.separation import curation as cs
from zapada.separation.head_evidence import HeadEvidence, distinct_support
from zapada.separation.track_classifier import CLASSES


def make_head(key, band, level_db=-5.0):
    stem, head = key.split("/")
    return cs.Head(key, head, stem, level_db, -20.0, band, None, 150.0, 50.0)


def make_band(seed, low, high, frames=120):
    rng = np.random.default_rng(seed)
    band = np.zeros((frames, cs.BAND_COUNT), dtype=np.float32)
    band[:, low:high] = rng.random((frames, high - low)) + 0.2
    return band


def make_track(scores, name=None, presence=1.0):
    track = {"scores": {label: float(scores.get(label, 0.0)) for label in CLASSES}, "presence": presence,
             "windows": 4}
    if name:
        track["name"] = {"head": name, "confidence": 0.8}
    return track


def make_evidence(tracks):
    return HeadEvidence.from_naming({"tracks": tracks})


def unit_names(result):
    return [unit["name"] for unit in result["units"]]


def discarded_kinds(result):
    return {entry["key"]: entry["kind"] for entry in result["discarded"]}


# ---------------------------------------------------------------- HeadEvidence

def test_from_naming_keeps_only_heads_that_sound_with_every_class():
    evidence = make_evidence({
        "other/flute": make_track({"flute": 0.4}, name="woodwind"),
        "other/quiet": make_track({"flute": 0.4}, presence=0.1),
        "other/old": {"scores": {"flute": 0.4}, "presence": 1.0, "windows": 4},
    })
    assert set(evidence.scores) == {"other/flute"}
    assert evidence.names == {"other/flute": "woodwind"}
    assert HeadEvidence.from_naming(None).scores == {}


def test_prefers_compares_only_the_classes_that_tell_the_heads_apart():
    scores = {label: 0.0 for label in CLASSES}
    scores.update({"wind": 0.6, "woodwind": 0.5, "flute": 0.3, "harmonica": 0.01})
    # The flute is also Woodwinds and Winds; the harmonica is only itself.
    assert distinct_support(scores, "flute", "harmonica") == 0.6
    assert distinct_support(scores, "harmonica", "flute") == 0.01
    assert distinct_support(scores, "flute", "oboe") == 0.3
    evidence = make_evidence({"other/harmonica": make_track(scores)})
    assert evidence.prefers(["other/harmonica"], "flute", "harmonica")
    assert not evidence.prefers(["other/harmonica"], "harmonica", "flute")
    assert not evidence.prefers(["other/unheard"], "flute", "harmonica")


def test_rejects_candidates_and_first_of_family():
    evidence = make_evidence({"other/harmonica": make_track({"wind": 0.6, "woodwind": 0.5, "flute": 0.3,
                                                             "oboe": 0.12, "harmonica": 0.001})})
    keys = ["other/harmonica"]
    assert evidence.rejects(keys, "harmonica")
    assert not evidence.rejects(keys, "flute")
    assert not evidence.rejects(keys, "woodwind")
    assert evidence.candidates(keys) == ["flute", "oboe"]
    assert evidence.top_family(keys) == "wind"
    assert evidence.is_first_of_family(keys, "flute", "woodwind")
    assert not evidence.is_first_of_family(keys, "oboe", "woodwind")
    assert not evidence.rejects(["other/unheard"], "harmonica")


def test_names_apart_and_names_as_use_only_the_confident_name():
    evidence = make_evidence({"other/saxophone": make_track({"bowed_strings": 0.7}, name="bowed_strings"),
                              "other/flute": make_track({"woodwind": 0.8, "flute": 0.3}, name="woodwind"),
                              "other/trumpet": make_track({"wind": 0.8}, name="wind"),
                              "other/oboe": make_track({"woodwind": 0.4})})
    assert evidence.names_apart("other/saxophone", ("saxophone", "woodwind"))
    assert not evidence.names_apart("other/flute", ("flute", "woodwind"))
    assert not evidence.names_apart("other/oboe", ("oboe", "woodwind"))
    assert evidence.names_as("other/flute", "flute")
    assert not evidence.names_as("other/trumpet", "trumpet")
    assert not evidence.names_as("other/oboe", "oboe")


# ---------------------------------------------------------------- curation with evidence

WIND_SCORES = {"wind": 0.6, "woodwind": 0.55, "flute": 0.3, "oboe": 0.05, "harmonica": 0.001}


def test_a_flute_is_no_leak_of_a_harmonica_head_that_sounds_like_a_flute():
    band = make_band(1, 0, 30)
    heads = {"other/harmonica": make_head("other/harmonica", band, level_db=-2.0),
             "other/flute": make_head("other/flute", band * 0.3, level_db=-8.0)}
    evidence = make_evidence({"other/harmonica": make_track(WIND_SCORES),
                              "other/flute": make_track({**WIND_SCORES, "flute": 0.4}, name="woodwind")})
    before = cs.curate(heads, cs.Thresholds())
    assert discarded_kinds(before)["other/flute"] == "leak"
    after = cs.curate(heads, cs.Thresholds(), evidence=evidence)
    assert "other/flute" not in discarded_kinds(after)
    assert unit_names(after) == ["Flute"]


def test_a_head_the_classifier_rejects_is_asked_at_its_family_level_with_its_candidates():
    heads = {"other/oboe": make_head("other/oboe", make_band(2, 0, 30), level_db=-4.0)}
    evidence = make_evidence({"other/oboe": make_track({"wind": 0.6, "woodwind": 0.55, "flute": 0.3,
                                                        "clarinet": 0.15, "oboe": 0.001})})
    assert unit_names(cs.curate(heads, cs.Thresholds())) == ["Oboe or English horn (doubtful)"]
    (unit,) = cs.curate(heads, cs.Thresholds(), evidence=evidence)["units"]
    assert unit["name"] == "Woodwinds (doubtful)" and unit["head"] == "woodwind"
    assert unit["candidates"] == ["Woodwinds", "Flute", "Clarinet"]
    assert "Oboe" not in unit["candidates"]


def test_a_harmonica_the_classifier_rejects_never_names_the_unit():
    heads = {"other/harmonica": make_head("other/harmonica", make_band(3, 0, 30), level_db=-4.0)}
    evidence = make_evidence({"other/harmonica": make_track(WIND_SCORES)})
    (unit,) = cs.curate(heads, cs.Thresholds(), evidence=evidence)["units"]
    assert unit["head"] == "wind" and unit["name"] == "Winds (doubtful)"
    assert unit["candidates"] == ["Winds", "Flute"]


def test_an_accordion_heard_in_a_keyboards_head_is_not_lost_to_a_keyboard_child():
    shared = make_band(4, 0, 30)
    heads = {"other/keys": make_head("other/keys", shared, level_db=-6.0),
             "other/accordion": make_head("other/accordion", shared * 0.9, level_db=-6.5),
             "other/harpsichord": make_head("other/harpsichord", make_band(5, 25, 40), level_db=-8.0)}
    scores = {"keys": 0.12, "accordion": 0.14, "harpsichord": 0.001, "piano": 0.01}
    evidence = make_evidence({key: make_track(scores) for key in heads})
    before = cs.curate(heads, cs.Thresholds())
    assert "Accordion or bandoneon (doubtful)" not in unit_names(before)
    after = cs.curate(heads, cs.Thresholds(), evidence=evidence)
    assert "Accordion or bandoneon (doubtful)" in unit_names(after)
    assert not any("Harpsichord" in name for name in unit_names(after))


def test_a_family_keeps_its_name_when_its_only_child_is_not_its_first_instrument():
    family_band = make_band(6, 0, 40)
    heads = {"other/woodwind": make_head("other/woodwind", family_band, level_db=-3.0),
             "other/oboe": make_head("other/oboe", make_band(7, 0, 12), level_db=-9.0)}
    evidence = make_evidence({"other/woodwind": make_track({"woodwind": 0.6, "flute": 0.4, "oboe": 0.1}),
                              "other/oboe": make_track({"woodwind": 0.6, "flute": 0.2, "oboe": 0.3})})
    assert unit_names(cs.curate(heads, cs.Thresholds())) == ["Oboe or English horn (doubtful)"]
    after = cs.curate(heads, cs.Thresholds(), evidence=evidence)
    assert unit_names(after) == ["Woodwinds"]
    assert discarded_kinds(after) == {"other/oboe": "redundant"}


def test_without_evidence_the_curation_is_unchanged():
    band = make_band(8, 0, 30)
    heads = {"other/harmonica": make_head("other/harmonica", band, level_db=-2.0),
             "other/flute": make_head("other/flute", band * 0.3, level_db=-8.0)}
    assert cs.curate(heads, cs.Thresholds()) == cs.curate(heads, cs.Thresholds(), evidence=make_evidence({}))


# ---------------------------------------------------------------- a head the classifier does not hear

# Scores measured on a real work whose bandoneon sat in the Keyboards head next to the Accordion head: the classifier
# does not know the bandoneon, so it hears bowed strings and violin, and neither Keyboards nor Accordion.
BANDONEON_SCORES = {
    "other/keys": {"bowed_strings": 0.4142, "violin": 0.2545, "harmonica": 0.1026, "wind": 0.0596, "keys": 0.045,
                   "accordion": 0.0165},
    "other/accordion": {"bowed_strings": 0.3679, "violin": 0.2127, "harmonica": 0.0923, "wind": 0.0825,
                        "keys": 0.0426, "accordion": 0.0165, "organ": 0.0398},
    "other/harpsichord": {"harmonica": 0.1765, "bowed_strings": 0.1393, "violin": 0.0829, "wind": 0.0745},
}


def bandoneon_heads():
    shared = make_band(4, 0, 30)
    return {"other/keys": make_head("other/keys", shared, level_db=-6.0),
            "other/accordion": make_head("other/accordion", shared * 0.9, level_db=-6.5),
            "other/harpsichord": make_head("other/harpsichord", make_band(5, 25, 40), level_db=-8.0)}


def test_a_keyboards_head_that_hears_a_bandoneon_asks_instead_of_staying_keyboards():
    evidence = make_evidence({key: make_track(scores) for key, scores in BANDONEON_SCORES.items()})
    result = cs.curate(bandoneon_heads(), cs.Thresholds(), evidence=evidence)
    assert unit_names(result) == ["Accordion or bandoneon (doubtful)"]
    unit = result["units"][0]
    assert unit["head"] == "accordion"
    assert unit["question"]["type"] == "ambiguous-head"
    assert unit["candidates"][0] == "Bandoneon"
    assert not any("Keyboards" in name for name in unit_names(result))


def test_a_head_heard_as_neither_its_instrument_nor_its_family_asks_with_the_closest_instruments():
    heads = {"other/keys": make_head("other/keys", make_band(9, 0, 30), level_db=-6.0)}
    evidence = make_evidence({"other/keys": make_track(BANDONEON_SCORES["other/keys"])})
    assert unit_names(cs.curate(heads, cs.Thresholds())) == ["Keyboards"]
    result = cs.curate(heads, cs.Thresholds(), evidence=evidence)
    assert unit_names(result) == ["Keyboards (doubtful)"]
    unit = result["units"][0]
    assert unit["head"] == "keys"
    assert unit["question"]["type"] == "unheard-head"
    assert unit["candidates"][:3] == ["Keyboards", "Violin", "Harmonica"]
    assert cs.parse_question(unit["question"]) == cs.DoubtQuestion(cs.QUESTION_UNHEARD, "keys")


def test_a_head_heard_as_its_family_or_with_no_rival_is_not_doubtful():
    heads = {"other/keys": make_head("other/keys", make_band(9, 0, 30), level_db=-6.0)}
    for scores in ({"keys": 0.5, "piano": 0.3},
                   {"keys": 0.05, "bowed_strings": 0.12},
                   {"wind": 0.1, "cello": 0.088}):
        result = cs.curate(heads, cs.Thresholds(), evidence=make_evidence({"other/keys": make_track(scores)}))
        assert unit_names(result) == ["Keyboards"], scores
