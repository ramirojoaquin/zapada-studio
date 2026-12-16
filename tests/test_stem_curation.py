"""Curation of the 6 SW tracks (curate-stems), sensitivity levels and drums-or-percussion rule, with synthetic
data: hand-built envelopes and generated tones, no work."""
from __future__ import annotations

import json
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest
import soundfile
from curated_work import write_stem_curation

from zapada.errors import CodedError
from zapada.formats import CURATION_VERSION
from zapada.separation import curation, recuration
from zapada.separation.curated_tracks import read_curated_tracks, record_curation_decision
from zapada.separation.stem_curation import (
    ACOUSTIC_KIT,
    DEFAULT_SENSITIVITY,
    DRUM_KIT,
    ELECTRONIC_KIT,
    HAND_PERCUSSION,
    LATIN_PERCUSSION,
    ORCHESTRAL_PERCUSSION,
    PERCUSSION,
    QUESTION_DRUMS_KIND,
    SENSITIVITIES,
    SKIP_DISCARDED_DRUMS,
    SKIP_DOUBTFUL_DRUMS,
    STEM_LEAK_CEILING_DB,
    Thresholds,
    classify_drums,
    kit_style,
    percussion_style,
    read_stem_curation,
    split_skip_reason,
    stem_curation_from_payload,
    stem_key,
    stem_of_key,
    stem_thresholds_for,
    thresholds_for,
)
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.works import pipeline, step_versions
from zapada.works.media import MediaKind
from zapada.works.work import WorkPaths

ENGINE_DIR = Path(__file__).resolve().parent.parent / "engines" / "separation"
RATE = 44100
FRAMES = 100


def band(seed: int, low: int, high: int) -> np.ndarray:
    """Power per band of a source that sounds only between the `low` and `high` bands."""
    values = np.zeros((FRAMES, 40), dtype=np.float32)
    values[:, low:high] = np.random.default_rng(seed).random((FRAMES, high - low)) + 0.5
    return values


def stem_head(stem: str, level_db: float, power: np.ndarray, active_pct: float = 80.0) -> curation.Head:
    return curation.Head(stem_key(stem), stem, "mix", level_db, -14.0, power, None, 60.0, active_pct)


# Sensitivity levels.

def test_the_default_sensitivity_is_exactly_todays_thresholds():
    assert DEFAULT_SENSITIVITY == "normal" and SENSITIVITIES[0] == DEFAULT_SENSITIVITY
    assert thresholds_for(DEFAULT_SENSITIVITY) == Thresholds()
    assert Thresholds() == Thresholds(empty_level_db=-15.0, active_floor_db=20.0, empty_active_pct=3.0,
                                      cluster_similarity=0.85, child_min_share=0.05, explained_min=0.70,
                                      shadow_containment=0.90, shadow_gap_db=3.0)


def test_the_other_levels_are_p1_p2_and_p3_and_never_change_fusion_nor_families():
    high, very_high, highest = (thresholds_for(level) for level in SENSITIVITIES[1:])
    assert (high.empty_level_db, high.empty_active_pct, high.active_floor_db) == (-22.0, 1.0, 20.0)
    assert (very_high.empty_level_db, very_high.empty_active_pct, very_high.active_floor_db) == (-28.0, 1.0, 28.0)
    assert (highest.shadow_containment, highest.shadow_gap_db) == (0.97, 6.0)
    assert (very_high.shadow_containment, very_high.shadow_gap_db) == (0.90, 3.0)
    for level in SENSITIVITIES:
        th = thresholds_for(level)
        assert (th.cluster_similarity, th.child_min_share, th.explained_min) == (0.85, 0.05, 0.70)
    assert SENSITIVITIES[-1] == "highest"


def test_each_level_keeps_at_least_what_the_previous_one_kept():
    levels = [thresholds_for(level) for level in SENSITIVITIES]
    for stricter, looser in pairwise(levels):
        assert looser.empty_level_db <= stricter.empty_level_db
        assert looser.empty_active_pct <= stricter.empty_active_pct
        assert looser.shadow_containment >= stricter.shadow_containment
        assert looser.shadow_gap_db >= stricter.shadow_gap_db


def test_an_unknown_sensitivity_is_a_programming_error():
    with pytest.raises(ValueError):
        thresholds_for("loud")


