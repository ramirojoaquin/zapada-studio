"""What the import says the Mega found: the heads that pass the curation's first filter at the work's sensitivity,
reported as each pass is measured and growing pass by pass, and at the end what the curation kept; the engine sends
them as `found` subjects of the progress protocol and the row shows them, never the heads a pass only tries."""
import importlib.util
import io
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile
from curated_work import curation_payload

from zapada.app.tasks.jobs import Job, JobStatus, apply_event
from zapada.app.tasks.step_labels import format_found, format_pass, format_subject
from zapada.progress import FOUND_SUBJECT, PlannedStep, ProgressReporter, parse_line
from zapada.separation import curation, recuration
from zapada.separation.curated_tracks import kept_heads
from zapada.separation.stem_curation import SENSITIVITIES, thresholds_for

ENGINE_DIR = Path(__file__).resolve().parent.parent / "engines" / "separation"
SEPARATE_PATH = ENGINE_DIR / "separate.py"
SAMPLE_RATE = 8000
INPUT_DB = -20.0
FRAMES = 200


@pytest.fixture
def separate(monkeypatch):
    monkeypatch.syspath_prepend(str(ENGINE_DIR))
    spec = importlib.util.spec_from_file_location("separate_found_under_test", SEPARATE_PATH)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "SAMPLE_RATE", SAMPLE_RATE)
    return module


def measured_head(head: str, level_db: float, active_share: float, stem: str = "other") -> curation.Head:
    """A head as collect_head leaves it: its level relative to the input and an envelope that is loud for
    `active_share` of the song and silent for the rest."""
    active = round(FRAMES * active_share)
    rms_db = np.full(FRAMES, -90.0, dtype=np.float32)
    rms_db[:active] = INPUT_DB + level_db
    band = np.ones((FRAMES, curation.BAND_COUNT), dtype=np.float32)
    return curation.Head(f"{stem}/{head}", head, stem, level_db, INPUT_DB, band, rms_db)


MEASURED = [measured_head("organ", -4.0, 0.5), measured_head("violin", -18.0, 0.5),
            measured_head("flute", -5.0, 0.02), measured_head("electric-guitar", -3.0, 0.6),
            measured_head("bells", -60.0, 0.0), measured_head("keys", -2.0, 0.7, stem="dev-keys")]
COVERED = curation.covered_heads({"guitar": -8.0})


@pytest.mark.parametrize("sensitivity", SENSITIVITIES)
def test_the_found_heads_are_the_ones_the_curations_first_filter_keeps(sensitivity):
    th = thresholds_for(sensitivity)
    heads = {head.key: recuration.with_activity(head, th) for head in MEASURED}
    kept, _references = curation.split_empty_heads(heads, COVERED, th, [])
    expected = [head.head for head in kept.values() if head.stem == "other"]
    assert recuration.found_heads(MEASURED, th, COVERED) == expected


def test_a_quiet_or_brief_head_counts_only_at_a_sensitivity_that_keeps_it_and_a_covered_one_never():
    assert recuration.found_heads(MEASURED, thresholds_for("normal"), COVERED) == ["organ"]
    assert recuration.found_heads(MEASURED, thresholds_for("high"), COVERED) == ["organ", "violin", "flute"]
    assert "electric-guitar" in recuration.found_heads(MEASURED, thresholds_for("normal"), {})


def test_the_final_list_is_the_tracks_the_curation_kept():
    assert kept_heads(curation_payload()) == ["clarinet", "saxophone", "organ", "accordion"]
    assert kept_heads(curation_payload(with_question=False, is_winds_split=False)) == ["woodwind", "organ"]


