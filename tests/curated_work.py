"""Test band work with a curation.json like the one of a band work (the structure of the
separate-others stage): Others > Winds (Trumpet and Sax, suggested subdivision) and Organ, the electric guitar of Others
folded into Guitar, and discarded heads with and without saved audio, among them a viola (recoverable and
doubtful). The heads are synthetic tones so that they sound and measure level. By default the user already split
Winds into its instruments (a family stays as one track until then): `is_winds_split` False leaves it joined."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import soundfile
from fixtures.fake_separator import DRUMS_SCORES
from mix_work import RATE

from zapada.formats import CURATION_VERSION
from zapada.separation.recuration import head_features_file, measure_file, write_features
from zapada.works.work import WorkPaths

INPUT_DB = -25.9
# Head -> (tone frequency, level relative to the input). Only these kept audio (they exceeded -30 dB).
HEAD_TONES = {
    "wind": (500.0, -2.65), "trumpet": (520.0, -6.42), "saxophone": (540.0, -7.61), "organ": (600.0, -6.75),
    "electric-guitar": (640.0, -9.79), "viola": (700.0, -17.2), "harmonica": (740.0, -14.01),
    "keys": (610.0, -6.23), "accordion": (760.0, -11.67),
}


def _track(head: str, name: str, family: str, catalog: str | None, aliases=(), doubtful: dict | None = None) -> dict:
    return {"key": f"other/{head}", "head": head, "stem": "other", "name": name, "catalog": catalog, "family": family,
            "family_name": "", "level_db": HEAD_TONES[head][1], "active_seconds": 80.0, "active_pct": 26.0,
            "doubtful": doubtful is not None, "question": doubtful["question"] if doubtful else None,
            "candidates": doubtful["candidates"] if doubtful else [], "aliases": list(aliases), "also_in": []}


ACCORDION_DOUBT = {"question": {"type": "ambiguous-head", "head": "accordion", "mixed_with": []},
                   "candidates": ["Bandoneon", "Button accordion", "Accordion, piano side", "Concertina"]}


# The decision of a user who split Winds into Trumpet and Saxophone.
WINDS_SPLIT = {"key": "other/wind", "action": "split", "at": "2026-12-01T10:00:00"}


def curation_payload(with_question: bool = True, explained: float = 0.74, is_winds_split: bool = True) -> dict:
    """A v2 curation.json like the one of a band work; with `with_question`, also a doubtful unit (an accordion).
    With `explained` below 0.7 the curation suggests leaving Winds as a family (as in the sample work): it is only a
    datum. With `is_winds_split` the user split Winds into its instruments."""
    units = [
        {"kind": "family", "track": _track("wind", "Winds", "woodwind", None),
         "children": [_track("trumpet", "Trumpet", "brass", "Trumpet in B flat"),
                      _track("saxophone", "Saxophone", "woodwind", None)],
         "suggested": "children" if explained >= 0.7 else "family",
         "subdivision": {"family": "Winds", "explained": explained, "shares": {"other/trumpet": 0.42,
                                                                         "other/saxophone": 0.32}}},
        {"kind": "track",
         "track": {**_track("organ", "Organ", "keyboard", "Organ"), "alternative_family": "Keyboards"}},
    ]
    if with_question:
        units.append({"kind": "track",
                      "track": _track("accordion", "Accordion or bandoneon (doubtful)", "keyboard", None,
                                      doubtful=ACCORDION_DOUBT)})
    questions = [unit["track"] for unit in units if unit["track"]["doubtful"]]
    discarded = [
        {"key": "other/viola", "head": "viola", "stem": "other", "kind": "empty", "level_db": -17.2,
         "reason": "level -17.2 dB under the input (minimum -15 dB)"},
        {"key": "other/bells", "head": "bells", "stem": "other", "kind": "empty", "level_db": -69.66,
         "reason": "level -69.7 dB under the input (minimum -15 dB)"},
        {"key": "other/harmonica", "head": "harmonica", "stem": "other", "kind": "leak", "level_db": -14.01,
         "reason": "leak of Winds: containment 1.00, 11.4 dB lower, similarity 0.62", "of": "other/wind"},
        {"key": "other/keys", "head": "keys", "stem": "other", "kind": "redundant", "level_db": -6.23,
         "reason": "redundant with Organ at similarity 0.98", "into": "other/organ", "similarity": 0.98},
    ]
    heads = [{"key": f"other/{head}", "head": head, "stem": "other", "level_db": level, "input_db": INPUT_DB,
              "file": f"heads/other/{head}.flac"}
             for head, (_, level) in HEAD_TONES.items() if with_question or head != "accordion"]
    return {
        "version": CURATION_VERSION,
        "source": {"stem": "other", "file": "other.flac", "input_db": INPUT_DB, "extra_stems": []},
        "checkpoint": {"model": "mvsep_mega_model_bs_roformer_53_stems_v1.ckpt", "sha256": "0" * 64},
        "heads": heads,
        "measured": [*heads, {"key": "other/bells", "head": "bells", "stem": "other", "level_db": -69.66,
                              "input_db": INPUT_DB}],
        "units": units, "questions": questions, "discarded": discarded,
        "folds": [{"target": "guitar", "file": "folded/guitar.flac", "heads": ["other/electric-guitar"],
                   "before_db": -28.95, "after_db": -27.9, "delta_db": 1.05, "gain_db": -0.18}],
        "reference_heads": [{"key": "other/electric-guitar", "head": "electric-guitar", "level_db": -9.79}],
        "user_decisions": [WINDS_SPLIT] if is_winds_split else [],
        "thresholds": {"empty_level_db": -15.0, "cluster_similarity": 0.85},
    }


def write_head_tone(path: Path, frequency: float, seconds: float) -> None:
    """The heads are saved as FLAC, as the stage writes them."""
    t = np.arange(int(seconds * RATE)) / RATE
    tone = (0.1 * np.sin(2 * np.pi * frequency * t)).astype(np.float32)
    soundfile.write(str(path), np.stack([tone, tone], axis=1), RATE, subtype="PCM_16")


def write_curation(paths: WorkPaths, seconds: float, with_question: bool = True, explained: float = 0.74,
                   is_winds_split: bool = True) -> dict:
    """Writes curation.json, the audio of each saved head in the work's tracks folder and their envelopes."""
    payload = curation_payload(with_question, explained, is_winds_split)
    for head in payload["heads"]:
        target = paths.stems_dir / head["file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        write_head_tone(target, HEAD_TONES[head["head"]][0], seconds)
    paths.curation_file.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    write_features(head_features_file(paths.stems_dir),
                   {str(head["key"]): measure_file(paths.stems_dir / head["file"])[1:] for head in payload["heads"]})
    return payload


def read_decisions(root: Path) -> list[dict]:
    """The decisions the test took (without the split of Winds the fixture starts with)."""
    decisions = json.loads(WorkPaths(root).curation_file.read_text(encoding="utf-8"))["user_decisions"]
    return [decision for decision in decisions if decision != WINDS_SPLIT]


# The SW part of the 6 tracks (curate-stems stage), without audio: levels relative to the mix, the ones that went to
# Discarded and what EfficientAT heard in the drums (drum-kit, percussion or doubtful).
STEM_INPUT_DB = -20.0


def stem_curation_part(levels: dict[str, float], discarded: tuple[str, ...] = (), drums_kind: str | None = None,
                       sensitivity: str = "normal") -> dict:
    stems = [{"key": f"mix/{stem}", "stem": stem, "level_db": level, "file": f"{stem}.flac"}
             for stem, level in levels.items()]
    gone = [{"key": f"mix/{stem}", "head": stem, "stem": "mix", "kind": "empty", "level_db": levels.get(stem, -60.0),
             "reason": f"level {levels.get(stem, -60.0):.1f} dB under the input (minimum -15 dB)"}
            for stem in discarded]
    drums = (None if drums_kind is None else
             {"level_db": levels.get("drums", -10.0), "model": "fake-efficientat.pt",
              "scores": DRUMS_SCORES[drums_kind], "windows": 1})
    return {"mix": {"input_db": STEM_INPUT_DB, "stems": stems, "discarded": gone}, "drums": drums,
            "sensitivity": sensitivity}


def write_stem_curation(paths: WorkPaths, levels: dict[str, float], discarded: tuple[str, ...] = (),
                        drums_kind: str | None = None) -> dict:
    """Adds the SW part to the work's curation.json (or creates it, without the Mega part)."""
    payload = (json.loads(paths.curation_file.read_text(encoding="utf-8")) if paths.curation_file.is_file()
               else {"version": CURATION_VERSION, "user_decisions": []})
    payload.update(version=CURATION_VERSION, **stem_curation_part(levels, discarded, drums_kind))
    paths.curation_file.parent.mkdir(parents=True, exist_ok=True)
    paths.curation_file.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload
