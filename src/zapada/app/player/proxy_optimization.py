"""Optimizar (TRK-07) desde el controlador del reproductor: encola el proxy de la mezcla actual, lo activa cuando
queda listo y lo descarta cuando la mezcla cambia."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication

from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.audio.mix_pipeline import pitch_scale
from zapada.audio.mix_proxy import STAGE_ID as MIX_PROXY_STAGE
from zapada.audio.mix_proxy import build_arguments, proxy_key
from zapada.works.work import legacy_mix_proxies, mix_proxies, mix_proxy_path


class ProxyOptimizationMixin:
    """The Optimize proxy of PlayerController. The host provides the mix (`_mix_paths`, `_mixer_audio`)."""

    def _init_optimization(self) -> None:
        self._job_queue: JobQueue | None = None
        self._optimize_job = None
        self._optimize_key: str | None = None
        self._active_proxy: tuple[str, Path] | None = None

    def attach_job_queue(self, queue: JobQueue) -> None:
        """La cola donde corre el render del proxy de Optimizar."""
        self._job_queue = queue
        queue.job_finished.connect(self._on_job_finished)

    def current_proxy_key(self) -> str:
        speed, pitch, is_coupled = self._mixer_audio()
        return proxy_key(self._mixer_gains(), speed, pitch, is_coupled, self._manifest_stamp, self._mixer_pans(),
                         self._mixer_eqs())

    def is_optimized(self) -> bool:
        """Suena el proxy de Optimizar (la mezcla ya renderizada) en lugar de la mezcla en vivo."""
        return self._active_proxy is not None

    def start_optimize(self) -> bool:
        """Renderiza la mezcla actual a un proxy (trabajo de CPU con progreso y cancelación en el panel de trabajos) y
        al terminar la reproduce desde ahí: `optimize_ready`. Si ese proxy ya existe, se usa enseguida. Devuelve False
        si no hay nada que optimizar (sin pistas, sin cola, o suena el original) o si suena el audio MIDI de las partes
        (Optimizar renderiza las pistas grabadas), también el de las líneas hermanas de una línea no limpia."""
        if self._job_queue is None or self._mix_paths is None or not self._is_mix_loaded or self.is_original_active():
            return False
        if self.is_part_midi_wanted() or self.needs_line_fallback():
            return False
        key = self.current_proxy_key()
        if self._active_proxy is not None and self._active_proxy[0] == key:
            return True
        path = mix_proxy_path(self._mix_paths.root, self._work_id, key)
        if path.is_file():
            self._activate_proxy(key, path)
            return True
        if self._optimize_job is not None and self._optimize_key == key:
            return True
        self._cancel_optimize_job()
        speed, pitch, is_coupled = self._mixer_audio()
        arguments = build_arguments(self._mix_paths.root, path, speed, pitch, is_coupled, self._source_gains(),
                              self._source_pans(), self._source_eqs())
        label = QCoreApplication.translate("Player", "Optimize the mix")
        self._optimize_key = key
        self._optimize_job = self._job_queue.enqueue(label, arguments, self._mix_paths.root, MIX_PROXY_STAGE)
        return True

    def _on_job_finished(self, job) -> None:
        if job is not self._optimize_job:
            return
        key, self._optimize_job, self._optimize_key = self._optimize_key, None, None
        if job.status == JobStatus.FAILED:
            self._report_error(job.error)
        path = mix_proxy_path(self._mix_paths.root, self._work_id, key)
        if job.status == JobStatus.DONE and key == self.current_proxy_key() and path.is_file():
            self._activate_proxy(key, path)
        else:
            self.optimize_stopped.emit()

    def _activate_proxy(self, key: str, path: Path) -> None:
        speed, pitch, is_coupled = self._mixer_audio()
        self._active_proxy = (key, path)
        self.track_mixer.send("proxy", str(path), pitch_scale(pitch) if is_coupled else speed)
        for other in (*mix_proxies(self._mix_paths.root, self._work_id), *legacy_mix_proxies(self._work_id)):
            if other != path:
                other.unlink(missing_ok=True)
        self.optimize_ready.emit()

    def _cancel_optimize_job(self) -> None:
        job, self._optimize_job, self._optimize_key = self._optimize_job, None, None
        if job is not None and self._job_queue is not None and job.is_active:
            self._job_queue.cancel(job)

    def _invalidate_stale_proxy(self) -> None:
        """Cualquier cambio de la configuración deja viejo al proxy (o al que se está renderizando): se vuelve a la
        mezcla en vivo y se avisa."""
        key = self.current_proxy_key()
        is_stale_job = self._optimize_job is not None and self._optimize_key != key
        is_stale_proxy = self._active_proxy is not None and self._active_proxy[0] != key
        if not is_stale_job and not is_stale_proxy:
            return
        if is_stale_job:
            self._cancel_optimize_job()
        if is_stale_proxy:
            self._active_proxy = None
            self.track_mixer.send("proxy", None, 1.0)
        self.optimize_invalidated.emit()
