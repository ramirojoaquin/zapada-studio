"""Video thumbnails of the library: one ffmpeg at a time, and an ffmpeg that cannot start does not stall the rest."""
from PySide6.QtWidgets import QWidget

from zapada.app.library.library_view import LibraryModel
from zapada.app.library.thumbnails import ThumbnailMaker
from zapada.works import library


def video_entry(root):
    video = root / "Video" / "original.mkv"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"")
    return library.WorkEntry(root=root, title=root.name, is_quick=False, duration=10.0, created="", video=video)


def test_an_ffmpeg_that_cannot_start_moves_on_to_the_next_thumbnail(qtbot, tmp_path):
    parent = QWidget()
    qtbot.addWidget(parent)
    maker = ThumbnailMaker(LibraryModel(), parent)
    maker.ffmpeg = str(tmp_path / "missing-ffmpeg")
    entries = [video_entry(tmp_path / "a"), video_entry(tmp_path / "b")]
    maker.request(entries)
    qtbot.waitUntil(lambda: maker.process is None and maker.current is None and not maker.pending, timeout=5000)
    assert not library.partial_thumbnail(library.thumbnail_file(entries[0].paths)).exists()
