"""The lyrics sung by the synthetic voice from the open work: what the source control of the lead vocals offers (ready,
being made, can be made or why not) and "Make it", which asks for the voice's terms the first time, installs
OpenUtau-Chiaki if it is missing and queues the `sing-lyrics` step (docs/app.md, "Sung by the synthetic voice")."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from zapada.app.dialogs.singing_terms import (
    INSTALL_ADDON_STAGE,
    confirm_singing_terms,
    install_voice_arguments,
    is_voice_install_queued,
)
from zapada.app.mixer.source_chooser import SungOffer
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.ui.live_text import Text, translate
from zapada.runtime import addons
from zapada.singing.availability import SUNG_TRACK, SingingBlock, singing_block
from zapada.works.stages import SING_LYRICS_STAGE
from zapada.works.work import WorkPaths


def block_text(block: SingingBlock) -> Text:
    """Why the lyrics cannot be sung yet, in the current language ("" if they can)."""
    return {
        SingingBlock.NONE: "",
        SingingBlock.NO_LYRICS: lambda: translate("SingingActions", "Transcribe the lyrics first"),
        SingingBlock.NO_NOTES: lambda: translate("SingingActions", "Transcribe the notes of the lead vocals first"),
        SingingBlock.LANGUAGE: lambda: translate("SingingActions",
                                                 "The synthetic voice does not sing the language of these lyrics"),
    }[block]


class SingingActions(QObject):
    """`task_requested` asks to open the progress dialog of the step (the main window handles it)."""

    task_requested = Signal(object)

    def __init__(self, runner: PipelineRunner, queue: JobQueue, settings: AppSettings,
                 parent_widget: QWidget) -> None:
        super().__init__(parent_widget)
        self.runner = runner
        self.queue = queue
        self.settings = settings
        self.parent_widget = parent_widget

    def offers(self, paths: WorkPaths, track_ids: tuple[str, ...], has_sung_track) -> dict[str, SungOffer]:
        """What the voice can do for the lead vocals of the open work (nothing without that track)."""
        if SUNG_TRACK not in track_ids:
            return {}
        if has_sung_track(SUNG_TRACK):
            return {SUNG_TRACK: SungOffer(is_ready=True)}
        if self.queue.active_job(paths.root, SING_LYRICS_STAGE) is not None:
            return {SUNG_TRACK: SungOffer(is_making=True)}
        return {SUNG_TRACK: SungOffer(block_reason=block_text(singing_block(paths)))}

    def make(self, root: Path, title: str) -> bool:
        """Accepting the voice's terms (the first time), queues its install if missing and then the step; False if the
        person declined the terms."""
        if not confirm_singing_terms(self.settings, self.parent_widget):
            return False
        if addons.find_openutau() is None and not is_voice_install_queued(self.queue.jobs):
            # A job without a work holds the ones queued after it: the step waits for the voice.
            self.queue.enqueue(translate("SingingActions", "Install the synthetic voice"), install_voice_arguments(),
                               stage=INSTALL_ADDON_STAGE)
        self.task_requested.emit(self.runner.stage_task(root, SING_LYRICS_STAGE, title))
        return True
