"""Curating a separated work from what is on disk, at any sensitivity, without separating again.

The SW tracks (curate-stems) and the Mega heads (separate-others) leave their measures in curation.json and their
envelopes in a features file next to their audio (`features.npz`, docs/formats.md). From that, `recurate_payload`
decides again which SW tracks stay, which heads become tracks, which fold into a SW track and which go to Discarded,
keeping the user's decisions: changing the sensitivity takes seconds and reads no model. Without Qt; the app runs it
in a background thread and the engines at the end of their stage.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

import numpy as np
import soundfile

from zapada.errors import CodedError
from zapada.files import atomic_destination, file_lock, write_json_atomically
from zapada.formats import CURATION_VERSION, check_format, is_outdated_format
from zapada.separation import curation, track_naming
from zapada.separation.head_evidence import HeadEvidence
from zapada.separation.stem_curation import (
    DEFAULT_SENSITIVITY,
    DRUMS_EMPTY_LEVEL_DB,
    FEATURES_FILE_NAME,
    MIX_PASS,
    STEM_LEAK_CEILING_DB,
    StemCuration,
    Thresholds,
    classify_drums,
    drums_empty_reason,
    stem_curation_from_payload,
    stem_key,
    stem_thresholds_for,
    thresholds_for,
)
from zapada.separation.stems import OTHERS_STEM, STEM_FORMAT, STEMS_FROM_MIX, StemsManifest, read_manifest

LOGGER = logging.getLogger(__name__)

HEADS_DIR_NAME = "heads"
FOLDED_DIR_NAME = "folded"
# Separator of the 2 arrays of a key inside features.npz ("other/violin|band"): a key never has it.
ARRAY_SEPARATOR = "|"


# ---------------------------------------------------------------- measures and their cache

def measure_signal(signal: np.ndarray, sample_rate: int) -> tuple[float, np.ndarray, np.ndarray]:
    """Level (dBFS, every sample and channel), RMS per 0.1 s block and band power of a signal (samples, channels)."""
    rms_db, band = curation.frame_features(signal.mean(1), sample_rate)
    return curation.signal_level_db(signal), rms_db, band


def measure_file(path: Path) -> tuple[float, np.ndarray, np.ndarray]:
    signal, sample_rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    return measure_signal(signal, sample_rate)


def write_features(path: Path, features: dict[str, tuple[np.ndarray, np.ndarray]]) -> None:
    """Saves the envelopes (RMS per block and band power) of each key, compressed, to a temporary it renames."""
    arrays = {}
    for key, (rms_db, band) in features.items():
        arrays[f"{key}{ARRAY_SEPARATOR}rms"] = rms_db.astype(np.float32)
        arrays[f"{key}{ARRAY_SEPARATOR}band"] = band.astype(np.float32)
    with atomic_destination(path) as temporary, temporary.open("xb") as stream:
        np.savez_compressed(stream, **arrays)


def read_features(path: Path) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """The envelopes of a features file; an unreadable one is CodedError("curation-unreadable")."""
    try:
        with np.load(path) as stored:
            keys = {name.rpartition(ARRAY_SEPARATOR)[0] for name in stored.files}
            return {key: (stored[f"{key}{ARRAY_SEPARATOR}rms"], stored[f"{key}{ARRAY_SEPARATOR}band"])
                    for key in keys}
    except (OSError, ValueError, KeyError) as error:
        raise CodedError("curation-unreadable", str(error), path=str(path)) from error


def stem_features_file(stems_dir: Path) -> Path:
    return stems_dir / FEATURES_FILE_NAME


def head_features_file(stems_dir: Path) -> Path:
    return stems_dir / HEADS_DIR_NAME / FEATURES_FILE_NAME


# ---------------------------------------------------------------- heads from what is stored

def with_activity(head: curation.Head, th: Thresholds) -> curation.Head:
    """The head with its active time measured against the floor of `th` (it changes with the sensitivity)."""
    if head.rms_db is None:
        return head
    seconds, percent = curation.active_stats(head.rms_db, head.input_level_db - th.active_floor_db)
    return replace(head, active_seconds=seconds, active_pct=percent)


def covered_by_kept_stems(stems: StemCuration | None) -> dict[str, dict]:
    """The heads that the SW tracks the curation kept (other than "other" itself) already cover
    (`curation.covered_heads`); none without an SW curation."""
    kept_levels = {} if stems is None else {stem: level for stem, level in stems.levels.items()
                                            if stem != OTHERS_STEM and stems.is_kept(stem)}
    return curation.covered_heads(kept_levels)


def found_heads(heads: Iterable[curation.Head], th: Thresholds, covered: dict[str, dict]) -> list[str]:
    """The heads of "other" that pass the curation's first filter at the sensitivity of `th`
    (`curation.split_empty_heads`): not empty, with their activity measured against that sensitivity's floor, and not
    covered by a kept SW track. What the import shows as found while the Mega runs; the curation at the end may still
    join aliases into one track or drop a leak."""
    return [head.head for head in heads if head.stem == OTHERS_STEM and not curation.is_covered(head, covered)
            and curation.empty_reason(with_activity(head, th), th) is None]


def stem_heads(mix: dict, features: dict[str, tuple[np.ndarray, np.ndarray]],
               th: Thresholds) -> dict[str, curation.Head]:
    """The SW tracks as heads of the "mix" pass: level relative to the mix and their envelopes."""
    heads = {}
    for stem in mix["stems"]:
        key = stem_key(str(stem["stem"]))
        rms_db, band = features[key]
        heads[key] = with_activity(curation.Head(key, str(stem["stem"]), MIX_PASS, float(stem["level_db"]),
                                                 float(mix["input_db"]), band, rms_db), th)
    return heads


def measured_heads(payload: dict) -> list[dict]:
    """Every head the Mega measured (`measured`), saved or not."""
    return list(payload["measured"])


def mega_heads(payload: dict, features: dict[str, tuple[np.ndarray, np.ndarray]],
               th: Thresholds) -> dict[str, curation.Head]:
    """The Mega heads: the saved ones with their envelopes, the others with their level only (always empty)."""
    heads = {}
    for measured in measured_heads(payload):
        key = str(measured["key"])
        rms_db, band = features.get(key, (None, None))
        heads[key] = with_activity(curation.Head(key, str(measured["head"]), str(measured["stem"]),
                                                 float(measured["level_db"]), float(measured["input_db"]), band,
                                                 rms_db), th)
    return heads


# ---------------------------------------------------------------- folds

def sum_folds(manifest: StemsManifest, stems_dir: Path, folds: list[dict]) -> list[dict]:
    """Adds each fold to its SW track and writes the summed track (folded/<track>.flac) with its levels; a
    summed track no fold needs any more is removed."""
    sums = []
    by_target: dict[str, list[dict]] = {}
    for fold in folds:
        by_target.setdefault(fold["target"], []).append(fold)
    folded_dir = stems_dir / FOLDED_DIR_NAME
    for target, items in by_target.items():
        entry = manifest.entry(target)
        if entry is None:
            raise CodedError("stems-unreadable", f"there is no {target} track to fold into", path=str(stems_dir))
        base, _ = soundfile.read(str(stems_dir / entry.file), dtype="float32", always_2d=True)
        added = []
        for fold in items:
            stem, head = fold["key"].split("/")
            signal, _ = soundfile.read(str(stems_dir / HEADS_DIR_NAME / stem / f"{head}.{STEM_FORMAT}"),
                                       dtype="float32", always_2d=True)
            added.append(signal)
        summed, levels = curation.fold_into(base, added)
        target_file = folded_dir / f"{target}.{STEM_FORMAT}"
        with atomic_destination(target_file) as temporary:
            soundfile.write(str(temporary), summed, manifest.sample_rate, subtype="PCM_24", format="FLAC")
        sums.append({"target": target, "file": f"{FOLDED_DIR_NAME}/{target_file.name}",
                     "heads": [fold["key"] for fold in items], **levels})
    if folded_dir.is_dir():
        for stale in folded_dir.glob(f"*.{STEM_FORMAT}"):
            if stale.stem not in by_target:
                stale.unlink()
    return sums


def drop_extra_source_units(result: dict, extra_stems: list[str]) -> None:
    """The extra sources (development only) are a reference: they cover heads, receive folds and their discards are
    measured the same way, but they do not show up as tracks of their own."""
    extra_prefixes = tuple(f"{stem}/" for stem in extra_stems)
    result["units"] = [unit for unit in result["units"] if not str(unit["key"]).startswith(extra_prefixes)]


# ---------------------------------------------------------------- the whole curation

def recurate_payload(payload: dict, stems_dir: Path, manifest: StemsManifest, sensitivity: str,
                     stem_features: dict[str, tuple[np.ndarray, np.ndarray]],
                     head_features: dict[str, tuple[np.ndarray, np.ndarray]]) -> dict:
    """curation.json curated again at `sensitivity` from its measures: the SW tracks that go to Discarded (the
    classifier's empty drums too), and, if the Mega ran, its tracks, folds (written to folded/) and discards. The
    heads a kept SW track covers fold into it. The user's decisions are kept as they are."""
    th = thresholds_for(sensitivity)
    stem_th = stem_thresholds_for(sensitivity)
    payload = {**payload, "version": CURATION_VERSION, "sensitivity": sensitivity, "thresholds": th.__dict__}
    mix = payload.get("mix")
    if mix:
        discarded = curation.curate_stems(stem_heads(mix, stem_features, stem_th), stem_th, STEM_LEAK_CEILING_DB)
        drums = payload.get("drums")
        drums_key = stem_key("drums")
        if drums and all(entry["key"] != drums_key for entry in discarded):
            verdict = classify_drums(drums["scores"], float(drums["level_db"]))
            if verdict.is_empty:
                discarded.append({"key": drums_key, "head": "drums", "stem": MIX_PASS, "kind": "empty",
                                  "reason": drums_empty_reason(verdict, float(drums["level_db"])),
                                  "level_db": float(drums["level_db"])})
        payload["mix"] = {**mix, "discarded": discarded, "thresholds": stem_th.__dict__}
    if "heads" not in payload:
        return payload
    heads = mega_heads(payload, head_features, th)
    result = curation.curate(heads, th, covered_by_kept_stems(stem_curation_from_payload(payload)),
                             HeadEvidence.from_naming(payload.get("naming")))
    drop_extra_source_units(result, list(payload["source"].get("extra_stems", [])))
    track_naming.attach_suggestions(result["units"], payload.get("naming"))
    discarded_keys = {entry["key"] for entry in result["discarded"]}
    discarded = list(result["discarded"]) + [
        {"key": head.key, "head": head.head, "stem": head.stem, "kind": "empty", "level_db": head.level_db,
         "reason": curation.empty_reason(head, th)}
        for head in heads.values() if head.band is None and head.key not in discarded_keys]
    questions = [{name: value for name, value in node.items() if name != "children"}
                 for node in curation.iterate_tracks(result["units"]) if node["doubtful"]]
    payload.update(units=result["units"], discarded=discarded, folds=sum_folds(manifest, stems_dir, result["folds"]),
                   questions=questions)
    return payload


def read_stem_features(stems_dir: Path, payload: dict) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    return read_features(stem_features_file(stems_dir)) if payload.get("mix") else {}


def read_head_features(stems_dir: Path, payload: dict) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """The envelopes of the saved Mega heads (`heads/features.npz`), none if the Mega has not run."""
    return read_features(head_features_file(stems_dir)) if "heads" in payload else {}


def recurate_work(stems_dir: Path, sensitivity: str) -> None:
    """Curates the work again at `sensitivity` and saves curation.json (under its lock, to a temporary it renames).
    Raises CodedError if curation.json, stems.json or a features file cannot be read."""
    path = stems_dir / curation.CURATION_FILE_NAME
    with file_lock(path):
        payload = read_curation_payload(path)
        manifest = read_manifest(stems_dir / "stems.json")
        updated = recurate_payload(payload, stems_dir, manifest, sensitivity, read_stem_features(stems_dir, payload),
                                   read_head_features(stems_dir, payload))
        write_json_atomically(path, updated, default=float)


# ---------------------------------------------------------------- curate-stems

# What separate-others leaves in curation.json; curate-stems drops it when the Mega ran on a previous separation.
MEGA_FIELDS = ("source", "checkpoint", "heads", "measured", "units", "questions", "discarded", "folds",
               "reference_heads", "naming")


def measure_mix_stems(audio: Path, stems_dir: Path,
                      manifest: StemsManifest) -> tuple[dict, dict[str, tuple[np.ndarray, np.ndarray]]]:
    """The SW part of curation.json (the level of the mix and of each SW track relative to it) and their envelopes."""
    mix, _ = soundfile.read(str(audio), dtype="float32", always_2d=True)
    input_db = curation.signal_level_db(mix)
    del mix
    stems, features = [], {}
    for name in STEMS_FROM_MIX:
        entry = manifest.entry(name)
        if entry is None:
            continue
        level, rms_db, band = measure_file(stems_dir / entry.file)
        stems.append({"key": stem_key(name), "stem": name, "level_db": round(level - input_db, 2), "file": entry.file})
        features[stem_key(name)] = (rms_db, band)
    return {"input_db": input_db, "stems": stems, "discarded": []}, features


def is_mega_current(stems_dir: Path, payload: dict, manifest: StemsManifest) -> bool:
    """The Mega part of curation.json was measured on the current "other" track: its envelopes are not older than
    it. Redoing separate-stems replaces the track and leaves the Mega part stale until separate-others runs again."""
    entry = manifest.entry(OTHERS_STEM)
    if "heads" not in payload or entry is None:
        return False
    other = stems_dir / entry.file
    marker = head_features_file(stems_dir)
    return other.is_file() and marker.is_file() and marker.stat().st_mtime >= other.stat().st_mtime


def drums_to_classify(mix_part: dict) -> dict | None:
    """The drums track if EfficientAT has to classify it: it exists and is not below DRUMS_EMPTY_LEVEL_DB (quieter, it
    is empty without asking)."""
    drums = next((stem for stem in mix_part["stems"] if stem["stem"] == "drums"), None)
    return drums if drums is not None and drums["level_db"] >= DRUMS_EMPTY_LEVEL_DB else None


def write_stem_curation(stems_dir: Path, manifest: StemsManifest, mix_part: dict,
                        stem_features: dict[str, tuple[np.ndarray, np.ndarray]], drums: dict | None) -> dict:
    """The end of curate-stems: the SW part (`mix_part` from measure_mix_stems) and the drums classification (`drums`,
    with level_db and the class scores, or None) into curation.json, curated at the work's sensitivity. If the Mega
    already ran on this separation its heads are curated again too (the folds depend on which SW tracks stayed);
    otherwise its stale part is dropped. The user's decisions are kept. Returns what it wrote."""
    path = stems_dir / curation.CURATION_FILE_NAME
    with file_lock(path):
        payload = read_previous_curation_payload(path, {"user_decisions": []})
        if not is_mega_current(stems_dir, payload, manifest):
            payload = {name: value for name, value in payload.items() if name not in MEGA_FIELDS}
        payload.update(mix=mix_part, drums=drums)
        updated = recurate_payload(payload, stems_dir, manifest, payload.get("sensitivity", DEFAULT_SENSITIVITY),
                                   stem_features, read_head_features(stems_dir, payload))
        write_json_atomically(path, updated, default=float)
    return updated


# ---------------------------------------------------------------- a curation of an older format

# The previous format, whose measures (`measured`, the envelopes) are those of the current one: older ones lack them
# and their steps run again.
UPGRADABLE_CURATION_VERSION = 4

def is_stem_part_current(stems_dir: Path, payload: dict, manifest: StemsManifest) -> bool:
    """The SW part of curation.json was measured on the current SW tracks: `features.npz` exists and is not older than
    any of them (curate-stems' own done rule)."""
    marker = stem_features_file(stems_dir)
    if not payload.get("mix") or not marker.is_file():
        return False
    measured = marker.stat().st_mtime
    entries = [manifest.entry(name) for name in STEMS_FROM_MIX]
    return all((stems_dir / entry.file).stat().st_mtime <= measured for entry in entries
               if entry is not None and (stems_dir / entry.file).is_file())


def upgrade_outdated_curation(stems_dir: Path) -> bool:
    """A curation.json of an older format whose measures are still current is written again in the current format
    from them (`recurate_payload` at its sensitivity, CPU, seconds, no audio or model) instead of running its steps
    again: the Mega part survives only if it was measured on the current `other` (`is_mega_current`). Returns whether
    it wrote the file; False if it is missing, already current, or its SW measures are stale (curate-stems has to
    run) or of a version older than UPGRADABLE_CURATION_VERSION. The user's decisions are kept: their keys are the
    same heads and tracks."""
    path = stems_dir / curation.CURATION_FILE_NAME
    if not path.is_file():
        return False
    with file_lock(path):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise CodedError("curation-unreadable", str(error), path=str(path)) from error
        if not isinstance(payload, dict) or payload.get("version") != UPGRADABLE_CURATION_VERSION:
            return False
        manifest = read_manifest(stems_dir / "stems.json")
        if not is_stem_part_current(stems_dir, payload, manifest):
            return False
        if not is_mega_current(stems_dir, payload, manifest):
            payload = {name: value for name, value in payload.items() if name not in MEGA_FIELDS}
        LOGGER.info("Writing %s in format %s from its measures (it was %s)", path, CURATION_VERSION,
                    payload.get("version"))
        updated = recurate_payload(payload, stems_dir, manifest, payload.get("sensitivity", DEFAULT_SENSITIVITY),
                                   read_stem_features(stems_dir, payload), read_head_features(stems_dir, payload))
        write_json_atomically(path, updated, default=float)
    return True


def has_current_mega_part(stems_dir: Path) -> bool:
    """curation.json is of the current format and its Mega part was measured on the current `other`: separate-others
    only needs to curate again, not to separate."""
    path = stems_dir / curation.CURATION_FILE_NAME
    if not path.is_file():
        return False
    payload = read_curation_payload(path)
    return is_mega_current(stems_dir, payload, read_manifest(stems_dir / "stems.json"))


def read_curation_payload(path: Path) -> dict:
    """curation.json as stored; CodedError("curation-unreadable") if it is missing or broken, `outdated-format` if
    it has another version."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CodedError("curation-unreadable", str(error), path=str(path)) from error
    if not isinstance(payload, dict):
        raise CodedError("curation-unreadable", f"not an object: {type(payload).__name__}", path=str(path))
    check_format(payload, CURATION_VERSION, path)
    return payload


def read_previous_curation_payload(path: Path, empty: dict) -> dict:
    """curation.json for a step that writes it again, read only to keep the user's decisions: `empty` if it is missing
    or of an older format (there are no decisions to keep in a format no longer read; the step writes it again)."""
    if not path.is_file():
        return empty
    try:
        return read_curation_payload(path)
    except CodedError as error:
        if not is_outdated_format(error):
            raise
        LOGGER.info("Writing %s again from scratch: %s", path, error)
        return empty