def test_the_mega_keeps_every_head_the_most_permissive_level_could_keep(monkeypatch):
    """separate-others saves the audio of the heads above HEAD_LEVEL_FLOOR_DB: it has to be enough to
    recover everything the most permissive sensitivity can leave, without separating again."""
    monkeypatch.syspath_prepend(str(ENGINE_DIR))
    import mega_others
    assert min(thresholds_for(level).empty_level_db for level in SENSITIVITIES) >= mega_others.HEAD_LEVEL_FLOOR_DB


# Curation of the SW tracks: their own scale, against the mix.

def curate_sw(heads, level: str = DEFAULT_SENSITIVITY) -> list[dict]:
    return curation.curate_stems(heads, stem_thresholds_for(level), STEM_LEAK_CEILING_DB)


def test_the_sw_scale_is_its_own_and_the_mega_one_does_not_change():
    floors = [stem_thresholds_for(level).empty_level_db for level in SENSITIVITIES]
    assert floors == [-30.0, -40.0, -50.0, -60.0]
    for level in SENSITIVITIES:
        sw, mega = stem_thresholds_for(level), thresholds_for(level)
        assert (sw.shadow_containment, sw.shadow_gap_db) == (mega.shadow_containment, mega.shadow_gap_db)
    assert thresholds_for(DEFAULT_SENSITIVITY).empty_level_db == -15.0


def test_a_real_track_at_minus_15_db_with_sustained_activity_stays_in_normal():
    """The guitar of a quintet sounds 15 dB below the mix and is a real track."""
    heads = {stem_key("vocals"): stem_head("vocals", -3.0, band(1, 0, 10)),
             stem_key("guitar"): stem_head("guitar", -15.0, band(2, 20, 30), active_pct=85.0)}
    assert curate_sw(heads) == []


def test_a_track_below_the_floor_goes_to_discarded_as_empty_until_a_higher_level():
    heads = {stem_key("vocals"): stem_head("vocals", -3.0, band(1, 0, 10)),
             stem_key("piano"): stem_head("piano", -35.0, band(2, 20, 30))}
    discarded = curate_sw(heads)
    assert [(entry["key"], entry["kind"]) for entry in discarded] == [("mix/piano", "empty")]
    assert "-30" in discarded[0]["reason"]
    assert curate_sw(heads, "high") == []


def test_a_track_with_almost_no_activity_is_empty():
    heads = {stem_key("guitar"): stem_head("guitar", -10.0, band(3, 0, 10), active_pct=0.8)}
    assert curate_sw(heads)[0]["kind"] == "empty"
    assert curate_sw(heads, "high") == []


def test_only_a_track_quieter_than_the_ceiling_can_be_a_leak():
    power = band(4, 0, 20)
    heads = {stem_key("vocals"): stem_head("vocals", -2.0, power),
             stem_key("guitar"): stem_head("guitar", -20.0, power * 0.1),
             stem_key("piano"): stem_head("piano", -12.0, power * 0.3),
             stem_key("bass"): stem_head("bass", -20.0, band(5, 30, 40))}
    discarded = curate_sw(heads)
    assert [(entry["key"], entry["kind"], entry["of"]) for entry in discarded] == [("mix/guitar", "leak", "mix/vocals")]
    assert discarded[0]["containment"] >= 0.9 and discarded[0]["gap_db"] == pytest.approx(18.0)


def test_the_highest_level_keeps_a_leak_that_is_only_a_little_lower():
    power = band(6, 0, 20)
    heads = {stem_key("vocals"): stem_head("vocals", -16.0, power),
             stem_key("guitar"): stem_head("guitar", -20.0, power)}
    assert [entry["key"] for entry in curate_sw(heads, "very-high")] == ["mix/guitar"]
    assert curate_sw(heads, "highest") == []


def test_a_higher_level_never_drops_a_track_that_a_lower_one_keeps():
    """Monotonic levels: what each level discards is inside what the previous one discards."""
    power = band(7, 0, 20)
    tracks = [("vocals", -2.0, power, 80.0), ("drums", -17.0, power, 60.0), ("bass", -24.0, band(8, 30, 40), 0.7),
              ("guitar", -33.0, band(9, 20, 30), 40.0), ("piano", -45.0, power, 20.0),
              ("other", -58.0, band(10, 10, 15), 0.4)]
    for seed in range(20):
        rng = np.random.default_rng(seed)
        heads = {stem_key(name): stem_head(name, level + rng.uniform(-4, 4), values * rng.uniform(0.2, 1.0),
                                           active_pct=pct * rng.uniform(0.5, 1.5))
                 for name, level, values, pct in tracks}
        discarded = [{entry["key"] for entry in curate_sw(heads, level)} for level in SENSITIVITIES]
        assert all(looser <= stricter for stricter, looser in pairwise(discarded)), (seed, discarded)


