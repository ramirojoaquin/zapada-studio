"""The question "what is this track?" of a first-pass track the classifier hears as an instrument of another family
than its name (a piano track that sounds like a bandoneon), its answer and what the answer changes."""
from curated_work import stem_curation_part
from test_stem_naming import make_track

from zapada.audio.track_tree import NameKind, build_track_tree
from zapada.separation import stem_naming
from zapada.separation.curated_tracks import build_curated_tracks
from zapada.separation.stem_curation import QUESTION_STEM_HEARD_KIND
from zapada.separation.stems import StemEntry, StemsManifest
from zapada.works.parts import heard_instrument

LEVELS = {"vocals": -8.0, "drums": -9.0, "bass": -10.0, "guitar": -12.0, "piano": -11.0}


def payload_with(naming_tracks: dict, decisions: list | None = None) -> dict:
    part = stem_curation_part(LEVELS)
    part["mix"]["naming"] = {"model": "fake", "tracks": naming_tracks}
    return {"version": 5, "user_decisions": decisions or [], **part}


def piano_heard_as_bandoneon() -> dict:
    return {"mix/piano": stem_naming.judge_stem(
        "piano", make_track({"accordion": 0.8, "keys": 0.2}, name="accordion", confidence=0.8))}


def test_a_piano_track_heard_as_a_bandoneon_asks_what_it_is():
    curated = build_curated_tracks(payload_with(piano_heard_as_bandoneon()))
    (unit,) = curated.stem_questions
    assert unit.key == "mix/piano" and unit.is_doubtful and unit in curated.questions()
    assert unit.question.kind == QUESTION_STEM_HEARD_KIND and unit.question.mixed_with == ("accordion",)
    assert unit.candidates[0] == "Piano"
    assert {"Bandoneon", "Button accordion", "Concertina"} <= set(unit.candidates)
    assert len(unit.candidates) == len(set(unit.candidates))


def test_a_track_that_agrees_or_is_only_refined_asks_nothing():
    agrees = {"mix/piano": stem_naming.judge_stem("piano", make_track({"keys": 0.54, "piano": 0.31}))}
    refined = {"mix/bass": stem_naming.judge_stem(
        "bass", make_track({"double-bass": 0.64}, name="double-bass", confidence=0.64))}
    assert build_curated_tracks(payload_with({**agrees, **refined})).stem_questions == ()
    assert build_curated_tracks(stem_curation_part(LEVELS) | {"user_decisions": []}).stem_questions == ()


def test_the_answer_closes_the_question_and_sets_the_instrument_of_the_track():
    decision = {"key": "mix/piano", "action": "answer", "choice": "Bandoneon", "instrument": "bandoneon", "at": "x"}
    payload = payload_with(piano_heard_as_bandoneon(), [decision])
    curated = build_curated_tracks(payload)
    assert curated.stem_questions == ()
    answer = curated.stems.stem_answers["piano"]
    assert (answer.choice, answer.instrument) == ("Bandoneon", "bandoneon")
    assert heard_instrument(curated.stems, "piano") == "bandoneon"
    manifest = StemsManifest(44100, [StemEntry(name, f"{name}.flac", "fake", -20.0) for name in LEVELS])
    (piano,) = [node for node in build_track_tree(manifest, curated=curated) if node.id == "piano"]
    assert piano.name.kind == NameKind.CATALOG and piano.name.key == "bandoneon"


def test_a_discarded_track_asks_nothing():
    payload = payload_with(piano_heard_as_bandoneon())
    payload["mix"]["discarded"] = [{"key": "mix/piano", "head": "piano", "stem": "mix", "kind": "empty",
                                    "level_db": -50.0, "reason": "quiet"}]
    assert build_curated_tracks(payload).stem_questions == ()
