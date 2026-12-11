"""The arguments the app passes to the harmony stages: the structure replaces what was corrected by hand only because
the window already asked; the chords do not carry that argument."""
from __future__ import annotations

from mix_work import make_mix_work

from zapada.app.i18n import install_language
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.structure.document import REPLACE_EDITED_ARGUMENT
from zapada.works.stages import CHORDS_STAGE, SCORE_STAGE, STRUCTURE_STAGE


def test_the_structure_job_replaces_corrected_sections_and_the_chords_job_does_not(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=2.0, tones={"bass": 110.0})
    runner = PipelineRunner(None, None)
    structure = runner.request(paths.root, STRUCTURE_STAGE)
    chords = runner.request(paths.root, CHORDS_STAGE)
    assert structure.arguments[0] == "structure" and structure.arguments.count(REPLACE_EDITED_ARGUMENT) == 1
    assert chords.arguments[0] == "chords" and REPLACE_EDITED_ARGUMENT not in chords.arguments


def test_the_score_draft_texts_follow_the_app_language(tmp_path, qapp):
    paths = make_mix_work(tmp_path / "obra", seconds=2.0, tones={"bass": 110.0})
    runner = PipelineRunner(None, None)
    english = runner.request(paths.root, SCORE_STAGE).arguments
    assert english[english.index("--composer") + 1] == "Automatic draft"
    assert install_language("es")
    try:
        spanish = runner.request(paths.root, SCORE_STAGE).arguments
    finally:
        install_language("en")
    assert spanish[spanish.index("--composer") + 1] == "Borrador automático"
    assert spanish[spanish.index("--right-hand") + 1] == "{part}, mano derecha"
    assert spanish[spanish.index("--left-hand") + 1] == "{part}, mano izquierda"
