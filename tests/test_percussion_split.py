"""Percussion split by DrumSep (zapada.transcription.percussion_outputs): which tracks stay, what each is called, its
hits, and a whole pass over a synthetic Latin mix: the tracks DrumSep would give, named, transcribed each on its own and
shown as tracks with their own audio.

The Latin mix is built in the test from 4 one-shots of the Versilian Community Sample Library (CC0-1.0,
`tests/fixtures/latin-one-shots`: a conga, a large shaker, claves and a cowbell, 0.4 s each)."""
from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest
import soundfile
from curated_work import stem_curation_part, write_stem_curation
from fixtures.fake_percussion_classifier import SpectrumClassifier
from work_factory import create_work

from zapada.audio.track_tree import AudioKind, GroupKind, build_track_tree, find_node, read_leaf_notes, read_work_tracks
from zapada.errors import CodedError
from zapada.formats import CURATION_VERSION, OUTDATED_FORMAT, PERCUSSION_TRACKS_VERSION
from zapada.instruments import percussion_sounds
from zapada.progress import ProgressReporter
from zapada.runtime.model_downloads import load_models, missing_model_files, model_files, models_directory
from zapada.separation.curated_tracks import build_curated_tracks
from zapada.separation.grouping import DEFAULT_GROUPING
from zapada.separation.percussion_tracks import (
    held_lanes,
    read_percussion_tracks,
    read_percussion_tracks_or_none,
    write_percussion_tracks,
)
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.transcription import (
    drum_hits,
    percussion_classifier,
    percussion_hits,
    percussion_outputs,
    track_transcription,
)
from zapada.transcription.percussion_outputs import (
    NAME_FLOOR,
    NEAR_EMPTY_BELOW_DB,
    assign_lanes,
    kept_outputs,
    lane_hits,
    lane_shares,
)
from zapada.transcription.track_notes import ORIGIN_PERCUSSION_TRACKS, read_tracks_manifest
from zapada.transcription.track_transcription import transcribe_track
from zapada.works.parts import PERCUSSION_INSTRUMENT, available_parts

RATE = 44100
ONE_SHOTS = Path(__file__).parent / "fixtures" / "latin-one-shots"
SECONDS = 16.0
TOLERANCE = 0.03


# ---------------------------------------------------------------- which tracks stay and their names

def test_a_track_near_empty_against_the_drums_goes_and_the_rest_stay_loudest_first():
    levels = {"kick": -20.0 - NEAR_EMPTY_BELOW_DB - 0.5, "snare": -27.0, "toms": -22.0, "hi_hat": -30.0,
              "ride": -20.0 - NEAR_EMPTY_BELOW_DB + 0.5, "crash": -90.0}
    assert kept_outputs(levels, -20.0) == ["toms", "snare", "hi_hat", "ride"]
    assert kept_outputs({}, -20.0) == []


def test_a_track_can_be_named_by_a_lane_with_enough_of_its_hits_never_by_an_unnamed_one():
    floor = int(NAME_FLOOR * 100)
    assert lane_shares({"hand-drums": 49, "kick-low-tom": 15, "percussion-1": 36}) == [
        ("hand-drums", 0.49), ("kick-low-tom", 0.15)]
    assert lane_shares({"percussion-1": 60, "cowbell-agogo": floor - 1, "snare": 100 - 60 - floor + 1}) == [
        ("snare", (100 - 60 - floor + 1) / 100)]
    assert lane_shares({"percussion-1": 50, "percussion-2": 50}) == [] and lane_shares({}) == []


def test_a_lane_names_the_track_where_it_weighs_most_and_one_track_only():
    lanes = assign_lanes({"toms": {"hand-drums": 80, "kick-low-tom": 20},
                          "kick": {"kick-low-tom": 60, "hand-drums": 40},
                          "hi_hat": {"shakers": 90, "percussion-1": 10}, "ride": {"shakers": 50, "percussion-1": 50},
                          "snare": {"percussion-1": 100}})
    assert lanes == {"toms": ("hand-drums",), "kick": ("kick-low-tom",), "hi_hat": ("shakers",), "ride": (),
                     "snare": ()}