def test_the_sw_keys_are_their_own_pass():
    assert stem_key("drums") == "mix/drums" and stem_of_key("mix/drums") == "drums"
    assert stem_of_key("other/violin") is None and stem_of_key("mix/") is None


# Drums or percussion.

KIT = {"Drum kit": 0.6, "Snare drum": 0.4, "Bass drum": 0.3, "Hi-hat": 0.2, "Cymbal": 0.1, "Timpani": 0.01,
       "Silence": 0.01}


NOTHING = {name: 0.0 for name in KIT}


@pytest.mark.parametrize("scores, level, kind, is_empty, is_doubtful", [
    (KIT, -6.0, DRUM_KIT, False, False),
    ({**KIT, "Drum kit": 0.05, "Snare drum": 0.04, "Timpani": 0.6}, -6.0, PERCUSSION, False, False),
    ({**KIT, "Drum kit": 0.2, "Snare drum": 0.1, "Timpani": 0.2}, -6.0, DRUM_KIT, False, True),
    ({**KIT, "Drum kit": 0.1, "Snare drum": 0.1, "Bass drum": 0.1, "Hi-hat": 0.05, "Cymbal": 0.05, "Timpani": 0.15},
     -6.0, PERCUSSION, False, True),
    ({name: 0.01 for name in KIT}, -6.0, DRUM_KIT, False, True),
    ({**KIT, "Silence": 0.5}, -6.0, DRUM_KIT, True, False),
    (KIT, -61.0, DRUM_KIT, True, False),
    # Programmed drums (synthetic numbers shaped like the measured ones): the acoustic classes stay low, the
    # electronic ones are heard, and timpani may fire a little by mistake.
    ({**NOTHING, "Drum kit": 0.006, "Hi-hat": 0.003, "Electronic music": 0.076, "Timpani": 0.003, "Silence": 0.18},
     -6.0, DRUM_KIT, False, False),
    ({**NOTHING, "Drum kit": 0.007, "Drum machine": 0.057, "Timpani": 0.022, "Silence": 0.3}, -6.0, DRUM_KIT, False,
     False),
    ({**NOTHING, "Drum kit": 0.006, "Electronic music": 0.01, "Timpani": 0.002}, -6.0, DRUM_KIT, False, True),
], ids=["drums", "percussion", "tie", "small-margin", "nothing-clear", "silence", "very-low", "electronic-drums",
        "electronic-drums-false-timpani", "electronic-nothing-clear"])
def test_the_drums_rule(scores, level, kind, is_empty, is_doubtful):
    verdict = classify_drums(scores, level)
    assert (verdict.kind, verdict.is_empty, verdict.is_doubtful) == (kind, is_empty, is_doubtful)


def test_the_strongest_drum_kit_class_counts_not_only_drum_kit():
    scores = {**KIT, "Drum kit": 0.01, "Snare drum": 0.01, "Bass drum": 0.01, "Hi-hat": 0.01, "Cymbal": 0.5,
              "Timpani": 0.2}
    assert classify_drums(scores, -6.0).kind == DRUM_KIT


# Styles, with numbers shaped like the measured synthetic clips (scripts of the percussion measurement, docs/app.md).
@pytest.mark.parametrize("scores, kind, style, is_doubtful", [
    ({**NOTHING, "Drum kit": 0.45, "Bass drum": 0.34, "Cowbell": 0.16, "Wood block": 0.04}, DRUM_KIT, ACOUSTIC_KIT,
     False),
    ({**NOTHING, "Drum machine": 0.39, "Drum kit": 0.11, "Electronic music": 0.08}, DRUM_KIT, ELECTRONIC_KIT, False),
    ({**NOTHING, "Drum kit": 0.007, "Drum machine": 0.057, "Timpani": 0.022, "Wood block": 0.011}, DRUM_KIT,
     ELECTRONIC_KIT, False),
    ({**NOTHING, "Wood block": 0.37, "Cowbell": 0.07, "Maraca": 0.009, "Drum machine": 0.055, "Drum kit": 0.01},
     PERCUSSION, LATIN_PERCUSSION, False),
    ({**NOTHING, "Timpani": 0.48, "Marimba, xylophone": 0.11, "Drum kit": 0.089}, PERCUSSION, ORCHESTRAL_PERCUSSION,
     False),
    ({**NOTHING, "Tabla": 0.3, "Drum kit": 0.03}, PERCUSSION, HAND_PERCUSSION, False),
    ({**NOTHING, "Cowbell": 0.15, "Drum kit": 0.2}, DRUM_KIT, ACOUSTIC_KIT, False),
    # A real kit (MDB Drums, a country song): its rim clicks nearly reach "Drum kit" as "Wood block".
    ({**NOTHING, "Drum kit": 0.1789, "Bass drum": 0.1513, "Drum machine": 0.1334, "Wood block": 0.1714,
      "Timpani": 0.0012}, DRUM_KIT, ACOUSTIC_KIT, False),
    ({**NOTHING, "Wood block": 0.15, "Drum kit": 0.1}, PERCUSSION, LATIN_PERCUSSION, True),
], ids=["kit-with-cowbell", "electronic", "electronic-with-false-timpani", "latin", "orchestral", "hand",
        "kit-beside-cowbell", "kit-with-rim-clicks", "doubtful-percussion"])
