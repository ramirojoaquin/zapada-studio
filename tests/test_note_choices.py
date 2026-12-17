"""Sensitivity and engine per track: the presence threshold score, the cut by sensitivity (the default
one is exactly that of the presence threshold), the candidates per engine, the rewriting of the active notes and the
entries without candidates (drums and section lines)."""
import io
import json

import numpy as np
import pytest
from midi_reading import read_midi_file
from presence_gate import PresenceResult, gate_notes
from test_note_presence import noise, note, played, silence, write_stem
from test_track_transcription import RATE, FakeEngine, make_work, raw

from zapada.errors import CodedError
from zapada.instruments.catalog import load_catalog
from zapada.progress import ProgressReporter
from zapada.transcription.note_choices import (
    DISCARDED_LEVEL,
    MAX_LEVEL,
    MIN_LEVEL,
    NoteCandidates,
    PresenceScores,
    apply_note_choice,
    choose_notes,
    has_candidates,
    read_candidates,
    reduce_to_one_voice,
    split_candidates,
    write_candidates,
)
from zapada.transcription.note_presence import (
    BLEED_BELOW_DB,
    DEFAULT_MIN_SPAN_SECONDS,
    MAX_FLATNESS_DB,
    MIN_HARMONIC_SNR_DB,
    MIN_SPAN_SECONDS,
    MIN_STABLE_SHARE,
    NoteSpectrum,
    analyze_samples,
    band_power_of,
    find_active_frames,
    is_note_present,
    noise_level,
    note_spectrum,
    score_notes,
)
from zapada.transcription.track_notes import (
    available_engines,
    backup_track_outputs,
    build_arguments,
    candidates_file,
    engine_argument,
    read_tracks_manifest,
    record_track,
    transcription_resource,
)
from zapada.transcription.track_transcription import transcribe_track
from zapada.works.pipeline import Resource
from zapada.works.work import WorkPaths

# --- The presence threshold cut as a plain reference implementation
# --------------------------------------------

def reference_is_bleed(note_: dict, spectrum: NoteSpectrum, source, below_db: float) -> bool:
    source_power = band_power_of(note_, source)
    return source_power > 0 and 10 * np.log10(max(spectrum.band_power, 1e-20) / source_power) <= -below_db


def reference_is_noise(spectrum: NoteSpectrum | None) -> bool:
    if spectrum is None:
        return True
    return (spectrum.snr_db < MIN_HARMONIC_SNR_DB or spectrum.flatness_db > MAX_FLATNESS_DB
            or spectrum.stable_share < MIN_STABLE_SHARE)


def reference_gate_notes(notes, track, mix_levels=None, source=None, bleed_below_db=BLEED_BELOW_DB,
                      family="") -> PresenceResult:
    active = find_active_frames(track.levels, mix_levels, MIN_SPAN_SECONDS.get(family, DEFAULT_MIN_SPAN_SECONDS))
    kept, silent, bleed, noise_count = [], 0, 0, 0
    for note_ in notes:
        if not is_note_present(note_, active):
            silent += 1
            continue
        spectrum = note_spectrum(note_, track)
        if spectrum is not None and source is not None and reference_is_bleed(note_, spectrum, source, bleed_below_db):
            bleed += 1
        elif reference_is_noise(spectrum):
            noise_count += 1
        else:
            kept.append(note_)
    return PresenceResult(kept, silent, bleed, noise_count)


