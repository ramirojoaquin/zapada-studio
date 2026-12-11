"""Curating a separated work from what is on disk, at any sensitivity, without separating again.

The SW tracks (curate-stems) and the Mega heads (separate-others) leave their measures in curation.json and their
envelopes in a features file next to their audio (`features.npz`, docs/formats.md). From that, `recurate_payload`
decides again which SW tracks stay, which heads become tracks, which fold into a SW track and which go to Discarded,
keeping the user's decisions: changing the sensitivity takes seconds and reads no model. Without Qt; the app runs it
in a background thread and the engines at the end of their stage.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import soundfile

from zapada.errors import CodedError
from zapada.files import atomic_destination, file_lock, write_json_atomically
from zapada.separation import curation
from zapada.separation.stem_curation import (
    DEFAULT_SENSITIVITY,
    DRUMS_EMPTY_LEVEL_DB,
    FEATURES_FILE_NAME,
    MIX_PASS,
    STEM_LEAK_CEILING_DB,
    Thresholds,
    classify_drums,
    drums_empty_reason,
    stem_curation_from_payload,
    stem_key,
    stem_thresholds_for,
    thresholds_for,
)
from zapada.separation.stems import OTHERS_STEM, STEM_FORMAT, STEMS_FROM_MIX, StemsManifest, read_manifest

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


def measure_head_files(stems_dir: Path, heads: list[dict]) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """The envelopes of the Mega heads saved to disk, measured from their audio: for a work whose separate-others ran
    before the features file existed."""
    features = {}
    for head in heads:
        _, rms_db, band = measure_file(stems_dir / head["file"])
        features[str(head["key"])] = (rms_db, band)
    return features


# ---------------------------------------------------------------- heads from what is stored

def with_activity(head: curation.Head, th: Thresholds) -> curation.Head:
    """The head with its active time measured against the floor of `th` (it changes with the sensitivity)."""
    if head.rms_db is None:
        return head
    seconds, percent = curation.active_stats(head.rms_db, head.input_level_db - th.active_floor_db)
    return replace(head, active_seconds=seconds, active_pct=percent)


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
    """Every head the Mega measured (`measured`); a curation.json written before that field lists the saved ones in
    `heads` and the rest only as empty in `discarded`."""
    if "measured" in payload:
        return list(payload["measured"])
    saved = {str(head["key"]): head for head in payload["heads"]}
    input_db = float(payload["source"]["input_db"])
    unsaved = [{"key": entry["key"], "head": entry["head"], "stem": entry["stem"], "level_db": entry["level_db"],
                "input_db": input_db}
               for entry in payload["discarded"] if entry["kind"] == "empty" and entry["key"] not in saved]
    return [*saved.values(), *unsaved]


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
    """Adds each fold to its SW track and writes the summed track (folded/<track>.flac) with its levels (MEGA-07); a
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
    result["units"] = [unit for unit in result["units"]
                       if not str((unit.get("track") or unit).get("key", "")).startswith(extra_prefixes)]


# ---------------------------------------------------------------- the whole curation

def recurate_payload(payload: dict, stems_dir: Path, manifest: StemsManifest, sensitivity: str,
                     stem_features: dict[str, tuple[np.ndarray, np.ndarray]],
                     head_features: dict[str, tuple[np.ndarray, np.ndarray]]) -> dict:
    """curation.json curated again at `sensitivity` from its measures: the SW tracks that go to Discarded (the
    classifier's empty drums too), and, if the Mega ran, its tracks, folds (written to folded/) and discards. The
    heads a kept SW track covers fold into it. The user's decisions are kept as they are."""
    th = thresholds_for(sensitivity)
    stem_th = stem_thresholds_for(sensitivity)
    payload = {**payload, "version": curation.CURATION_VERSION, "sensitivity": sensitivity, "thresholds": th.__dict__}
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
    stems = stem_curation_from_payload(payload)
    kept_levels = {} if stems is None else {stem: level for stem, level in stems.levels.items()
                                            if stem != OTHERS_STEM and stems.is_kept(stem)}
    heads = mega_heads(payload, head_features, th)
    result = curation.curate(heads, th, curation.covered_heads(kept_levels))
    drop_extra_source_units(result, list(payload["source"].get("extra_stems", [])))
    discarded_keys = {entry["key"] for entry in result["discarded"]}
    discarded = list(result["discarded"]) + [
        {"key": head.key, "head": head.head, "stem": head.stem, "kind": "empty", "level_db": head.level_db,
         "reason": curation.empty_reason(head, th)}
        for head in heads.values() if head.band is None and head.key not in discarded_keys]
    payload.update(units=result["units"], discarded=discarded, folds=sum_folds(manifest, stems_dir, result["folds"]),
                   questions=[track for track in curation.iterate_tracks(result["units"]) if track["doubtful"]])
    return payload


def read_stem_features(stems_dir: Path, payload: dict) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    return read_features(stem_features_file(stems_dir)) if payload.get("mix") else {}


def read_head_features(stems_dir: Path, payload: dict) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """The envelopes of the saved Mega heads; measured from their audio (and saved) if the work has none yet."""
    if "heads" not in payload:
        return {}
    path = head_features_file(stems_dir)
    if path.is_file():
        return read_features(path)
    features = measure_head_files(stems_dir, payload["heads"])
    write_features(path, features)
    return features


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
               "reference_heads")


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
    """The Mega part of curation.json was measured on the current "other" track: its envelopes (or, in a work from
    before they existed, curation.json itself) are not older than it. Redoing separate-stems replaces the track and
    leaves the Mega part stale until separate-others runs again."""
    entry = manifest.entry(OTHERS_STEM)
    if "heads" not in payload or entry is None:
        return False
    other = stems_dir / entry.file
    marker = head_features_file(stems_dir)
    if not marker.is_file():
        marker = stems_dir / curation.CURATION_FILE_NAME
    return other.is_file() and marker.stat().st_mtime >= other.stat().st_mtime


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
        payload = read_curation_payload(path) if path.is_file() else {"user_decisions": []}
        if not is_mega_current(stems_dir, payload, manifest):
            payload = {name: value for name, value in payload.items() if name not in MEGA_FIELDS}
        payload.update(mix=mix_part, drums=drums)
        updated = recurate_payload(payload, stems_dir, manifest, payload.get("sensitivity", DEFAULT_SENSITIVITY),
                                   stem_features, read_head_features(stems_dir, payload))
        write_json_atomically(path, updated, default=float)
    return updated


def read_curation_payload(path: Path) -> dict:
    """curation.json as stored (version 2 or 3); CodedError("curation-unreadable") if it is missing or broken."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("version") not in curation.READABLE_CURATION_VERSIONS:
            raise ValueError(f"version {payload.get('version')!r}")
        return payload
    except (OSError, ValueError, TypeError, AttributeError) as error:
        raise CodedError("curation-unreadable", str(error), path=str(path)) from error