def test_the_drums_rule_names_the_style(scores, kind, style, is_doubtful):
    verdict = classify_drums(scores, -6.0)
    assert (verdict.kind, verdict.style, verdict.is_doubtful) == (kind, style, is_doubtful)


def test_percussion_without_a_named_class_is_hand_percussion():
    assert percussion_style(NOTHING) == HAND_PERCUSSION
    assert kit_style(NOTHING) == ACOUSTIC_KIT


def test_the_style_follows_the_answer_to_the_drums_question():
    levels = {"vocals": -3.0, "drums": -6.0}
    payload = {"user_decisions": [], **_stem_part(levels, (), "doubtful")}
    payload["drums"]["scores"] = {**NOTHING, "Cowbell": 0.15, "Drum kit": 0.2}
    curation = stem_curation_from_payload(payload)
    assert curation.drums_style == ACOUSTIC_KIT
    payload["user_decisions"].append({"key": "mix/drums", "action": "answer", "choice": "Percussion"})
    assert stem_curation_from_payload(payload).drums_style == LATIN_PERCUSSION


def test_the_split_of_the_drums_follows_the_verdict_and_the_answer():
    levels = {"vocals": -3.0, "drums": -6.0}
    payload = {"user_decisions": [], **_stem_part(levels, (), "percussion")}
    # Percussion goes through DrumSep too: its tracks are named by their sound afterwards.
    assert split_skip_reason(stem_curation_from_payload(payload), "drums") == ""
    payload = {"user_decisions": [], **_stem_part(levels, (), "doubtful")}
    assert split_skip_reason(stem_curation_from_payload(payload), "drums") == SKIP_DOUBTFUL_DRUMS
    payload["user_decisions"].append({"key": "mix/drums", "action": "answer", "choice": "Drum kit"})
    assert split_skip_reason(stem_curation_from_payload(payload), "drums") == ""
    payload = {"user_decisions": [], **_stem_part(levels, ("drums",), "drum-kit")}
    assert split_skip_reason(stem_curation_from_payload(payload), "drums") == SKIP_DISCARDED_DRUMS
    assert split_skip_reason(None, "drums") == ""


def _stem_part(levels, discarded, drums_kind):
    from curated_work import stem_curation_part
    return stem_curation_part(levels, discarded, drums_kind)


# Curate a work again from what is on disk.

def write_tone(path: Path, frequency: float, level_db: float, seconds: float = 4.0) -> None:
    t = np.arange(int(seconds * RATE)) / RATE
    tone = (10 ** (level_db / 20) * np.sqrt(2) * np.sin(2 * np.pi * frequency * t)).astype(np.float32)
    soundfile.write(str(path), np.stack([tone, tone], axis=1), RATE, subtype="PCM_24")


# Track as (frequency, level in dBFS); the mix stays at -14 dBFS.
# The guitar stays 15 dB below the mix (a real track), the piano 36 dB and others 46 dB.
SW_TONES = {"vocals": (220.0, -16.0), "drums": (3000.0, -20.0), "bass": (60.0, -18.0), "guitar": (1200.0, -29.0),
            "piano": (500.0, -50.0), "other": (8000.0, -60.0)}