def busy_track() -> tuple[np.ndarray, np.ndarray, list[dict]]:
    """A track with everything (loud and soft passages, silence, noise, the echo of another track) and random notes that
    fall near and far from each cut; the other track is the source of the bleed."""
    rng = np.random.default_rng(11)
    lead = np.concatenate([played(60, 4.0, -15.0), silence(2.0), played(67, 4.0, -18.0), silence(6.0)])
    own = np.concatenate([played(57, 3.0, -20.0), noise(2.0, -45.0), played(64, 3.0, -42.0), silence(1.0),
                          played(62, 2.0, -55.0), noise(3.0, -30.0), played(59, 2.0, -28.0)])
    track = own[:len(lead)] + lead * 10 ** (-24 / 20)
    notes = []
    for _ in range(160):
        start = float(rng.uniform(0.0, 15.0))
        notes.append(note(int(rng.choice([55, 57, 59, 60, 62, 64, 67, 69, 71])), start,
                          start + float(rng.uniform(0.03, 1.5))))
    return track, lead, notes


def test_the_default_level_is_exactly_the_cut_measured_in_trn07():
    samples, lead, notes = busy_track()
    track, source = analyze_samples(samples), analyze_samples(lead)
    mix = analyze_samples(samples + lead).levels
    for arguments in ({}, {"mix_levels": mix}, {"source": source}, {"mix_levels": mix, "source": source},
                      {"family": "voice", "source": source, "bleed_below_db": 20.0}):
        assert gate_notes(notes, track, **arguments) == reference_gate_notes(notes, track, **arguments)


@pytest.fixture(scope="module")
def analyzed_busy_track():
    """The busy track analyzed once for the tests over the level matrix: the analysis is the slow part."""
    samples, lead, notes = busy_track()
    track, source = analyze_samples(samples), analyze_samples(lead)
    return notes, track, source, score_notes(notes, track, source=source)


def test_stricter_levels_drop_notes_and_more_permissive_ones_add_them(analyzed_busy_track):
    notes, track, source, _ = analyzed_busy_track
    counts = [len(gate_notes(notes, track, source=source, strictness=level).notes)
              for level in range(MIN_LEVEL, MAX_LEVEL + 1)]
    assert counts == sorted(counts, reverse=True)
    assert counts[0] > counts[-MIN_LEVEL] > counts[-1]


@pytest.mark.parametrize("level", range(MIN_LEVEL, MAX_LEVEL + 1))
def test_each_level_a_note_passes_is_a_contiguous_range_from_the_bottom(analyzed_busy_track, level):
    notes, track, source, scores = analyzed_busy_track
    kept = gate_notes(notes, track, source=source, strictness=level).notes
    assert kept == [note_ for note_, score in zip(notes, scores, strict=True) if score.failed_check(level) is None]
    assert all(DISCARDED_LEVEL <= value <= MAX_LEVEL for score in scores for value in score.to_list())


def test_the_noise_score_moves_half_a_db_per_level():
    clean = NoteSpectrum(snr_db=MIN_HARMONIC_SNR_DB + 1.2, flatness_db=-20.0, stable_share=1.0, band_power=1.0)
    assert noise_level(clean) == 2
    assert noise_level(NoteSpectrum(MIN_HARMONIC_SNR_DB - 0.1, -20.0, 1.0, 1.0)) == -1
    assert noise_level(NoteSpectrum(float("nan"), -20.0, 1.0, 1.0)) == MAX_LEVEL
    assert noise_level(None) == DISCARDED_LEVEL


def test_the_failed_check_follows_the_order_of_trn07():
    score = PresenceScores(silent=-2, bleed=-5, noise=3)
    assert score.failed_check(0) == "silent" and score.failed_check(-3) == "bleed"
    assert score.failed_check(-5) is None and PresenceScores(4, 4, 1).failed_check(2) == "noise"


# --- Candidates and choice
# ---------------------------------------------------------------------------------------------

def candidates_of(notes: list[dict], scores: list[PresenceScores], mode: str = "polyphonic") -> NoteCandidates:
    kept, discarded = split_candidates(notes, scores)
    return NoteCandidates("track-guitar", "basic-pitch", "0.4.0", "guitar", mode, 3, 1.5, "2026-12-05T10:00:00",
                          kept, discarded)


