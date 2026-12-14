"""Every step the Steps panel can list has its group, its name, its gerund and its description, so a new stage cannot
reach the interface without the texts that explain it."""
from __future__ import annotations

from zapada.app.tasks.step_labels import (
    ACTIVE_STAGE_LABELS,
    GROUP_LABELS,
    STAGE_DESCRIPTIONS,
    STAGE_GROUPS,
    STAGE_LABELS,
    stages_by_group,
)
from zapada.works.stages import FETCH_STAGE
from zapada.works.step_versions import STEP_VERSIONS

LISTED_STAGES = [FETCH_STAGE, *STEP_VERSIONS]


def test_every_listed_stage_has_a_group_a_label_a_gerund_and_a_description():
    missing = {stage: [name for name, table in (("group", STAGE_GROUPS), ("label", STAGE_LABELS),
                                                ("gerund", ACTIVE_STAGE_LABELS), ("description", STAGE_DESCRIPTIONS))
                       if stage not in table]
               for stage in LISTED_STAGES}
    assert {stage: names for stage, names in missing.items() if names} == {}


def test_every_group_of_a_stage_has_a_label_and_the_four_come_in_order():
    assert set(STAGE_GROUPS.values()) == set(GROUP_LABELS)
    assert list(GROUP_LABELS) == ["prepare", "separate", "listen", "transcribe"]


def test_stages_come_under_their_group_in_the_group_order():
    grouped = stages_by_group(["lyrics", "analyze", "separate-drums", "fetch", "unknown", "separate-stems"])
    assert grouped == [("prepare", ["fetch"]), ("separate", ["separate-drums", "separate-stems"]),
                       ("listen", ["analyze"]), ("transcribe", ["lyrics"])]