@pytest.fixture
def sw_work(tmp_path) -> WorkPaths:
    paths = WorkPaths(tmp_path / "work")
    paths.stems_dir.mkdir(parents=True)
    for name, (frequency, level) in SW_TONES.items():
        write_tone(paths.stems_dir / f"{name}.flac", frequency, level)
    write_tone(paths.audio_file, 440.0, -14.0)
    write_manifest(paths.stems_manifest_file, StemsManifest(RATE, [StemEntry(name, f"{name}.flac", "sw", level)
                                                                     for name, (_, level) in SW_TONES.items()]))
    return paths


def curate(paths: WorkPaths, drums: dict | None = None) -> dict:
    manifest = StemsManifest(RATE, [StemEntry(name, f"{name}.flac", "sw", level)
                                    for name, (_, level) in SW_TONES.items()])
    mix_part, features = recuration.measure_mix_stems(paths.audio_file, paths.stems_dir, manifest)
    recuration.write_features(recuration.stem_features_file(paths.stems_dir), features)
    return recuration.write_stem_curation(paths.stems_dir, manifest, mix_part, features, drums)


def kept(paths: WorkPaths) -> set[str]:
    stems = read_stem_curation(paths.curation_file)
    return {name for name in SW_TONES if stems.is_kept(name)}


def test_curate_stems_measures_against_the_mix_and_saves_the_envelopes(sw_work):
    payload = curate(sw_work)
    levels = {stem["stem"]: stem["level_db"] for stem in payload["mix"]["stems"]}
    assert payload["mix"]["input_db"] == pytest.approx(-14.0, abs=0.1)
    assert levels["vocals"] == pytest.approx(-2.0, abs=0.1) and levels["piano"] == pytest.approx(-36.0, abs=0.1)
    assert levels["guitar"] == pytest.approx(-15.0, abs=0.1)
    assert payload["version"] == CURATION_VERSION and payload["sensitivity"] == DEFAULT_SENSITIVITY
    assert kept(sw_work) == {"vocals", "drums", "bass", "guitar"}
    assert set(recuration.read_features(recuration.stem_features_file(sw_work.stems_dir))) == {
        stem_key(name) for name in SW_TONES}


def test_changing_the_sensitivity_recurates_without_the_audio_and_keeps_the_decisions(sw_work):
    curate(sw_work)
    record_curation_decision(sw_work.curation_file, "mix/other", "recover")
    for name in SW_TONES:
        (sw_work.stems_dir / f"{name}.flac").unlink()
    recuration.recurate_work(sw_work.stems_dir, "high")
    assert kept(sw_work) == {"vocals", "drums", "bass", "guitar", "piano", "other"}
    payload = json.loads(sw_work.curation_file.read_text(encoding="utf-8"))
    assert payload["sensitivity"] == "high" and payload["thresholds"]["empty_level_db"] == -22.0
    assert payload["mix"]["thresholds"]["empty_level_db"] == -40.0
    assert payload["user_decisions"][0]["key"] == "mix/other"
    recuration.recurate_work(sw_work.stems_dir, DEFAULT_SENSITIVITY)
    assert kept(sw_work) == {"vocals", "drums", "bass", "guitar", "other"}


def test_a_drums_track_heard_as_silence_goes_to_discarded(sw_work):
    curate(sw_work, {"level_db": -6.0, "scores": {**KIT, "Silence": 0.6}, "windows": 1})
    assert "drums" not in kept(sw_work)
    entry = next(entry for entry in json.loads(sw_work.curation_file.read_text(encoding="utf-8"))["mix"]["discarded"]
                 if entry["key"] == "mix/drums")
    assert entry["kind"] == "empty" and "silence" in entry["reason"]


def test_a_doubtful_drums_track_is_a_question_and_the_answer_settles_it(sw_work):
    scores = {**KIT, "Drum kit": 0.2, "Snare drum": 0.1, "Timpani": 0.2}
    curate(sw_work, {"level_db": -6.0, "scores": scores, "windows": 1})
    curated = read_curated_tracks(sw_work.curation_file)
    (question,) = curated.questions()
    assert question.key == "mix/drums" and question.question.kind == QUESTION_DRUMS_KIND
    assert question.candidates == ("Drum kit", "Percussion") and curated.units == ()
    record_curation_decision(sw_work.curation_file, "mix/drums", "answer", "Percussion")
    curated = read_curated_tracks(sw_work.curation_file)
    assert curated.questions() == () and curated.is_percussion


