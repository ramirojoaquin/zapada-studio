"""PartRenderer scheduling: only the tracks asked for are rendered, what is asked while it runs is merged, and the
loading tracks are reported until their render exists."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from zapada.app.player import part_render
from zapada.app.player.part_render import PartRenderer


class FakeProcess:
    started: list[list[str]] = []

    def __init__(self, parent=None) -> None:
        self.readyReadStandardOutput = _Signal()
        self.finished = _Signal()
        self.errorOccurred = _Signal()

    def start(self, program: str, arguments: list[str]) -> None:
        FakeProcess.started.append(arguments)

    def canReadLine(self) -> bool:
        return False

    def deleteLater(self) -> None:
        pass

    def kill(self) -> None:
        pass

    def waitForFinished(self, milliseconds: int) -> bool:
        return True


class _Signal:
    def connect(self, slot) -> None:
        pass

    def disconnect(self, slot=None) -> None:
        pass


@pytest.fixture
def renderer(qtbot, monkeypatch):
    FakeProcess.started = []
    tracks = ("bass", "guitar", "keys")
    parts = [SimpleNamespace(track=track, sound_id="", instrument="", family="") for track in tracks]
    monkeypatch.setattr(part_render, "QProcess", FakeProcess)
    monkeypatch.setattr(part_render.part_audio, "list_note_parts", lambda root: parts)
    monkeypatch.setattr(part_render.part_audio, "missing_sound_packs", lambda wanted: [])
    renders: dict[str, Path] = {}
    monkeypatch.setattr(part_render.part_audio, "current_renders", lambda root: dict(renders))
    instance = PartRenderer()
    instance.renders = renders
    return instance


def part_arguments(call: list[str]) -> list[str]:
    return [call[index + 1] for index, argument in enumerate(call) if argument == "--part"]


def test_only_the_requested_track_is_rendered_and_reported_as_loading(renderer):
    loading = []
    renderer.loading_changed.connect(loading.append)
    renderer.render(Path("/work"), ["bass"])
    assert part_arguments(FakeProcess.started[0]) == ["bass"]
    assert renderer.loading_tracks() == frozenset({"bass"})
    assert loading[-1] == frozenset({"bass"})


def test_a_track_that_already_has_its_render_is_reported_at_once_without_a_process(renderer):
    renderer.renders["bass"] = Path("/work/bass.wav")
    ready = []
    renderer.rendered.connect(ready.append)
    renderer.render(Path("/work"), ["bass"])
    assert FakeProcess.started == []
    assert ready == [{"bass": Path("/work/bass.wav")}]
    assert renderer.loading_tracks() == frozenset()


def test_tracks_asked_while_it_runs_are_merged_and_shown_as_loading(renderer):
    renderer.render(Path("/work"), ["bass"])
    renderer.render(Path("/work"), ["guitar"])
    renderer.render(Path("/work"), ["keys"])
    assert len(FakeProcess.started) == 1
    assert renderer.loading_tracks() == frozenset({"bass", "guitar", "keys"})
    assert renderer._queued == {"guitar", "keys"}


def test_when_the_process_ends_the_queued_tracks_are_rendered_in_one_more_run(renderer):
    renderer.render(Path("/work"), ["bass"])
    renderer.render(Path("/work"), ["guitar"])
    renderer.renders["bass"] = Path("/work/bass.wav")
    renderer._on_finished(0, None)
    assert len(FakeProcess.started) == 2
    assert part_arguments(FakeProcess.started[1]) == ["guitar"]


def test_asking_for_everything_while_it_runs_wins_over_a_list(renderer):
    renderer.render(Path("/work"), ["bass"])
    renderer.render(Path("/work"), None)
    renderer.render(Path("/work"), ["guitar"])
    assert renderer._queued is None


def test_cancelling_clears_the_loading_tracks_and_the_queue(renderer):
    renderer.render(Path("/work"), ["bass"])
    renderer.render(Path("/work"), ["guitar"])
    renderer.cancel()
    assert renderer.loading_tracks() == frozenset()
    assert renderer._queued == set()