def test_choosing_notes_counts_every_note_by_its_first_failed_check():
    notes = [note(60, 0.0, 1.0), note(62, 1.0, 2.0), note(64, 2.0, 3.0), note(65, 3.0, 4.0)]
    scores = [PresenceScores(5, 10, 2), PresenceScores(-3, 10, 4), PresenceScores(2, -1, -4),
              PresenceScores(DISCARDED_LEVEL, 10, 10)]
    candidates = candidates_of(notes, scores)
    assert len(candidates.notes) == 3 and candidates.discarded == [scores[3]]
    default = choose_notes(candidates, 0)
    assert [entry["pitch"] for entry in default.notes] == [60]
    assert (default.dropped_silent, default.dropped_bleed, default.dropped_noise) == (2, 1, 0)
    permissive = choose_notes(candidates, 4)
    assert [entry["pitch"] for entry in permissive.notes] == [60, 62, 64]
    strict = choose_notes(candidates, -3)
    assert strict.notes == [] and (strict.dropped_silent, strict.dropped_noise) == (3, 1)
    assert "presence" not in permissive.notes[0]


def test_one_voice_is_left_after_the_sensitivity():
    notes = [note(60, 1.0, 2.0), note(64, 1.01, 2.0)]
    notes[1]["velocity"] = 100
    candidates = candidates_of(notes, [PresenceScores(5, 10, 5), PresenceScores(-2, 10, 5)], mode="monophonic")
    assert [entry["pitch"] for entry in choose_notes(candidates, 0).notes] == [60]
    assert [entry["pitch"] for entry in choose_notes(candidates, 2).notes] == [64]
    assert choose_notes(candidates, 2).notes == reduce_to_one_voice(notes)


def test_candidates_survive_a_round_trip_without_rounding(tmp_path):
    notes = [note(60, 0.123456789, 1.987654321)]
    candidates = candidates_of(notes, [PresenceScores(1, 2, 3)])
    candidates = NoteCandidates(**{**candidates.__dict__, "pitch_curve": {"start": 0.0, "step": 0.016,
                                                                           "midi": [None, 60.5]}})
    write_candidates(tmp_path / "c.json", candidates)
    assert read_candidates(tmp_path / "c.json") == candidates


def test_joined_notes_keep_their_pieces_in_the_candidates_and_the_active_notes(tmp_path):
    notes = [{**note(60, 0.0, 2.0), "pieces": 2}, note(62, 2.0, 3.0)]
    candidates = candidates_of(notes, [PresenceScores(1, 2, 3), PresenceScores(1, 2, 3)])
    write_candidates(tmp_path / "c.json", candidates)
    read = read_candidates(tmp_path / "c.json")
    assert read == candidates and read.notes[0]["pieces"] == 2 and "pieces" not in read.notes[1]
    assert [entry.get("pieces") for entry in choose_notes(read, 0).notes] == [2, None]


@pytest.mark.parametrize("payload", ["{", json.dumps(
    {"version": 1, "source": "s", "engine": "e", "instrument": "i", "mode": "m", "discarded": [],
     "notes": [{"pitch": 60, "start": 0, "end": 1, "velocity": 80, "hand": None, "presence": [1, 2]}]})])
def test_unreadable_candidates_are_a_coded_error(tmp_path, payload):
    (tmp_path / "c.json").write_text(payload, encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        read_candidates(tmp_path / "c.json")
    assert caught.value.info.code == "note-candidates-unreadable"


def test_candidates_of_an_older_format_are_outdated(tmp_path):
    (tmp_path / "c.json").write_text(json.dumps({"version": 2}), encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        read_candidates(tmp_path / "c.json")
    assert caught.value.info.code == "outdated-format"


# --- Engines per profile and queue
# ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("instrument_id, engines", [
    ("tenor", ["swift-f0", "basic-pitch", "transkun"]), ("bass-4-string", ["swift-f0", "basic-pitch", "transkun"]),
    ("guitar", ["basic-pitch", "transkun"]), ("choir", ["basic-pitch", "transkun"]), ("drum-kit", [])])
