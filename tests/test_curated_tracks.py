"""Curated Others tracks for the mixer: reading curation.json, user decisions and what the mixer needs
(parents, folds, suggested subdivision)."""
from __future__ import annotations

import json
from datetime import datetime

import pytest
from curated_work import curation_payload, read_decisions, write_curation

from zapada.errors import CodedError
from zapada.separation.curated_tracks import (
    REMOVED_KIND,
    build_curated_tracks,
    instrument_for_name,
    read_curated_tracks,
    record_curation_decision,
)
from zapada.separation.curation import DoubtQuestion
from zapada.works.work import WorkPaths


@pytest.fixture
def paths(tmp_path) -> WorkPaths:
    paths = WorkPaths(tmp_path / "obra")
    paths.stems_dir.mkdir(parents=True)
    write_curation(paths, seconds=0.5)
    return paths


def test_band_units_hang_from_other_and_the_wind_family_holds_its_children(paths):
    tracks = read_curated_tracks(paths.curation_file)
    assert [unit.key for unit in tracks.units] == ["other/wind", "other/organ", "other/accordion"]
    wind = tracks.unit("other/wind")
    assert [child.key for child in wind.children] == ["other/trumpet", "other/saxophone"]
    assert all(child.parent == "other/wind" for child in wind.children)
    assert wind.parent == "other"
    mix = tracks.mix()
    assert mix.parents == {"other/wind": "other", "other/trumpet": "other/wind", "other/saxophone": "other/wind",
                           "other/organ": "other", "other/accordion": "other"}
    assert mix.folds == {"other/electric-guitar": "guitar"}
    assert tracks.source_files()["other/saxophone"] == "heads/other/saxophone.flac"


def test_the_suggested_instrument_comes_from_the_unit():
    tracks = build_curated_tracks(curation_payload())
    assert tracks.unit("other/trumpet").instrument == "trumpet-bb"
    assert tracks.unit("other/saxophone").instrument == "alto-sax"
    assert "tenor-sax" in tracks.unit("other/saxophone").instruments
    assert tracks.unit("other/organ").instruments == ("organ",)
    assert instrument_for_name("Bandoneón") == "bandoneon" and instrument_for_name("Nada") is None


def lone_wind_payload(head: str = "wind", levels: dict[str, float] | None = None) -> dict:
    """The Winds of a funk work: the family head stays as a single track and the specific ones are discarded as
    too quiet (the sax at -15.08 dB, just under the minimum of -15)."""
    payload = curation_payload(with_question=False)
    levels = {"saxophone": -15.08, "oboe": -17.85, "bassoon": -25.69, "trumpet": -65.88, "brass": -51.01,
              "harmonica": -17.93} if levels is None else levels
    payload["units"] = [{"kind": "track", "track": {**payload["units"][0]["track"], "key": f"other/{head}",
                                                     "head": head, "level_db": -13.25}}]
    payload["folds"] = []
    payload["heads"] = [{"key": f"other/{other}", "head": other, "stem": "other", "level_db": level, "input_db": -31.24,
                         "file": f"heads/other/{other}.flac"} for other, level in {head: -13.25, **levels}.items()]
    return payload


def test_a_lone_wind_family_takes_the_sheets_of_its_loudest_specific_head():
    """Without a profile of its own it went to the polyphonic roll; now it is the sax, monophonic. The harmonica is not
    a wind of the
    taxonomy and the brass family is not a specific head: neither of the 2 counts."""
    wind = build_curated_tracks(lone_wind_payload()).unit("other/wind")
    assert wind.instrument == "alto-sax" and wind.instruments == ("alto-sax", "tenor-sax", "soprano-sax",
                                                                  "baritone-sax")
    brass_lead = lone_wind_payload(levels={"saxophone": -30.0, "trumpet": -16.0, "harmonica": -5.0, "brass": -2.0})
    assert build_curated_tracks(brass_lead).unit("other/wind").instrument == "trumpet-bb"
    woodwind = lone_wind_payload("woodwind", {"oboe": -17.0, "trumpet": -10.0})
    assert build_curated_tracks(woodwind).unit("other/woodwind").instrument == "oboe"


