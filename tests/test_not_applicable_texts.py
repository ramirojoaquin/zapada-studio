import pytest

from zapada.app.tasks.pipeline_view import not_applicable_texts
from zapada.works import pipeline

REASONS = sorted(value for name, value in vars(pipeline).items() if name.startswith("REASON_"))


@pytest.mark.parametrize("reason", [reason for reason in REASONS if reason != pipeline.REASON_MIDI_NOTES])
def test_each_not_applicable_reason_has_its_own_text(reason):
    fallback = not_applicable_texts(pipeline.REASON_MIDI_NOTES)
    status, help_text = not_applicable_texts(reason)
    assert status and help_text
    assert (status, help_text) != fallback