def test_each_sheet_offers_the_engines_that_fit_it(instrument_id, engines):
    assert available_engines(load_catalog().get(instrument_id)) == engines


def test_a_transkun_job_takes_the_gpu_slot_even_when_the_sheet_recommends_another(tmp_path):
    arguments = build_arguments(tmp_path, "guitar", "guitar", "transkun")
    assert arguments[-2:] == ["--engine", "transkun"] and engine_argument(arguments) == "transkun"
    assert transcription_resource(arguments) == Resource.GPU
    assert transcription_resource(build_arguments(tmp_path, "guitar", "guitar")) == Resource.CPU


# --- The stage and the rewriting of the active one
# --------------------------------------------------------------------------

def bass_work(tmp_path) -> WorkPaths:
    # A guitar plays too: a bass alone would be a solo instrument, read from the mix.
    paths = make_work(tmp_path / "work", {"bass": -20.0, "guitar": -20.0}, seconds=8.0)
    bass = np.concatenate([silence(1.0, RATE), played(45, 3.0, -20.0, RATE), noise(4.0, -40.0, RATE)])
    write_stem(paths.stems_dir / "bass.flac", bass)
    write_stem(paths.audio_file, bass + noise(8.0, -20.0, RATE, seed=3))
    return paths


BASS_EVENTS = [raw(40, 0.2, 0.6), raw(45, 1.5, 2.5), raw(43, 5.0, 5.6), raw(41, 6.5, 7.2)]


def transcribe(paths: WorkPaths, track: str = "bass", instrument: str = "bass-4-string",
               events: list[dict] | None = None, engine: str | None = None) -> dict:
    return transcribe_track(paths.root, track, instrument, ProgressReporter(io.StringIO()),
                            FakeEngine(BASS_EVENTS if events is None else events), engine=engine)


def active_pitches(paths: WorkPaths, source: str = "track-bass") -> list[int]:
    return [entry["pitch"] for entry in json.loads(paths.notes_file(source).read_text(encoding="utf-8"))["notes"]]


def test_a_transcription_keeps_every_candidate_and_writes_the_default_cut(tmp_path):
    paths = bass_work(tmp_path)
    entry = transcribe(paths)
    assert active_pitches(paths) == [45]
    assert (entry["dropped_silent"], entry["dropped_bleed"], entry["dropped_noise"]) == (1, 0, 2)
    assert entry["sensitivity"] == 0 and entry["engine"] == entry["recommended_engine"] == "swift-f0"
    assert entry["candidates"]["swift-f0"]["file"] == "Transcription/midi/track-bass.swift-f0.candidates.json"
    candidates = read_candidates(candidates_file(paths, "bass", "swift-f0"))
    assert len(candidates.notes) + len(candidates.discarded) == len(BASS_EVENTS)
    assert candidates.mode == "monophonic" and candidates.instrument == "bass-4-string"


def test_moving_the_sensitivity_rewrites_the_active_notes_their_midi_and_the_manifest(tmp_path):
    paths = bass_work(tmp_path)
    transcribe(paths)
    more = apply_note_choice(paths, "bass", "swift-f0", MAX_LEVEL)
    assert len(active_pitches(paths)) > 1 and more["notes"] == len(active_pitches(paths))
    assert more["sensitivity"] == MAX_LEVEL and read_tracks_manifest(paths)["tracks"]["bass"] == more
    midi_notes, _ = read_midi_file(paths.midi_file("track-bass"))
    assert len(midi_notes) == more["notes"]
    apply_note_choice(paths, "bass", "swift-f0", 0)
    assert active_pitches(paths) == [45]


