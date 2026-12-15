"""What Reprocess and "Complete what is missing" plan for a work made by older versions: the whole closure of outdated,
missing and dependent steps in dependency order, and never a step whose inputs are outdated before those inputs."""
import pytest

from zapada.works import pipeline, step_versions
from zapada.works.media import MediaKind
from zapada.works.pipeline import OUTDATED_FORMAT, StageState, StageStatus
from zapada.works.step_versions import OUTDATED_STEP_VERSION, StepReport
from zapada.works.work import WorkPaths

DONE, MISSING, OUTDATED = StageStatus.DONE, StageStatus.MISSING, StageStatus.OUTDATED

# A work made by 0.3.2: the curation in a format no longer read, no notes, chords or sections.
WORK_OF_0_3_2 = {"curate-stems": (OUTDATED, OUTDATED_FORMAT), "separate-others": (OUTDATED, OUTDATED_FORMAT),
                 "transcribe-tracks": (MISSING, ""), "chords": (MISSING, ""), "structure": (MISSING, "")}
# A work made before 0.3.0: older tracks, steps of older versions, a separation it never ran.
WORK_BEFORE_0_3_0 = {"separate-stems": (OUTDATED, "input-changed"), "analyze": (OUTDATED, OUTDATED_STEP_VERSION),
                     "beats": (OUTDATED, OUTDATED_STEP_VERSION), "curate-stems": (OUTDATED, OUTDATED_FORMAT),
                     "separate-vocals": (OUTDATED, "input-changed"), "separate-drums": (MISSING, ""),
                     "separate-others": (OUTDATED, OUTDATED_FORMAT), "analyze-tracks": (MISSING, ""),
                     "transcribe-tracks": (MISSING, ""), "chords": (MISSING, ""), "structure": (MISSING, ""),
                     "lyrics": (StageStatus.NOT_APPLICABLE, "")}


def stage_states(changes: dict) -> dict[str, StageState]:
    states = {stage.id: StageState(stage.id, DONE) for stage in pipeline.STAGES}
    states["score"] = StageState("score", MISSING)
    for stage, (status, reason) in changes.items():
        states[stage] = StageState(stage, status, outdated_reason=reason)
    return states


@pytest.fixture
def reports_of(monkeypatch):
    """Makes `report_steps` answer the states given, as the Work panel would list them."""
    def use(changes: dict) -> None:
        states = stage_states(changes)
        reports = [StepReport(stage, states[stage].status, None, "", states[stage].outdated_reason, "",
                              pipeline.STAGES_BY_ID[stage].is_on_demand)
                   for stage in step_versions.STEP_VERSIONS]
        monkeypatch.setattr(step_versions, "report_steps", lambda paths, kind=MediaKind.VIDEO: reports)
    return use


def test_what_reads_a_step_is_downstream_of_it():
    assert pipeline.downstream_stages("structure") == set()
    assert pipeline.downstream_stages("lyrics") == {"structure"}
    assert pipeline.downstream_stages("separate-vocals") >= {"lyrics", "structure", "transcribe-tracks",
                                                             "analyze-tracks"}
    assert {"separate-vocals", "separate-others", "transcribe-tracks", "chords", "structure", "analyze-tracks",
            "score"} <= pipeline.downstream_stages("curate-stems")
    assert not {"analyze", "beats", "separate-stems"} & pipeline.downstream_stages("curate-stems")


@pytest.mark.parametrize("changes", [WORK_OF_0_3_2, WORK_BEFORE_0_3_0])
def test_completing_what_is_missing_converges(changes):
    """Running the plan and marking its steps done leaves nothing missing behind an outdated input: a second plan
    is empty (the no-op transcription of a work with an outdated curation never comes back)."""
    states = stage_states(changes)
    plan = pipeline.plan_remaining(states, set())
    assert plan.steps.index("curate-stems") < plan.steps.index("transcribe-tracks")
    for stage in plan.steps:
        states[stage] = StageState(stage, DONE)
    assert pipeline.plan_remaining(states, set()).steps == []
    assert not any(states[stage].status == MISSING for stage in ("transcribe-tracks", "chords", "structure"))


def test_a_missing_step_is_not_offered_while_its_input_is_outdated():
    plan = pipeline.plan_remaining(stage_states(WORK_OF_0_3_2), set())
    assert plan.steps == ["curate-stems", "transcribe-tracks", "chords", "structure"]
    assert pipeline.outdated_inputs("transcribe-tracks", stage_states(WORK_OF_0_3_2), set()) == ["curate-stems"]
    # Once the curation is queued it is not planned again.
    assert pipeline.plan_remaining(stage_states(WORK_OF_0_3_2), {"curate-stems"}).steps == [
        "transcribe-tracks", "chords", "structure"]


def test_reprocess_plans_the_whole_closure_in_dependency_order(tmp_path, reports_of):
    reports_of(WORK_OF_0_3_2)
    closure = step_versions.plan_reprocess(WorkPaths(tmp_path), MediaKind.VIDEO, set())
    assert closure == ["curate-stems", "separate-vocals", "lyrics", "separate-drums", "separate-others",
                       "analyze-tracks", "transcribe-tracks", "chords", "structure"]
    assert step_versions.reprocess_first_steps(closure) == ["curate-stems"]


def test_reprocess_takes_the_input_changed_steps_and_queues_what_needs_no_curation_first(tmp_path, reports_of):
    reports_of(WORK_BEFORE_0_3_0)
    closure = step_versions.plan_reprocess(WorkPaths(tmp_path), MediaKind.VIDEO, set())
    assert closure[:5] == ["separate-stems", "analyze", "beats", "curate-stems", "separate-vocals"]
    assert "lyrics" not in closure and "score" not in closure
    assert step_versions.reprocess_first_steps(closure) == ["separate-stems", "analyze", "beats", "curate-stems"]


def test_reprocess_leaves_out_the_queued_steps_and_keeps_the_dependents_of_the_redone_ones(tmp_path, reports_of):
    reports_of({})
    paths = WorkPaths(tmp_path)
    assert step_versions.plan_reprocess(paths, MediaKind.VIDEO, set()) == []
    after_curation = step_versions.plan_reprocess(paths, MediaKind.VIDEO, {"analyze"}, redone={"curate-stems"})
    assert "curate-stems" not in after_curation and "analyze" not in after_curation
    assert after_curation[0] == "separate-vocals" and after_curation[-1] == "structure"


def test_reprocess_with_only_some_outdated_steps_chosen(tmp_path, reports_of):
    reports_of({"beats": (OUTDATED, OUTDATED_STEP_VERSION), "lyrics": (OUTDATED, OUTDATED_STEP_VERSION)})
    paths = WorkPaths(tmp_path)
    assert step_versions.plan_reprocess(paths, MediaKind.VIDEO, set()) == ["beats", "lyrics", "structure"]
    assert step_versions.plan_reprocess(paths, MediaKind.VIDEO, set(), chosen={"beats"}) == ["beats"]