def test_a_track_whose_first_lane_does_not_outweigh_its_second_is_named_after_both():
    lanes = assign_lanes({"snare": {"claves-wood-block": 41, "cowbell": 24, "guiro": 20, "shakers": 15}})
    assert lanes == {"snare": ("claves-wood-block", "cowbell")}
    lanes = assign_lanes({"snare": {"claves-wood-block": 41, "cowbell": 20, "percussion-1": 39}})
    assert lanes == {"snare": ("claves-wood-block",)}


def test_the_real_latin_work_names_its_snare_after_2_lanes_and_its_cymbals_after_none():
    """The hits per lane (percent) the classifier gave each kept DrumSep track of the real Latin work, the loudest
    first (docs/app.md, "Percussion split into tracks"); what no named lane holds is unnamed."""
    votes = {"toms": {"hand-drums": 49, "kick-low-tom": 15, "percussion-1": 15, "percussion-2": 10, "percussion-3": 11},
             "snare": {"percussion-1": 44, "cowbell-agogo": 17, "snare": 14, "claves-wood-block": 12,
                       "percussion-2": 13},
             "hi_hat": {"shakers": 50, "percussion-1": 15, "percussion-2": 14, "cowbell-agogo": 12, "percussion-3": 9},
             "crash": {"percussion-1": 38, "shakers": 27, "cowbell-agogo": 10, "hand-drums": 6, "percussion-2": 19},
             "ride": {"percussion-1": 45, "shakers": 27, "percussion-2": 13, "cowbell-agogo": 6, "percussion-3": 9}}
    lanes = assign_lanes(votes)
    assert lanes == {"toms": ("hand-drums",), "snare": ("cowbell-agogo", "snare"), "hi_hat": ("shakers",),
                     "crash": (), "ride": ()}
    tree = build_track_tree(split_manifest(votes), curated=percussion_curated(), percussion_tracks=lanes)
    names = [child.name.english for child in find_node(tree, "drums").children]
    assert names == ["Shakers or tambourine", "Cowbell or agogo and Snare", "Hand drums",
                     "Unidentified percussion 1", "Unidentified percussion 2"]


def test_a_single_unidentified_track_carries_no_number_and_its_notes_go_to_an_unnamed_lane():
    split = {"toms": ("hand-drums",), "ride": ()}
    assert held_lanes(split) == {"toms": ("hand-drums",), "ride": ("percussion-1",)}
    tree = build_track_tree(split_manifest(split), curated=percussion_curated(), percussion_tracks=split)
    ride = find_node(tree, "ride")
    assert ride.name.english == "Unidentified percussion" and ride.lanes == ("percussion-1",)


def split_manifest(tracks) -> StemsManifest:
    return StemsManifest(RATE, [StemEntry(name, f"{name}.flac", "test", -20.0) for name in ("drums", *tracks)],
                         split_sources=["drums"])


def percussion_curated():
    return build_curated_tracks({"version": CURATION_VERSION, "user_decisions": [],
                                 **stem_curation_part({"drums": 0.0}, (), "percussion")}, DEFAULT_GROUPING)


# ---------------------------------------------------------------- percussion.json