def test_a_discarded_sw_track_is_listed_and_can_be_recovered(sw_work):
    curate(sw_work)
    curated = read_curated_tracks(sw_work.curation_file)
    discarded = {head.key: head for head in curated.discarded}
    assert set(discarded) == {"mix/piano", "mix/other"}
    assert all(head.is_recoverable for head in discarded.values()) and discarded["mix/piano"].kind == "empty"
    assert not curated.is_stem_kept("piano") and curated.is_stem_kept("vocals")
    record_curation_decision(sw_work.curation_file, "mix/piano", "recover")
    curated = read_curated_tracks(sw_work.curation_file)
    assert curated.is_stem_kept("piano") and {head.key for head in curated.discarded} == {"mix/other"}
    record_curation_decision(sw_work.curation_file, "mix/piano", "remove")
    assert not read_curated_tracks(sw_work.curation_file).is_stem_kept("piano")


def test_curating_again_keeps_a_current_mega_part_and_drops_a_stale_one(sw_work):
    write_stem_curation(sw_work, {"vocals": -2.0})
    payload = json.loads(sw_work.curation_file.read_text(encoding="utf-8"))
    payload.update(source={"stem": "other", "file": "other.flac", "input_db": -60.0, "extra_stems": []},
                   heads=[], measured=[], units=[], discarded=[], folds=[], questions=[], reference_heads=[])
    sw_work.curation_file.write_text(json.dumps(payload), encoding="utf-8")
    recuration.write_features(recuration.head_features_file(sw_work.stems_dir), {})
    assert "heads" in curate(sw_work)
    write_tone(sw_work.stems_dir / "other.flac", 8000.0, -60.0)
    assert "heads" not in curate(sw_work)


def test_a_broken_curation_cannot_be_curated_again(sw_work):
    sw_work.curation_file.write_text("{no", encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        recuration.recurate_work(sw_work.stems_dir, "high")
    assert caught.value.info.code == "curation-unreadable"


def test_the_mega_heads_are_curated_again_from_their_saved_audio_at_each_sensitivity(tmp_path):
    """From the envelopes saved in heads/features.npz. The viola, 17 dB below Others, is empty in Normal and
    no longer from High on (its synthetic tones resemble those of other heads: it stays as leakage or equal to another);
    the bells, without saved audio, stay empty at all levels."""
    from curated_work import write_curation
    from mix_work import make_mix_work

    paths = make_mix_work(tmp_path / "band", seconds=6.0, tones={"guitar": 330.0, "other": 440.0})
    write_curation(paths, 6.0)

    def kinds() -> dict[str, str]:
        return {entry["key"]: entry["kind"]
                for entry in json.loads(paths.curation_file.read_text(encoding="utf-8"))["discarded"]}

    recuration.recurate_work(paths.stems_dir, DEFAULT_SENSITIVITY)
    assert kinds()["other/viola"] == "empty" and kinds()["other/bells"] == "empty"
    for level in SENSITIVITIES[1:]:
        recuration.recurate_work(paths.stems_dir, level)
        assert kinds().get("other/viola") != "empty" and kinds()["other/bells"] == "empty"
        assert read_curated_tracks(paths.curation_file).sensitivity == level


def test_an_older_curation_outdates_its_steps_and_curating_again_replaces_it(sw_work):
    curate(sw_work)
    payload = json.loads(sw_work.curation_file.read_text(encoding="utf-8"))
    sw_work.curation_file.write_text(json.dumps({**payload, "version": 1, "user_decisions": [
        {"key": "mix/piano", "action": "recover", "at": "2026-01-01T00:00:00"}]}), encoding="utf-8")
    for stage in (pipeline.CURATE_STEMS_STAGE, pipeline.SEPARATE_OTHERS_STAGE):
        assert pipeline.derive_stage_state(sw_work, stage).outdated_reason == pipeline.OUTDATED_FORMAT
    reports = {report.stage: report for report in step_versions.report_steps(sw_work, MediaKind.AUDIO)}
    assert reports[pipeline.CURATE_STEMS_STAGE].is_outdated_by_version
    with pytest.raises(CodedError) as caught:
        read_stem_curation(sw_work.curation_file)
    assert caught.value.info.code == "outdated-format"

    payload = curate(sw_work)
    assert payload["version"] == CURATION_VERSION and payload["user_decisions"] == []
    assert read_stem_curation(sw_work.curation_file) is not None
    state = pipeline.derive_stage_state(sw_work, pipeline.CURATE_STEMS_STAGE)
    assert state.outdated_reason != pipeline.OUTDATED_FORMAT
