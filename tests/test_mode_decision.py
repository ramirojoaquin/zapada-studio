"""Confident or doubtful decision of the mode detection and the import wait (IMP-04), without processes: the queue
starts nothing and its clock is a list the test advances."""
from __future__ import annotations

import json

import pytest
from PySide6.QtCore import QSettings

from zapada.app.player.audio_preview import PREVIEW_SECONDS, centered_start
from zapada.app.settings import AppSettings
from zapada.app.tasks.import_session import ImportSession, ModeQuestion, NewWorkRequest
from zapada.app.tasks.jobs import Job, JobQueue, JobStatus, StepStatus
from zapada.app.tasks.mode_decision_dialog import detection_reason, mode_effect
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.step_labels import stage_row_label
from zapada.works import pipeline
from zapada.works.modes import (
    CHOSEN_BY_DETECTION,
    CHOSEN_BY_USER,
    DOUBTFUL_MARGIN,
    GROUP_BAND,
    GROUP_ORCHESTRA,
    GROUP_PIANO,
    MODE_BAND,
    MODE_DETECT,
    MODE_ORCHESTRA,
    MODE_PIANO_SOLO,
    ModeChoice,
    candidate_modes,
    decide_mode,
    read_mode,
)
from zapada.works.work import WorkPaths


def clap(piano: float = 0.0, orchestra: float = 0.0, band: float = 0.0) -> dict[str, float]:
    return {GROUP_PIANO: piano, GROUP_ORCHESTRA: orchestra, GROUP_BAND: band}


@pytest.mark.parametrize(("orchestra", "band", "is_doubtful"), [
    (0.39, 0.61, False),
    (0.41, 0.60, True),
    (0.61, 0.39, False),
    (0.50, 0.50, True),
], ids=["band-outside-the-margin", "band-inside-the-margin", "orchestra-outside-the-margin", "tie"])
def test_the_margin_between_band_and_orchestra_decides_safe_or_doubtful(orchestra, band, is_doubtful):
    choice = decide_mode(clap(orchestra=orchestra, band=band), None)
    assert choice.doubtful is is_doubtful
    assert choice.chosen_by == CHOSEN_BY_DETECTION
    if is_doubtful:
        assert choice.value == MODE_BAND
        assert abs(orchestra - band) < DOUBTFUL_MARGIN


def test_a_confirmed_piano_solo_is_safe():
    shares = {"piano": 0.9, "vocals": 0.02, "bass": 0.02, "drums": 0.01, "guitar": 0.01}
    choice = decide_mode(clap(piano=0.8, orchestra=0.1, band=0.1), shares)
    assert (choice.value, choice.doubtful) == (MODE_PIANO_SOLO, False)
    assert candidate_modes(choice) == (MODE_PIANO_SOLO,)


def test_a_safe_detection_has_only_its_mode_and_a_doubtful_one_offers_band_and_orchestra():
    assert candidate_modes(decide_mode(clap(orchestra=0.9, band=0.1), None)) == (MODE_ORCHESTRA,)
    assert candidate_modes(decide_mode(clap(orchestra=0.45, band=0.55), None)) == (MODE_BAND, MODE_ORCHESTRA)


def test_the_analysis_and_the_separation_serve_both_band_and_orchestra():
    assert pipeline.shared_steps((MODE_BAND, MODE_ORCHESTRA)) == ["separate-stems", "analyze", "curate-stems"]
    assert "score" not in pipeline.shared_steps((MODE_ORCHESTRA, MODE_PIANO_SOLO))


def test_the_preview_plays_the_center_of_the_piece():
    assert centered_start(100.0) == pytest.approx(45.0)
    assert centered_start(6.0) == 0.0
    assert centered_start(0.0) == 0.0
    assert PREVIEW_SECONDS == 10.0


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def session(qtbot, tmp_path, clock, monkeypatch):
    queue = JobQueue(clock=clock)
    monkeypatch.setattr(queue, "_schedule", lambda: None)
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    paths = WorkPaths(tmp_path / "obra")
    paths.transcription_dir.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": "Obra", "kind": "audio"}), encoding="utf-8")
    fetch = queue.enqueue("Import: Obra", ["fetch", "https://example.com/v", str(paths.root)], paths.root, "fetch",
                          work_title="Obra")
    import_session = ImportSession(queue, PipelineRunner(queue, settings),
                                   NewWorkRequest("https://example.com/v", "Obra", False, mode=MODE_DETECT), "Obra",
                                   paths.root, fetch)
    fetch.status = JobStatus.DONE
    import_session.start_pipeline()
    return import_session


def stages(session) -> list[str]:
    return [job.stage for job in session.jobs if job.stage != "fetch"]


