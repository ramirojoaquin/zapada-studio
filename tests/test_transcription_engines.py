"""The notes engines of each profile: the candidates per family and their prior, the resource it takes in the queue
and the command with which each engine is run in its environment."""
import re
from pathlib import Path

import pytest

from zapada.instruments.catalog import load_catalog
from zapada.runtime import engines
from zapada.transcription.track_notes import (
    BASIC_PITCH,
    DRUM_HITS,
    ENGINE_CANDIDATES_BY_FAMILY,
    ENGINE_CANDIDATES_BY_INSTRUMENT,
    MONOPHONIC,
    PERCUSSION_HITS,
    POLYPHONIC,
    SWIFT_F0,
    TRANSKUN,
    YOURMT3,
    available_engines,
    build_arguments,
    engine_candidates,
    instrument_argument,
    transcription_engine,
    transcription_family,
    transcription_mode,
    transcription_resource,
)
from zapada.transcription.track_transcription import (
    PITCH_ENGINE_DIR,
    TRANSKUN_ENGINE_DIR,
    YOURMT3_ENGINE_DIR,
    EngineRequest,
    engine_command,
)
from zapada.works.pipeline import Resource


@pytest.mark.parametrize("instrument_id, family, engine", [
    ("bass-4-string", "bass", SWIFT_F0),
    ("fretless-bass", "bass", SWIFT_F0),
    ("tenor", "voice", SWIFT_F0),
    ("soprano", "voice", SWIFT_F0),
    ("choir", "voice", BASIC_PITCH),
    ("trumpet-bb", "brass", SWIFT_F0),
    ("tuba", "brass", SWIFT_F0),
    ("violin", "bowed", YOURMT3),
    ("viola", "bowed", YOURMT3),
    ("cello", "bowed", SWIFT_F0),
    ("double-bass", "bowed", SWIFT_F0),
    ("flute", "woodwind", BASIC_PITCH),
    ("alto-sax", "woodwind", SWIFT_F0),
    ("baritone-sax", "woodwind", SWIFT_F0),
    ("clarinet-bb", "woodwind", BASIC_PITCH),
    ("diatonic-harmonica", "harmonica", BASIC_PITCH),
    ("guitar", "guitar", BASIC_PITCH),
    ("guitar-7-string", "guitar", BASIC_PITCH),
    ("guitar-12-string", "guitar", BASIC_PITCH),
    ("ukulele", "fretted", BASIC_PITCH),
    ("mandolin", "fretted", BASIC_PITCH),
    ("harp", "keyboard", BASIC_PITCH),
    ("piano", "keyboard", BASIC_PITCH),
    ("timpani", "percussion", BASIC_PITCH),
    ("drum-kit", "percussion", DRUM_HITS),
    ("percussion", "percussion", PERCUSSION_HITS),
    ("congas", "percussion", None),
])
def test_each_sheet_gets_the_engine_of_its_family(instrument_id, family, engine):
    instrument = load_catalog().get(instrument_id)
    assert transcription_family(instrument) == family
    assert transcription_engine(instrument) == engine


def test_every_sheet_that_can_be_transcribed_has_an_engine_and_swift_f0_only_follows_one_voice():
    for instrument in load_catalog().instruments:
        engine = transcription_engine(instrument)
        assert (engine is None) == (transcription_mode(instrument) is None), instrument.id
        assert engine in (None, BASIC_PITCH, SWIFT_F0, TRANSKUN, YOURMT3, DRUM_HITS, PERCUSSION_HITS), instrument.id
        if engine == SWIFT_F0:
            assert transcription_mode(instrument) == MONOPHONIC, instrument.id


def test_the_table_only_names_known_engines_and_never_the_piano_model():
    named = {engine for table in (ENGINE_CANDIDATES_BY_FAMILY, ENGINE_CANDIDATES_BY_INSTRUMENT)
             for engines_ in table.values() for engine in engines_}
    assert named <= {BASIC_PITCH, SWIFT_F0, YOURMT3}


@pytest.mark.parametrize("instrument_id, candidates", [
    ("violin", (YOURMT3, SWIFT_F0, BASIC_PITCH)),
    ("cello", (SWIFT_F0, BASIC_PITCH)),
    ("alto-sax", (SWIFT_F0, BASIC_PITCH)),
    ("flute", (BASIC_PITCH, SWIFT_F0)),
    ("tenor", (SWIFT_F0, BASIC_PITCH)),
    ("choir", (BASIC_PITCH,)),
    ("guitar", (BASIC_PITCH,)),
    ("drum-kit", ()),
    ("congas", ()),
])
def test_each_sheet_runs_its_candidate_engines_with_the_prior_first(instrument_id, candidates):
    instrument = load_catalog().get(instrument_id)
    assert engine_candidates(instrument) == candidates
    if candidates:
        assert transcription_engine(instrument) == candidates[0]


def test_a_polyphonic_mode_leaves_swift_f0_out_of_the_candidates():
    assert engine_candidates(load_catalog().get("violin"), POLYPHONIC) == (YOURMT3, BASIC_PITCH)
    assert engine_candidates(load_catalog().get("tenor"), POLYPHONIC) == (BASIC_PITCH,)


def test_every_candidate_is_offered_in_the_engine_selector():
    for instrument in load_catalog().instruments:
        assert set(engine_candidates(instrument)) <= set(available_engines(instrument)), instrument.id


def test_no_sheet_with_pitch_goes_to_the_piano_model():
    """Transkun is a piano model: no sheet goes with it in transcribe-track (the piano uses it in piano-stem).
    On the separated guitar of a real work it covered 5 % of what sounds (docs/app.md)."""
    assert [instrument.id for instrument in load_catalog().instruments
            if transcription_engine(instrument) == TRANSKUN] == []


