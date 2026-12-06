"""The language of the interface: Tonspur's own texts (tonspur.core.i18n) and Qt's
texts, e.g. "Cancel" in a standard dialog or "Copy" in the menu of a text field."""

import logging

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtWidgets import QApplication

from tonspur.core import i18n

logger = logging.getLogger(__name__)

QT_SOURCE_LANGUAGE = "en"
"""Qt's own texts are English."""
QT_CATALOGUES = ("qtbase", "qtmultimedia")

_qt_translators: list[QTranslator] = []


def install_qt_translations(app: QApplication, language: str) -> list[str]:
    """Let Qt's own texts follow ``language``; the translations installed before are
    removed. Returns the catalogues that were loaded."""
    for translator in _qt_translators:
        app.removeTranslator(translator)
    _qt_translators.clear()
    QLocale.setDefault(QLocale(language))
    if language == QT_SOURCE_LANGUAGE:
        return []
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    loaded = []
    for catalogue in QT_CATALOGUES:
        translator = QTranslator(app)
        if translator.load(f"{catalogue}_{language}", folder):
            app.installTranslator(translator)
            _qt_translators.append(translator)
            loaded.append(catalogue)
        else:
            logger.warning("No Qt translation %s_%s in %s", catalogue, language, folder)
    return loaded


def switch_language(language: str) -> None:
    """Show every text from now on in ``language``: Tonspur's and Qt's. What the window
    already shows is set anew by the window itself (MainWindow.retranslate)."""
    i18n.set_language(language)
    app = QApplication.instance()
    if isinstance(app, QApplication):
        install_qt_translations(app, language)