def finish_detection(session, choice: ModeChoice):
    pipeline.record_mode(WorkPaths(session.root), choice)
    job = next(job for job in session.jobs if job.stage == "detect-mode")
    job.status = JobStatus.DONE
    session.continue_after(job)
    return job


def test_a_safe_detection_counts_down_and_continues_with_the_detected_mode(session, clock, qtbot):
    finish_detection(session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION))
    assert session.mode_question == ModeQuestion.COUNTDOWN
    assert session.seconds_until_continue == 10
    assert not session.needs_user_decision
    assert session.is_active and session.has_follow_up
    clock.now += 4.5
    session.tick_countdown()
    assert session.mode_question == ModeQuestion.COUNTDOWN and session.seconds_until_continue == 6
    assert stages(session) == ["detect-mode", "analyze"]
    clock.now += 6
    qtbot.waitUntil(lambda: session.mode_question == ModeQuestion.NONE, timeout=1000)
    assert stages(session)[-2:] == ["separate-stems", "curate-stems"]
    assert read_mode(pipeline.read_work_document(WorkPaths(session.root))).chosen_by == CHOSEN_BY_DETECTION


def test_asking_to_change_the_mode_stops_the_countdown(session, clock, qtbot):
    finish_detection(session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION))
    session.request_mode_change()
    assert session.mode_question == ModeQuestion.CHOOSING and session.needs_user_decision
    clock.now += 3600
    session.tick_countdown()
    assert session.mode_question == ModeQuestion.CHOOSING
    assert stages(session) == ["detect-mode", "analyze"]
    session.choose_mode(MODE_PIANO_SOLO)
    assert stages(session)[-4:] == ["transcribe-audio", "score", "separate-stems", "curate-stems"]


def test_the_countdown_cannot_be_stopped_when_it_is_not_running(session):
    session.request_mode_change()
    assert session.mode_question == ModeQuestion.NONE


def test_accepting_the_detected_mode_keeps_it_as_a_detection(session):
    finish_detection(session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION))
    session.accept_detected_mode()
    assert session.mode_question == ModeQuestion.NONE
    assert stages(session)[-2:] == ["separate-stems", "curate-stems"]
    assert read_mode(pipeline.read_work_document(WorkPaths(session.root))).chosen_by == CHOSEN_BY_DETECTION


def test_accepting_a_doubtful_detection_records_the_provisional_mode_as_the_users(session):
    finish_detection(session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, doubtful=True))
    session.accept_detected_mode()
    assert session.mode_question == ModeQuestion.NONE
    stored = read_mode(pipeline.read_work_document(WorkPaths(session.root)))
    assert (stored.value, stored.chosen_by, stored.doubtful) == (MODE_BAND, CHOSEN_BY_USER, False)


def test_accepting_without_a_question_does_nothing(session):
    session.accept_detected_mode()
    assert stages(session) == ["detect-mode", "analyze"]


def test_changing_the_detected_mode_records_the_users_choice(session):
    finish_detection(session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION))
    session.choose_mode(MODE_ORCHESTRA)
    assert session.mode_question == ModeQuestion.NONE
    assert stages(session)[-4:] == ["transcribe-audio", "score", "separate-stems", "curate-stems"]
    stored = read_mode(pipeline.read_work_document(WorkPaths(session.root)))
    assert (stored.value, stored.chosen_by) == (MODE_ORCHESTRA, CHOSEN_BY_USER)


@pytest.mark.parametrize(("mode", "is_doubtful", "scores", "expected"), [
    (MODE_BAND, False, {"clap": {"piano": 0.05, "orchestra": 0.1, "many": 0.85}}, "85 % band against 10 % orchestra"),
    (MODE_ORCHESTRA, False, {"clap": {"piano": 0.0, "orchestra": 0.9, "many": 0.1}},
     "90 % orchestra against 10 % band"),
    (MODE_PIANO_SOLO, False, {"clap": {"piano": 0.8, "orchestra": 0.1, "many": 0.1}, "stem_shares": {"piano": 0.92}},
     "80 % confidence). After separating a short excerpt, the piano carries 92 % of the sound."),
    (MODE_BAND, True, {"clap": {"piano": 0.0, "orchestra": 0.45, "many": 0.55}}, "55 % like a band and 45 % like an "
                                                                                 "orchestra"),
], ids=["band", "orchestra", "solo-piano", "doubtful"])
def test_the_reason_quotes_what_the_detection_measured(mode, is_doubtful, scores, expected):
    assert expected in detection_reason(mode, is_doubtful, scores)


def test_without_scores_there_is_no_reason_to_give():
    assert detection_reason(MODE_BAND, False, {}) == ""


@pytest.mark.parametrize("mode", [MODE_PIANO_SOLO, MODE_BAND, MODE_ORCHESTRA])
def test_every_mode_says_what_it_does(mode):
    assert mode_effect(mode)


