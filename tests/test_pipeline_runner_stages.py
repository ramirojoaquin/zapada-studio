"""Los argumentos que la app le pasa a las etapas de armonía: la estructura reemplaza lo corregido a mano solo porque
la ventana ya preguntó; los acordes no llevan ese argumento."""
from __future__ import annotations

from mix_work import make_mix_work

from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.structure.document import REPLACE_EDITED_ARGUMENT
from zapada.works.stages import CHORDS_STAGE, STRUCTURE_STAGE


def test_the_structure_job_replaces_corrected_sections_and_the_chords_job_does_not(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=2.0, tones={"bass": 110.0})
    runner = PipelineRunner(None, None)
    structure = runner.request(paths.root, STRUCTURE_STAGE)
    chords = runner.request(paths.root, CHORDS_STAGE)
    assert structure.arguments[0] == "structure" and structure.arguments.count(REPLACE_EDITED_ARGUMENT) == 1
    assert chords.arguments[0] == "chords" and REPLACE_EDITED_ARGUMENT not in chords.arguments