def test_the_tracks_of_split_percussion_round_trip_and_a_broken_or_older_file_is_an_error(tmp_path):
    path = tmp_path / "percussion.json"
    split = {"toms": ("hand-drums",), "snare": ("cowbell-agogo", "snare"), "ride": ()}
    write_percussion_tracks(path, split)
    assert read_percussion_tracks(path) == split
    payload = json.loads(path.read_text(encoding="utf-8"))
    for broken in ([{"track": "cowbell", "lanes": []}], [{"track": "toms", "lanes": ["not-a-lane"]}],
                   [{"track": "toms", "lanes": ["congas", "bongos", "shakers"]}], {"toms": "congas"}):
        path.write_text(json.dumps({**payload, "tracks": broken}), encoding="utf-8")
        with pytest.raises(CodedError) as caught:
            read_percussion_tracks(path)
        assert caught.value.info.code == "stems-unreadable"
        assert read_percussion_tracks_or_none(path) is None
    path.write_text(json.dumps({**payload, "version": PERCUSSION_TRACKS_VERSION + 1}), encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        read_percussion_tracks(path)
    assert caught.value.info.code == OUTDATED_FORMAT


def test_each_lane_has_the_notes_of_its_drums_and_they_say_the_lane_back():
    for lane in ("congas", "bongos", "hand-drums", "shakers", "percussion-3", "snare", "toms"):
        notes = percussion_sounds.lane_notes(lane)
        assert notes and {percussion_sounds.lane_of_note(note).id for note in notes} == {lane}
    assert len(percussion_sounds.lane_notes("bongos")) == 2
    with pytest.raises(KeyError):
        percussion_sounds.lane_notes("didgeridoo")


def test_the_hits_of_a_lane_with_two_drums_go_to_each_drum_by_pitch():
    high, low = decaying(520, 0.3), decaying(260, 0.3)
    starts = [0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
    signal = place({0: (high, starts[0::2]), 1: (low, starts[1::2])}, 4.0)
    hits = lane_hits(signal, RATE, "bongos", np.array(starts), np.full(len(starts), -12.0))
    high_note, low_note = percussion_sounds.lane_notes("bongos")
    assert [hit.gm_note for hit in hits] == [high_note, low_note] * 3


# ---------------------------------------------------------------- the floor of the onsets

def test_a_near_empty_track_invents_no_hits_with_the_floor_of_the_drums():
    """The echo of a loud conga, 34 dB down: measured only against itself it is full of hits; with the floor of the
    drums it has none."""
    conga = one_shot("conga")
    starts = list(np.arange(0.5, 7.5, 0.25))
    drums = place({0: (conga, starts)}, 8.0)
    echo = drums * 10 ** (-34 / 20)
    floor = drum_hits.parent_floor(drums, RATE)
    alone = percussion_hits.transcribe_percussion(echo, RATE, SpectrumClassifier())
    assert len(alone.hits) >= len(starts) // 2
    assert percussion_hits.transcribe_percussion(echo, RATE, SpectrumClassifier(), floor_dbfs=floor).hits == []
    assert percussion_hits.transcribe_percussion(drums, RATE, SpectrumClassifier(), floor_dbfs=floor).hits


def test_a_track_under_the_absolute_floor_has_no_hits_at_all():
    quiet = place({0: (one_shot("claves"), list(np.arange(0.5, 5.5, 0.5)))}, 6.0) * 10 ** (-70 / 20)
    assert percussion_hits.transcribe_percussion(quiet, RATE, SpectrumClassifier()).hits == []


def test_the_floor_of_the_drums_is_their_loud_hits_less_the_gate_and_never_under_the_absolute_floor():
    drums = place({0: (one_shot("cowbell"), list(np.arange(0.5, 5.5, 0.5)))}, 6.0)
    floor = drum_hits.parent_floor(drums, RATE)
    assert floor == pytest.approx(20 * np.log10(0.9) - drum_hits.GATE_DB, abs=1.5)
    assert drum_hits.parent_floor(np.zeros(RATE, np.float32), RATE) == drum_hits.FLOOR_DBFS


# ---------------------------------------------------------------- a whole pass over a synthetic Latin mix

def names_by_band(spectrum: np.ndarray) -> str:
    """The stand-in classifier's names by the mel band where the sound is loudest (measured on the one-shots: the conga
    peaks in band 1, the cowbell in 11, the claves in 42 and the shaker in 67)."""
    band = int(np.argmax(spectrum))
    return "conga-open" if band < 6 else "cowbell" if band < 25 else "claves" if band < 55 else "shaker"


@pytest.fixture
def latin_work(tmp_path):
    """A percussion work whose drums went through DrumSep, as the toms (congas), the hi-hat (shaker), the snare
    (claves and cowbell) and a near-empty kick (the echo of the congas) would come out, each with a little echo of
    the others; `truth` has the onsets of each instrument."""
    truth = {"conga": list(np.arange(0.5, SECONDS - 1, 0.5)), "shaker": list(np.arange(0.375, SECONDS - 1, 0.5)),
             "claves": list(np.arange(0.75, SECONDS - 1, 1.5)), "cowbell": list(np.arange(1.25, SECONDS - 1, 2.0))}
    sources = {name: place({0: (one_shot(name), starts)}, SECONDS) for name, starts in truth.items()}
    gains = {"conga": 1.0, "shaker": 0.25, "claves": 0.4, "cowbell": 0.3}
    sources = {name: signal * gains[name] for name, signal in sources.items()}
    drums = sum(sources.values())
    echo = 10 ** (-40 / 20)
    tracks = {"toms": sources["conga"] + echo * sources["claves"],
              "hi_hat": sources["shaker"] + echo * sources["conga"],
              "snare": sources["claves"] + sources["cowbell"] + echo * sources["conga"],
              "kick": 10 ** (-36 / 20) * sources["conga"]}
    paths = create_work(tmp_path / "work", title="Test")
    paths.stems_dir.mkdir(parents=True)
    entries = []
    for name, signal in {"drums": drums, **tracks}.items():
        soundfile.write(str(paths.stem_file(name)), np.stack([signal, signal], axis=1), RATE)
        entries.append(StemEntry(name, f"{name}.flac", "test", rms_db(signal)))
    write_stem_curation(paths, {"drums": 0.0}, drums_kind="percussion")
    return paths, tracks, drums, truth, entries


def split_like_the_engine(paths, tracks, drums, entries, classifier) -> dict[str, tuple[str, ...]]:
    """What separate-drums does after DrumSep (engines/separation/separate.py, split_percussion): drop the near-empty
    tracks, name the rest, write them to stems.json and their lanes to percussion.json."""
    levels = {entry.name: entry.rms_dbfs for entry in entries if entry.name in tracks}
    kept = kept_outputs(levels, rms_db(drums))
    lanes = percussion_outputs.name_outputs({name: (tracks[name], RATE) for name in kept}, (drums, RATE), classifier)
    manifest = StemsManifest(RATE, [entry for entry in entries if entry.name == "drums" or entry.name in kept],
                             split_sources=["drums"])
    write_manifest(paths.stems_manifest_file, manifest)
    write_percussion_tracks(paths.percussion_tracks_file, lanes)
    return lanes


def test_a_latin_mix_is_split_named_and_transcribed_track_by_track(latin_work, monkeypatch):
    paths, tracks, drums, truth, entries = latin_work
    lanes = split_like_the_engine(paths, tracks, drums, entries, SpectrumClassifier(names_by_band))
    assert lanes == {"toms": ("congas",), "snare": ("claves", "cowbell"), "hi_hat": ("shaker",)}

    monkeypatch.setattr(track_transcription, "load_classifier", lambda: SpectrumClassifier(names_by_band))
    entry = transcribe_track(paths.root, "drums", "percussion", ProgressReporter(io.StringIO()))
    assert entry["origin"]["kind"] == ORIGIN_PERCUSSION_TRACKS
    assert entry["stems"] == ["toms", "snare", "hi_hat", "drums"]
    assert entry["engine_version"] == track_transcription.PERCUSSION_ENGINE_VERSION

    tree = read_work_tracks(paths.root).tree
    drums_node = find_node(tree, "drums")
    assert drums_node.group_kind == GroupKind.PERCUSSION_SET
    assert [(child.id, child.lanes, child.audio_kind) for child in drums_node.children] == [
        ("hi_hat", ("shaker",), AudioKind.OWN), ("snare", ("claves", "cowbell"), AudioKind.OWN),
        ("toms", ("congas",), AudioKind.OWN)]
    assert [child.name.english for child in drums_node.children] == ["Shaker", "Claves and Cowbell", "Congas"]
    assert find_node(tree, "kick") is None and not read_tracks_manifest(paths)["tracks"]["drums"]["lanes"].get("kick")

    congas = [note["start"] for note in read_leaf_notes(paths, "toms", lanes=("congas",))]
    assert recall(congas, truth["conga"]) >= 0.95 and precision(congas, truth["conga"]) >= 0.9
    shakers = [note["start"] for note in read_leaf_notes(paths, "hi_hat", lanes=("shaker",))]
    assert recall(shakers, truth["shaker"]) >= 0.9 and precision(shakers, truth["shaker"]) >= 0.9
    # The snare track holds the claves and the cowbell: each hit goes to the lane the classifier hears in it (a hit
    # of both at once is one onset, in one of them).
    claves = [note["start"] for note in read_leaf_notes(paths, "snare", lanes=("claves",))]
    cowbell = [note["start"] for note in read_leaf_notes(paths, "snare", lanes=("cowbell",))]
    together = set(truth["claves"]) & set(truth["cowbell"])
    for found, name in ((claves, "claves"), (cowbell, "cowbell")):
        alone = [start for start in truth[name] if start not in together]
        assert recall(found, alone) >= 0.9 and precision(found, truth[name]) >= 0.9
    assert recall(claves + cowbell, truth["claves"] + truth["cowbell"]) >= 0.9

    parts = {part.track: part for part in available_parts(paths.root, with_groups=True)}
    assert parts["toms"].instrument == PERCUSSION_INSTRUMENT and parts["toms"].has_notes


def test_the_drums_of_one_kept_track_take_its_name(latin_work):
    paths, tracks, drums, _truth, entries = latin_work
    only_congas = {"toms": tracks["toms"], "kick": tracks["kick"]}
    split_like_the_engine(paths, only_congas, drums, entries, SpectrumClassifier(names_by_band))
    drums_node = find_node(read_work_tracks(paths.root).tree, "drums")
    assert drums_node.children == () and drums_node.lanes == ("congas",)
    assert drums_node.name.english == "Congas"


def has_classifier_weights() -> bool:
    files = model_files(percussion_classifier.MODEL_ID)
    return load_models().get(percussion_classifier.MODEL_ID) is not None and not missing_model_files(
        models_directory(), files)


@pytest.mark.needs_media
@pytest.mark.skipif(not has_classifier_weights(), reason="the percussion classifier is not downloaded")
def test_the_real_classifier_names_the_congas_and_the_shaker_of_the_latin_mix(latin_work):
    paths, tracks, drums, _truth, entries = latin_work
    lanes = split_like_the_engine(paths, tracks, drums, entries, percussion_classifier.load_classifier())
    assert lanes["toms"][0] in ("hand-drums", "congas") and lanes["hi_hat"][0] in ("shakers", "shaker")
    assert "kick" not in lanes


# ---------------------------------------------------------------- helpers

def one_shot(name: str) -> np.ndarray:
    samples, rate = soundfile.read(str(ONE_SHOTS / f"{name}.flac"), dtype="float32")
    assert rate == RATE
    return samples


def decaying(frequency: float, seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    return (np.sin(2 * np.pi * frequency * t) * np.exp(-t / 0.08)).astype(np.float32)


def place(sounds: dict[int, tuple[np.ndarray, list[float]]], seconds: float) -> np.ndarray:
    track = np.zeros(int(seconds * RATE), np.float32)
    for sound, starts in sounds.values():
        for start in starts:
            first = int(start * RATE)
            track[first:first + len(sound)] += sound[:len(track) - first]
    return track


def rms_db(signal: np.ndarray) -> float:
    return float(20 * np.log10(np.sqrt(np.mean(np.square(signal))) + 1e-12))


def recall(found: list[float], truth: list[float]) -> float:
    found_array = np.array(found)
    return float(np.mean([found_array.size and np.min(np.abs(found_array - start)) <= TOLERANCE for start in truth]))


def precision(found: list[float], truth: list[float]) -> float:
    return recall(truth, found)
