"""Obra de banda de punta a punta: cada paso que anuncian las etapas de separación tiene su texto en el panel de
trabajos, y una obra que pasó por la cadena real (separate-stems hasta separate-others, por `zapada-studio`) queda con cada
etapa hecha o "no aplica" con su motivo, y la app la abre (headless).

La obra real se pasa con ZAPADA_E2E_BAND_WORK (se copia a una carpeta temporal: la prueba no toca la original)."""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from zapada.separation import curation
from zapada.works import pipeline
from zapada.app.tasks.jobs import JobQueue
from zapada.app.settings import AppSettings
from zapada.app.tasks.step_labels import GROUP_LABELS, STEP_LABELS
from zapada.works.media import MediaKind
from zapada.works.pipeline import StageStatus
from zapada.works.work import WorkPaths

ENGINE_DIR = Path(__file__).resolve().parent.parent / "engines" / "separation"
sys.path.insert(0, str(ENGINE_DIR))

import separate

BAND_WORK = Path(os.environ.get("ZAPADA_E2E_BAND_WORK", "/nonexistent"))
needs_band_work = pytest.mark.skipif(not (BAND_WORK / "Transcripcion" / "obra.json").is_file(),
                                     reason="hace falta una obra de banda procesada (ZAPADA_E2E_BAND_WORK)")


@pytest.mark.parametrize("plan", [separate.MIX_PLAN, *(split.plan for split in separate.SPLIT_MODELS.values()),
                                  separate.OTHERS_PLAN])
def test_every_separation_step_and_group_has_its_label(plan):
    for planned in plan:
        assert planned.id in STEP_LABELS
        assert planned.group in GROUP_LABELS


@needs_band_work
def test_a_band_work_after_the_whole_chain_has_every_stage_settled_and_opens(qtbot, tmp_path):
    from zapada.app.work.work_view import WorkView

    root = shutil.copytree(BAND_WORK, tmp_path / "obra")
    paths = WorkPaths(root)
    for stage in pipeline.SEPARATION_STEPS:
        state = pipeline.derive_stage_state(paths, stage, MediaKind.AUDIO)
        assert state.status in (StageStatus.DONE, StageStatus.NOT_APPLICABLE), stage
        assert state.status == StageStatus.DONE or state.reason, stage
    if pipeline.derive_stage_state(paths, "separate-others", MediaKind.AUDIO).status == StageStatus.DONE:
        manifest = json.loads(paths.curation_file.read_text(encoding="utf-8"))
        assert manifest["version"] == curation.CURATION_VERSION
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    view = WorkView(JobQueue(), settings)
    qtbot.addWidget(view)
    view.resize(1280, 800)
    view.open_work(root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running and bool(view.roll.layers), timeout=30000)
    assert view.actions_panel.separate_button.isHidden()
    view.shutdown()
