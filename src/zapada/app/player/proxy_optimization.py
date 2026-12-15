"""Optimize from the player controller: it queues the proxy of the current mix, switches to it when it is ready
and drops it when the mix changes."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication

from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.audio.mix_pipeline import pitch_scale
from zapada.audio.mix_proxy import build_arguments, proxy_key
from zapada.works.stages import MIX_PROXY_STAGE
from zapada.works.work import mix_proxies, mix_proxy_path


class ProxyOptimizationMixin:
    """The Optimize proxy of PlayerController. The host provides the mix (`_mix_paths`, `_mixer_audio`)."""

    def _init_optimization(self) -> None:
        self._job_queue: JobQueue | None = None
        self._optimize_job = None
        self._optimize_key: str | None = None
        self._active_proxy: tuple[str, Path] | None = None

    def attach_job_queue(self, queue: JobQueue) -> None:
        """The queue where the Optimize proxy render runs."""
        self._job_queue = queue
        queue.job_finished.connect(self._on_job_finished)

    def current_proxy_key(self) -> str:
        speed, pitch, is_coupled = self._mixer_audio()
        return proxy_key({**self._mixer_gains(), **self.live_part_gains()}, speed, pitch, is_coupled,
                         self._manifest_stamp, self._mixer_pans(), self._mixer_eqs(), self._midi_sounds())

    def is_optimized(self) -> bool:
        """The Optimize proxy (the already rendered mix) sounds instead of the live mix."""
        return self._active_proxy is not None

    def start_optimize(self) -> bool:
        """Renders the current mix to a proxy (a CPU job with progress and cancel in the jobs panel) and plays from it
        when done: `optimize_ready`. If that proxy already exists, it is used at once. Returns False if there is
        nothing to optimize (no tracks, no queue, or the original sounds) or if a MIDI audio that is not a track's own
        sounds: that of the sister lines of a line that is not clean, or the rendered transcription. A track with the
        MIDI source is rendered with its MIDI audio."""
        if self._job_queue is None or self._mix_paths is None or not self._is_mix_loaded or self.is_original_playback():
            return False
        if self.needs_line_fallback() or self.is_transcription_wanted():
            return False
        missing = self.live_tracks_without_render()
        if missing:
            self.live_renders_requested.emit(missing)
            return True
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
        gains, pans, eqs = self.current_playback_mix()
        arguments = build_arguments(self._mix_paths.root, path, speed, pitch, is_coupled, gains, pans, eqs)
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
        self._send_live_voice_levels()
        for other in mix_proxies(self._mix_paths.root, self._work_id):
            if other != path:
                other.unlink(missing_ok=True)
        self.optimize_ready.emit()

    def _cancel_optimize_job(self) -> None:
        job, self._optimize_job, self._optimize_key = self._optimize_job, None, None
        if job is not None and self._job_queue is not None and job.is_active:
            self._job_queue.cancel(job)

    def _invalidate_stale_proxy(self) -> None:
        """Any change of the settings makes the proxy (or the one being rendered) stale: it goes back to the live mix
        and reports it."""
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
            self._send_live_voice_levels()
        self.optimize_invalidated.emit()
