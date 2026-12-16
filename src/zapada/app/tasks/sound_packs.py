"""Instrument sound packs from the app: the offer to download one when a part needs it, the download in the job queue
(`zapada-studio install-sounds <pack>`, with its progress in the jobs panel) and the removal from Settings.

While a pack is not there the part sounds with its General MIDI program (zapada.audio.instrument_sounds); once the job
ends, `installed` tells the work view to render the parts again."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QT_TRANSLATE_NOOP, QObject, Signal

from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.ui.live_text import translate
from zapada.app.ui.toasts import ToastHost
from zapada.runtime import sound_downloads

INSTALL_STAGE = "install-sounds"
MEGABYTE = 1_000_000

# What each pack is called to the person (the manifest names are English data).
PACK_NAMES = {
    "woodwinds": QT_TRANSLATE_NOOP("SoundPacks", "Woodwinds"),
    "brass": QT_TRANSLATE_NOOP("SoundPacks", "Brass"),
    "strings": QT_TRANSLATE_NOOP("SoundPacks", "Strings"),
    "keys-and-mallets": QT_TRANSLATE_NOOP("SoundPacks", "Keys and mallets"),
    "drums": QT_TRANSLATE_NOOP("SoundPacks", "Drums and percussion"),
    "guitar": QT_TRANSLATE_NOOP("SoundPacks", "Guitar"),
    "bass": QT_TRANSLATE_NOOP("SoundPacks", "Electric bass"),
    "double-bass": QT_TRANSLATE_NOOP("SoundPacks", "Double bass"),
    "synth": QT_TRANSLATE_NOOP("SoundPacks", "Synthesizer"),
}


def pack_name(pack_id: str) -> str:
    return translate("SoundPacks", PACK_NAMES[pack_id]) if pack_id in PACK_NAMES else pack_id


def format_size(size: int) -> str:
    return f"{round(size / MEGABYTE)} MB"


class SoundPackInstaller(QObject):
    installed = Signal()
    removed = Signal(str)

    def __init__(self, queue: JobQueue, toasts: ToastHost, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.toasts = toasts
        self._offered: set[str] = set()
        queue.job_finished.connect(self._on_job_finished)

    def is_installing(self, pack_id: str) -> bool:
        return any(job.is_active and job.stage == INSTALL_STAGE and pack_id in job.arguments[1:]
                   for job in self.queue.jobs)

    def install(self, pack_id: str) -> Job | None:
        """Queues the download of a pack; None if it is already there or already coming down."""
        pack = sound_downloads.load_packs()[pack_id]
        if sound_downloads.is_installed(pack) or self.is_installing(pack_id):
            return None
        label = translate("Jobs", "Download instrument sounds: {pack}").format(pack=pack_name(pack_id))
        return self.queue.enqueue(label, [INSTALL_STAGE, pack_id], stage=INSTALL_STAGE)

    def missing_pack_ids(self) -> list[str]:
        """The packs that are neither downloaded nor coming down."""
        return [pack_id for pack_id, pack in sound_downloads.load_packs().items()
                if not sound_downloads.is_installed(pack) and not self.is_installing(pack_id)]

    def install_missing(self) -> Job | None:
        """Queues the download of every missing pack as one job; None if there is none."""
        pack_ids = self.missing_pack_ids()
        if not pack_ids:
            return None
        label = translate("Jobs", "Download instrument sounds")
        return self.queue.enqueue(label, [INSTALL_STAGE, *pack_ids], stage=INSTALL_STAGE)

    def remove(self, pack_id: str) -> None:
        sound_downloads.remove_pack(pack_id)
        self.removed.emit(pack_id)

    def offer(self, pack_ids: list[str]) -> None:
        """A part would sound with a pack that is not downloaded: a notice with the size and a button to download it,
        once per pack and session (meanwhile it sounds as General MIDI)."""
        packs = sound_downloads.load_packs()
        for pack_id in pack_ids:
            if pack_id in self._offered or sound_downloads.is_installed(packs[pack_id]) or self.is_installing(pack_id):
                continue
            self._offered.add(pack_id)
            pack = packs[pack_id]
            text = translate("Jobs", "Not downloaded yet: {pack} ({size}). Until then it sounds as General MIDI.")
            toast = self.toasts.show_message(
                text.format(pack=pack_name(pack_id), size=format_size(pack.size)), "info",
                translate("Jobs", "Download"), self._install_action(pack_id))
            toast.keep_open()

    def _install_action(self, pack_id: str) -> Callable[[], None]:
        def install_pack() -> None:
            self.install(pack_id)
        return install_pack

    def _on_job_finished(self, job: Job) -> None:
        if job.stage == INSTALL_STAGE and job.status == JobStatus.DONE:
            self.installed.emit()