@pytest.mark.parametrize("instrument_id, resource", [
    ("guitar", Resource.CPU), ("bass-4-string", Resource.CPU), ("tenor", Resource.CPU), ("drum-kit", Resource.CPU),
    ("kazoo", Resource.CPU), ("violin", Resource.GPU), ("viola", Resource.GPU), ("cello", Resource.CPU),
    ("double-bass", Resource.CPU),
])
def test_a_track_job_takes_the_resource_of_its_engine(tmp_path, instrument_id, resource):
    arguments = build_arguments(tmp_path, "guitar", instrument_id)
    assert instrument_argument(arguments) == instrument_id
    assert transcription_resource(arguments) == resource


def test_arguments_without_an_instrument_run_on_the_cpu(tmp_path):
    assert instrument_argument(["transcribe-track", str(tmp_path), "--instrument"]) is None
    assert transcription_resource(["transcribe-track", str(tmp_path)]) == Resource.CPU


def test_swift_f0_runs_in_the_pitch_environment_with_the_range_and_the_curve(tmp_path):
    request = EngineRequest(SWIFT_F0, tmp_path / "voice.flac", tmp_path / "out.json", 48, 72, True)
    directory, command = engine_command(request)
    assert directory == PITCH_ENGINE_DIR
    assert command == [str(engines.ENGINES["pitch"].interpreter()), str(PITCH_ENGINE_DIR / "transcribe_pitch.py"),
                       str(tmp_path / "voice.flac"), str(tmp_path / "out.json"), "--engine", "swift-f0", "--curve",
                       "--low", "48", "--high", "72"]


def test_basic_pitch_without_a_range_gets_no_limits(tmp_path):
    _, command = engine_command(EngineRequest(BASIC_PITCH, tmp_path / "a.flac", tmp_path / "o.json", None, None, False))
    assert command[-2:] == ["--engine", "basic-pitch"]


def test_transkun_runs_in_its_own_environment(tmp_path):
    directory, command = engine_command(EngineRequest(TRANSKUN, Path("g.flac"), Path("o.json"), 40, 83, False))
    assert directory == TRANSKUN_ENGINE_DIR
    assert command == [str(engines.ENGINES["transkun"].interpreter()),
                       str(TRANSKUN_ENGINE_DIR / "transcribe_events.py"), "g.flac", "o.json"]


def test_yourmt3_runs_in_its_own_environment_without_range_or_options(tmp_path):
    directory, command = engine_command(EngineRequest(YOURMT3, Path("v.flac"), Path("o.json"), 55, 100, False, True))
    assert directory == YOURMT3_ENGINE_DIR
    assert command == [str(engines.ENGINES["yourmt3"].interpreter()),
                       str(YOURMT3_ENGINE_DIR / "transcribe_events.py"), "v.flac", "o.json"]


def test_only_the_bowed_strings_that_yourmt3_wins_on_go_with_it_and_the_cello_and_double_bass_keep_swift_f0():
    bowed = [instrument.id for instrument in load_catalog().instruments if transcription_family(instrument) == "bowed"]
    assert sorted(bowed) == ["cello", "double-bass", "viola", "violin"]
    assert [instrument_id for instrument_id in bowed
            if transcription_engine(load_catalog().get(instrument_id)) == YOURMT3] == ["violin", "viola"]
    assert transcription_engine(load_catalog().get("double-bass")) == SWIFT_F0
    assert transcription_engine(load_catalog().get("cello")) == SWIFT_F0


def test_the_engine_selector_offers_yourmt3_only_on_the_bowed_strings():
    for instrument in load_catalog().instruments:
        has_it = YOURMT3 in available_engines(instrument)
        assert has_it == (transcription_family(instrument) == "bowed"), instrument.id
    assert available_engines(load_catalog().get("violin")) == [SWIFT_F0, YOURMT3, BASIC_PITCH, TRANSKUN]


def test_the_ukulele_range_takes_the_low_string_of_its_linear_tuning():
    """A range that starts at C4 would drop the A3 and B3 of a low-G ukulele: the range of the sheet starts at
    the lowest string of all its tunings (docs/app.md, "Basic Pitch note coverage")."""
    ukulele = load_catalog().get("ukulele")
    assert ukulele.range_low == min(min(tuning.strings) for tuning in ukulele.tunings) == 55


class FakeNote:
    def __init__(self, pitch, onset, offset, is_drum=False):
        self.pitch, self.onset, self.offset, self.is_drum = pitch, onset, offset, is_drum


def test_yourmt3_events_follow_the_engine_contract(monkeypatch):
    monkeypatch.syspath_prepend(str(YOURMT3_ENGINE_DIR))
    from note_events import AMPLITUDE, MODEL_ID, find_events

    events = find_events([FakeNote(64, 2.0, 2.5), FakeNote(60, 1.0, 1.5), FakeNote(38, 1.0, 1.2, is_drum=True),
                          FakeNote(62, 3.0, 3.0)])
    assert events == [{"pitch": 60, "start": 1.0, "end": 1.5, "amplitude": AMPLITUDE},
                      {"pitch": 64, "start": 2.0, "end": 2.5, "amplitude": AMPLITUDE}]
    assert MODEL_ID == "yourmt3-moe-multi"


def test_the_yourmt3_weights_are_pinned_to_a_commit_and_a_sha256():
    from zapada.runtime.model_downloads import load_models

    weights = load_models()["yourmt3-moe-multi"].files[0]
    assert re.fullmatch(r"[0-9a-f]{64}", weights.sha256) and weights.size == 561544628
    assert re.search(r"/resolve/[0-9a-f]{40}/", weights.urls[0])
