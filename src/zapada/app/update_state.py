"""The states of the app's own update, shared by its controller and the windows that show it."""
from __future__ import annotations

from enum import StrEnum


class UpdateState(StrEnum):
    IDLE = "idle"
    CHECKING = "checking"
    UP_TO_DATE = "up-to-date"
    AVAILABLE = "available"
    DOWNLOADING = "downloading"
    READY = "ready"
    CHECK_FAILED = "check-failed"
    DOWNLOAD_FAILED = "download-failed"


# How an available update reaches the person: the app replaces itself, the release page is opened (an installation
# that cannot replace itself, or a release without a valid signature) or the system's package manager does it.
INSTALL_BY_APP = "app"
INSTALL_BY_PAGE = "page"
INSTALL_BY_SYSTEM = "system"