def test_a_wind_section_with_children_and_a_wind_without_measured_heads_stay_without_sheet():
    """The Winds of a band work are a family with children (trumpet and sax): a section, still without a profile (the
    roll). Without measured specific heads there is nothing to take a profile from either. Strings are not in the
    rule."""
    assert build_curated_tracks(curation_payload()).unit("other/wind").instrument is None
    assert build_curated_tracks(lone_wind_payload(levels={"harmonica": -14.0})).unit("other/wind").instrument is None
    strings = lone_wind_payload("bowed_strings", {"violin": -16.0, "cello": -20.0})
    assert build_curated_tracks(strings).unit("other/bowed_strings").instrument is None


def test_every_processed_head_is_in_a_list(paths):
    """no head disappears (units, folds or discarded)."""
    tracks = read_curated_tracks(paths.curation_file)
    shown = {unit.key for unit in tracks.all_units()} | {head.key for fold in tracks.folds for head in fold.heads}
    shown |= {item.key for item in tracks.discarded}
    payload = curation_payload()
    expected = {unit["track"]["key"] for unit in payload["units"]}
    expected |= {child["key"] for unit in payload["units"] for child in unit.get("children", [])}
    expected |= {item["key"] for item in payload["discarded"]} | {"other/electric-guitar"}
    assert shown == expected


def test_only_discarded_heads_with_saved_audio_can_be_recovered(paths):
    tracks = read_curated_tracks(paths.curation_file)
    recoverable = {item.key: item.is_recoverable for item in tracks.discarded}
    assert recoverable == {"other/viola": True, "other/bells": False, "other/harmonica": True, "other/keys": True}
    with pytest.raises(ValueError):
        record_curation_decision(paths.curation_file, "other/bells", "recover")


def test_recovering_the_viola_of_the_tango_work_brings_it_back_doubtful(paths):
    """The viola stays discarded without changing thresholds and is recovered from the tracks view."""
    before = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    record_curation_decision(paths.curation_file, "other/viola", "recover", at=datetime(2026, 12, 3, 10, 0))
    tracks = read_curated_tracks(paths.curation_file)
    viola = tracks.unit("other/viola")
    assert viola is not None and viola.parent == "other" and viola.is_recovered
    assert viola.file == "heads/other/viola.flac"
    assert viola.is_doubtful and viola.candidates == ("Viola", "Violín")
    assert viola.question == DoubtQuestion("ambiguous-head", "viola")
    assert "other/viola" not in {item.key for item in tracks.discarded}
    after = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    assert after["thresholds"] == before["thresholds"] and after["discarded"] == before["discarded"]
    assert after["user_decisions"] == [{"key": "other/viola", "action": "recover", "at": "2026-12-03T10:00:00"}]


def test_a_recovered_head_that_is_not_ambiguous_comes_back_confirmed(paths):
    record_curation_decision(paths.curation_file, "other/keys", "recover")
    keys = read_curated_tracks(paths.curation_file).unit("other/keys")
    assert keys.name == "Teclados" and keys.is_confirmed and not keys.is_doubtful


def test_removing_a_unit_sends_it_to_discarded_and_recovering_it_undoes_that(paths):
    record_curation_decision(paths.curation_file, "other/saxophone", "remove")
    tracks = read_curated_tracks(paths.curation_file)
    assert [child.key for child in tracks.unit("other/wind").children] == ["other/trumpet"]
    removed = next(item for item in tracks.discarded if item.key == "other/saxophone")
    assert removed.kind == REMOVED_KIND and removed.is_recoverable
    assert "other/saxophone" not in tracks.mix().parents
    record_curation_decision(paths.curation_file, "other/saxophone", "recover")
    assert read_curated_tracks(paths.curation_file).unit("other/saxophone").parent == "other/wind"
    assert read_decisions(paths.root) == [read_decisions(paths.root)[0]]
    assert read_decisions(paths.root)[0]["action"] == "recover"


def test_removing_a_family_removes_its_children_too(paths):
    record_curation_decision(paths.curation_file, "other/wind", "remove")
    tracks = read_curated_tracks(paths.curation_file)
    assert tracks.unit("other/wind") is None and tracks.unit("other/trumpet") is None
    assert {"other/wind", "other/trumpet", "other/saxophone"} <= {item.key for item in tracks.discarded}