class SilentHeadsMega:
    """Separates a copy of the mix for each head of the pass, silence for the heads in `silent`."""

    def __init__(self, pass_size: int, silent: set[str]) -> None:
        self.pass_size = pass_size
        self.silent = silent
        self._batch: list[str] = []

    def block_count(self, _frames: int) -> int:
        return 1

    def prune(self, batch: list[str], _upcoming: list[str]) -> None:
        self._batch = batch

    def separate(self, mix: np.ndarray, on_block) -> dict[str, np.ndarray]:
        on_block(1, 1)
        return {head: mix * (0.0 if head in self.silent else 1.0) for head in self._batch}

    def release_heads(self) -> None:
        self._batch = []


def found_events(stream: io.StringIO) -> list[dict]:
    events = [parse_line(line) for line in stream.getvalue().splitlines()]
    return [event for event in events if event and event["event"] == "subject" and event["kind"] == FOUND_SUBJECT]


def test_the_engine_reports_what_each_pass_found_and_then_what_the_curation_kept(separate, tmp_path):
    audio = tmp_path / "other.flac"
    noise = np.random.default_rng(0).uniform(-0.5, 0.5, (SAMPLE_RATE, 2)).astype(np.float32)
    soundfile.write(str(audio), noise, SAMPLE_RATE)
    heads = ["organ", "violin", "harp", "cello", "flute", "banjo"]
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    reporter.plan([PlannedStep("separate-others")])
    found = separate.FoundHeads(reporter, thresholds_for("normal"), {})
    model = SilentHeadsMega(2, {"violin", "harp", "cello", "banjo"})
    with reporter.step("separate-others"):
        separate.separate_heads(model, {"other": (audio, heads)}, 2, reporter, tmp_path / "stems",
                                on_pass_measured=found.add_pass)
    found.report_kept(curation_payload(with_question=False, is_winds_split=False))
    reported = [(event.get("pass"), event.get("passes"), event["items"]) for event in found_events(stream)]
    assert reported == [(1, 3, ["organ"]), (2, 3, ["organ"]), (3, 3, ["organ", "flute"]),
                        (None, None, ["woodwind", "organ"])]


def test_the_row_text_says_the_pass_and_what_was_found_never_the_heads_tried(qapp):
    tried = {"kind": "heads", "items": ["accordion", "banjo"], "pass": 2, "passes": 3}
    assert format_subject(tried) == format_pass(tried) == "Pass 2 of 3"
    assert format_pass({"kind": "tracks", "items": ["bass"]}) == ""
    assert format_found({}, []) == ""
    assert format_found({"kind": "found", "items": [], "pass": 1, "passes": 3}, []) == "Nothing new in pass 1"
    assert format_found({"kind": "found", "items": ["organ", "violin"], "pass": 2, "passes": 3},
                        []) == "Found: Organ, Violin"
    assert format_found({"kind": "found", "items": ["organ"], "pass": 3, "passes": 3},
                        ["organ"]) == "Found: Organ  ·  Nothing new in pass 3"
    assert format_found({"kind": "found", "items": ["organ"]}, ["organ", "violin"]) == "Found: Organ"
    assert format_found({"kind": "found", "items": []}, ["organ"]) == "No other instruments found"


def test_a_found_subject_is_kept_apart_from_what_the_step_works_on():
    job = Job(1, "Separate", ["separate-others"], status=JobStatus.RUNNING)
    apply_event(job, {"event": "plan", "steps": [{"id": "separate-others", "weight": 1}]}, 0.0)
    apply_event(job, {"event": "subject", "step": "separate-others", "kind": "heads", "items": ["organ"],
                      "pass": 2, "passes": 3}, 1.0)
    apply_event(job, {"event": "subject", "step": "separate-others", "kind": "found", "items": ["organ"],
                      "pass": 1, "passes": 3}, 2.0)
    apply_event(job, {"event": "subject", "step": "separate-others", "kind": "found", "items": ["organ", "harp"],
                      "pass": 2, "passes": 3}, 3.0)
    step = job.step("separate-others")
    assert step.subject["kind"] == "heads" and step.finished_subjects == []
    assert step.found["items"] == ["organ", "harp"] and step.found_earlier == ["organ"]