def test_a_doubtful_detection_asks_and_does_not_continue_on_its_own(session, clock, qtbot):
    with qtbot.waitSignal(session.mode_question_raised, timeout=1000):
        finish_detection(session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, doubtful=True))
    assert session.mode_question == ModeQuestion.DOUBTFUL
    clock.now += 3600
    assert session.mode_question == ModeQuestion.DOUBTFUL
    assert stages(session) == ["detect-mode", "analyze", "separate-stems", "curate-stems"]
    session.choose_mode(MODE_BAND)
    assert stages(session) == ["detect-mode", "analyze", "separate-stems", "curate-stems"]
    stored = read_mode(pipeline.read_work_document(WorkPaths(session.root)))
    assert (stored.value, stored.chosen_by, stored.doubtful) == (MODE_BAND, CHOSEN_BY_USER, False)


def test_a_doubtful_detection_queues_the_shared_steps_that_were_not_queued(session):
    analyze = next(job for job in session.jobs if job.stage == "analyze")
    session.jobs.remove(analyze)
    finish_detection(session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, doubtful=True))
    assert stages(session) == ["detect-mode", "separate-stems", "analyze", "curate-stems"]


def test_choosing_without_a_question_does_nothing(session):
    session.choose_mode(MODE_ORCHESTRA)
    assert "mode" not in pipeline.read_work_document(WorkPaths(session.root))


def test_a_retried_detection_waits_for_its_result_again(session):
    job = next(job for job in session.jobs if job.stage == "detect-mode")
    job.status = JobStatus.FAILED
    session.continue_after(job)
    assert not session.has_follow_up
    session.retry(job)
    retried = next(job for job in session.jobs if job.stage == "detect-mode")
    assert retried is not job
    assert session.has_follow_up
    finish_detection(session, ModeChoice(MODE_ORCHESTRA, CHOSEN_BY_DETECTION))
    assert session.mode_question == ModeQuestion.COUNTDOWN


def row_labels(session) -> list[str]:
    return [row.label for row in session.rows()]


def test_the_list_announces_the_whole_import_from_the_start(session):
    assert session.expected_stages == pipeline.announced_steps(MODE_DETECT)
    assert row_labels(session)[-2:] == [stage_row_label("transcribe-tracks"), stage_row_label("score")]
    assert [row.status for row in session.rows()][-2:] == [StepStatus.PENDING] * 2


def test_a_piano_decision_replaces_the_announcement_with_the_real_steps(session):
    finish_detection(session, ModeChoice(MODE_PIANO_SOLO, CHOSEN_BY_DETECTION))
    session.accept_detected_mode()
    assert session.expected_stages == ["separate-vocals", "separate-drums", "separate-others"]
    assert stages(session)[-4:] == ["transcribe-audio", "score", "separate-stems", "curate-stems"]
    assert stage_row_label("transcribe-tracks") not in row_labels(session)


def finish_curation(session) -> Job:
    job = next(job for job in session.jobs if job.stage == "curate-stems")
    job.status = JobStatus.DONE
    session.continue_after(job)
    return job


def test_the_separation_of_a_doubtful_work_waits_for_the_mode_before_queuing_what_follows(session, monkeypatch):
    queried = []
    monkeypatch.setattr(pipeline, "steps_after_separation",
                        lambda paths, wants_lyrics=True: queried.append(paths) or ["separate-vocals"])
    finish_detection(session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, doubtful=True))
    finish_curation(session)
    assert queried == [] and "separate-vocals" not in stages(session)
    assert session.has_follow_up
    session.choose_mode(MODE_ORCHESTRA)
    assert len(queried) == 1
    assert stages(session)[-1] == "separate-vocals"


def test_the_curation_of_a_decided_work_queues_what_follows_at_once(session, monkeypatch):
    monkeypatch.setattr(pipeline, "steps_after_separation", lambda paths, wants_lyrics=True: ["separate-drums"])
    finish_detection(session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION))
    session.accept_detected_mode()
    finish_curation(session)
    assert stages(session)[-1] == "separate-drums"
    assert session.expected_stages == []


def test_a_band_decision_replaces_the_announcement_with_the_separation_steps(session):
    finish_detection(session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION))
    session.accept_detected_mode()
    assert "separate-stems" in stages(session)
    assert set(session.expected_stages) == set(pipeline.announced_steps(MODE_BAND)) - set(stages(session))
    assert "transcribe-tracks" in session.expected_stages


def test_the_overall_bar_never_goes_backwards(session):
    analyze = next(job for job in session.jobs if job.stage == "analyze")
    analyze.status = JobStatus.DONE
    before = session.overall_fraction()
    finish_detection(session, ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION))
    session.accept_detected_mode()
    assert session.overall_fraction() >= before
