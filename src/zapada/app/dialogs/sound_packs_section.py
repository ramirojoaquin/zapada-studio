"""The "Instrument sounds" block of Settings: one row per sound pack with its size, whether it is downloaded and a
button to download or remove it, and "Download all missing" with the size of what is missing. The downloads go
through the jobs queue (progress in the jobs panel)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from zapada.app.tasks.sound_packs import SoundPackInstaller, format_size, pack_name
from zapada.app.ui import theme
from zapada.app.ui.live_text import translate
from zapada.runtime import sound_downloads


class SoundPackRow(QWidget):
    def __init__(self, pack: sound_downloads.SoundPack, installer: SoundPackInstaller) -> None:
        super().__init__()
        self.pack = pack
        self.installer = installer
        self.setObjectName(f"SoundPack-{pack.id}")
        self.name_label = QLabel(f"{pack_name(pack.id)} ({format_size(pack.size)})")
        self.status_label = QLabel()
        self.status_label.setObjectName("Caption")
        self.button = QPushButton()
        self.button.setObjectName("SoundPackButton")
        self.button.clicked.connect(self._on_clicked)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.name_label)
        layout.addWidget(self.status_label, 1)
        layout.addWidget(self.button)
        self.refresh()

    def refresh(self) -> None:
        is_installing = self.installer.is_installing(self.pack.id)
        is_installed = sound_downloads.is_installed(self.pack)
        if is_installing:
            status = translate("SoundPacks", "Downloading...")
        elif is_installed:
            status = translate("SoundPacks", "Downloaded")
        else:
            status = translate("SoundPacks", "Not downloaded")
        self.status_label.setText(status)
        self.button.setText(translate("SoundPacks", "Remove") if is_installed
                            else translate("SoundPacks", "Download"))
        self.button.setEnabled(not is_installing)

    def _on_clicked(self) -> None:
        if sound_downloads.is_installed(self.pack):
            self.installer.remove(self.pack.id)
        else:
            self.installer.install(self.pack.id)
        self.refresh()


class SoundPacksSection(QWidget):
    def __init__(self, installer: SoundPackInstaller) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_3)
        self.installer = installer
        self.rows = [SoundPackRow(pack, installer) for pack in sound_downloads.load_packs().values()]
        for row in self.rows:
            layout.addWidget(row)
        self.download_all_button = QPushButton()
        self.download_all_button.setObjectName("SoundPacksDownloadAll")
        self.download_all_button.clicked.connect(self._on_download_all)
        layout.addWidget(self.download_all_button, 0, Qt.AlignmentFlag.AlignLeft)
        caption = QLabel(translate("SoundPacks", "Without a pack, the notes sound with the General MIDI instruments."))
        caption.setObjectName("Caption")
        caption.setWordWrap(True)
        layout.addWidget(caption)
        installer.queue.job_changed.connect(self._refresh_rows)
        installer.removed.connect(self._refresh_rows)
        self._refresh_rows()

    def _on_download_all(self) -> None:
        self.installer.install_missing()
        self._refresh_rows()

    def _refresh_rows(self, *_arguments) -> None:
        for row in self.rows:
            row.refresh()
        packs = sound_downloads.load_packs()
        missing = self.installer.missing_pack_ids()
        size = sum(item.size for pack_id in missing for item in sound_downloads.missing_files(packs[pack_id]))
        if missing:
            text = translate("SoundPacks", "Download all missing ({size})").format(size=format_size(size))
        elif any(self.installer.is_installing(pack_id) for pack_id in packs):
            text = translate("SoundPacks", "Downloading...")
        else:
            text = translate("SoundPacks", "All sounds are installed")
        self.download_all_button.setText(text)
        self.download_all_button.setEnabled(bool(missing))