def test_another_engine_is_kept_apart_and_switching_back_is_instant(tmp_path):
    paths = bass_work(tmp_path)
    transcribe(paths)
    apply_note_choice(paths, "bass", "swift-f0", 3)
    entry = transcribe(paths, events=[raw(45, 1.5, 2.5), raw(52, 1.6, 2.4)], engine="basic-pitch")
    assert entry["engine"] == "basic-pitch" and entry["recommended_engine"] == "swift-f0"
    assert entry["sensitivity"] == 3 and set(entry["candidates"]) == {"swift-f0", "basic-pitch"}
    assert candidates_file(paths, "bass", "swift-f0").is_file()
    back = apply_note_choice(paths, "bass", "swift-f0", 3)
    assert back["engine"] == "swift-f0" and back["engine_version"] == "0.3.0"


def test_another_sheet_starts_the_choices_again(tmp_path):
    paths = bass_work(tmp_path)
    transcribe(paths, engine="basic-pitch")
    apply_note_choice(paths, "bass", "basic-pitch", -4)
    entry = transcribe(paths, instrument="fretless-bass")
    assert entry["sensitivity"] == 0 and set(entry["candidates"]) == {"swift-f0", "basic-pitch"}
    assert entry["engine_choice"] == "automatic"


def test_an_engine_the_sheet_does_not_take_is_refused(tmp_path):
    paths = make_work(tmp_path / "work", {"guitar": -20.0})
    with pytest.raises(CodedError) as caught:
        transcribe(paths, track="guitar", instrument="guitar", engine="swift-f0")
    assert caught.value.info.code == "engine-not-available"
    assert caught.value.info.params == {"engine": "swift-f0", "instrument": "guitar"}


def test_a_closer_echo_of_the_lead_comes_back_when_the_sensitivity_goes_up(tmp_path):
    paths = make_work(tmp_path / "work", {"lead_vocals": -20.0, "backing_vocals": -30.0})
    lead = np.concatenate([silence(1.0, RATE), played(60, 2.0, -15.0, RATE), silence(1.0, RATE)])
    # The echo 18 dB below: with the 15 dB cut it is bleed; 3 levels more permissive, it no longer is.
    choir = lead * 10 ** (-18 / 20) + np.concatenate([silence(2.0, RATE), played(64, 1.0, -22.0, RATE),
                                                       silence(1.0, RATE)])
    write_stem(paths.stems_dir / "lead_vocals.flac", lead)
    write_stem(paths.stems_dir / "backing_vocals.flac", choir)
    write_stem(paths.audio_file, lead + choir)
    entry = transcribe(paths, track="backing_vocals", instrument="choir",
                       events=[raw(60, 1.1, 1.8), raw(64, 2.1, 2.9)])
    assert entry["dropped_bleed"] == 1 and active_pitches(paths, "track-backing_vocals") == [64]
    entry = apply_note_choice(paths, "backing_vocals", "basic-pitch", MAX_LEVEL)
    assert entry["dropped_bleed"] == 0 and active_pitches(paths, "track-backing_vocals") == [60, 64]


def test_an_entry_without_candidates_cannot_be_adjusted_but_still_reads(tmp_path):
    paths = WorkPaths(tmp_path)
    old = {"source": "track-bass", "file": "Transcription/midi/track-bass.notes.json", "instrument": "bass-4-string",
           "mode": "monophonic", "engine": "swift-f0", "notes": 3}
    record_track(paths, "bass", old)
    assert not has_candidates(old) and has_candidates({"candidates": {"swift-f0": {"file": "x"}}})
    with pytest.raises(CodedError) as caught:
        apply_note_choice(paths, "bass", "swift-f0", 2)
    assert caught.value.info.code == "note-candidates-unreadable"
    assert read_tracks_manifest(paths)["tracks"]["bass"] == old


def test_the_backup_takes_the_candidates_of_the_engine_being_redone(tmp_path):
    paths = bass_work(tmp_path)
    transcribe(paths)
    target = backup_track_outputs(paths, "bass", engines=("swift-f0",))
    assert (target / "Transcription" / "midi" / "track-bass.swift-f0.candidates.json").is_file()