def test_answering_a_doubtful_unit_names_it_and_confirms_it(paths):
    tracks = read_curated_tracks(paths.curation_file)
    assert [unit.key for unit in tracks.questions()] == ["other/accordion"]
    record_curation_decision(paths.curation_file, "other/accordion", "answer", choice="Bandoneón",
                             instrument="bandoneon")
    accordion = read_curated_tracks(paths.curation_file).unit("other/accordion")
    assert accordion.name == "Bandoneón" and accordion.instrument == "bandoneon"
    assert not accordion.is_doubtful and accordion.is_confirmed and accordion.question is None
    record_curation_decision(paths.curation_file, "other/accordion", "answer", choice="Concertina", instrument=None)
    assert read_curated_tracks(paths.curation_file).unit("other/accordion").name == "Concertina"
    assert len(read_decisions(paths.root)) == 1
    with pytest.raises(ValueError):
        record_curation_decision(paths.curation_file, "other/accordion", "answer")


def test_confirming_a_unit_removes_its_notice(paths):
    assert not read_curated_tracks(paths.curation_file).unit("other/organ").is_confirmed
    record_curation_decision(paths.curation_file, "other/organ", "confirm")
    assert read_curated_tracks(paths.curation_file).unit("other/organ").is_confirmed


def test_unfolding_returns_the_head_to_other_and_folding_again_brings_it_back(paths):
    record_curation_decision(paths.curation_file, "other/electric-guitar", "unfold")
    tracks = read_curated_tracks(paths.curation_file)
    assert not tracks.fold_of("guitar").heads[0].is_folded
    assert tracks.mix().folds == {} and "other/electric-guitar" not in tracks.source_files()
    record_curation_decision(paths.curation_file, "other/electric-guitar", "fold")
    assert read_curated_tracks(paths.curation_file).mix().folds == {"other/electric-guitar": "guitar"}


def test_a_work_without_curation_has_no_curated_tracks(tmp_path):
    assert read_curated_tracks(tmp_path / "curation.json") is None


@pytest.mark.parametrize("content", [
    "not json",
    json.dumps({**curation_payload(), "version": 1}),
    json.dumps({key: value for key, value in curation_payload().items() if key != "folds"}),
    json.dumps({**curation_payload(), "user_decisions": [{"key": "other/organ", "action": "explode"}]}),
])
def test_an_unreadable_curation_is_an_explicit_error(tmp_path, content):
    path = tmp_path / "curation.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(CodedError) as error:
        read_curated_tracks(path)
    assert error.value.info.code == "curation-unreadable"


def test_an_unknown_action_is_a_programming_error(paths):
    with pytest.raises(ValueError):
        record_curation_decision(paths.curation_file, "other/organ", "explode")


def test_a_curation_json_with_the_spanish_sentence_is_migrated_to_question_data(paths):
    """A curation.json written before the question was saved as data (the sentence in Spanish) is read the same."""
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    legacy = "¿Es un bandoneón, un acordeón o una concertina? Suenan igual con voces de bandoneón."
    stored = [unit["track"] for unit in payload["units"] if unit["track"]["doubtful"]]
    assert stored[0]["question"] == {"type": "ambiguous-head", "head": "accordion", "mixed_with": []}
    for track in stored + payload["questions"]:
        track["question"] = legacy + " El mismo sonido lo detectaron cabezas de otras familias: Órgano, Teclados."
    paths.curation_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    accordion = read_curated_tracks(paths.curation_file).unit("other/accordion")
    assert accordion.question == DoubtQuestion("ambiguous-head", "accordion", ("organ", "keys"))


def test_an_unrecognized_stored_sentence_is_shown_as_it_was_stored(paths):
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    for track in [unit["track"] for unit in payload["units"] if unit["track"]["doubtful"]] + payload["questions"]:
        track["question"] = "¿Cuál es el sonido raro?"
    paths.curation_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    question = read_curated_tracks(paths.curation_file).unit("other/accordion").question
    assert question == DoubtQuestion("text", text="¿Cuál es el sonido raro?")
