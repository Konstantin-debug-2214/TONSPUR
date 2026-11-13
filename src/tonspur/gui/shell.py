"""Hands things over to the Windows shell."""

import logging
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QFile, QUrl
from PySide6.QtGui import QDesktopServices

logger = logging.getLogger(__name__)


def _launch(command: str) -> None:
    """Start a program without waiting for it."""
    subprocess.Popen(command)


def move_to_trash(path: Path) -> bool:
    """Move a file to the recycle bin. False if that did not work."""
    return bool(QFile.moveToTrash(str(path)))


def reveal_in_folder(path: Path) -> bool:
    """Open the folder of ``path`` in the Explorer with the file selected.

    If the file is gone, only its folder is opened. False if there is nothing to show
    or the Explorer could not be started.
    """
    if not path.exists():
        if not path.parent.is_dir():
            return False
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
    if sys.platform != "win32":
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
    # The Explorer wants the path quoted on its own, right after "/select,"; an
    # argument list would quote the whole switch. A Windows path holds no quotes.
    try:
        _launch(f'explorer /select,"{path.resolve()}"')
    except OSError:
        logger.exception("Explorer could not be started")
        return False
    return True
