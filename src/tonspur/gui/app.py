"""GUI entry point."""

import logging
import sys

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtWidgets import QApplication

from tonspur.core import i18n
from tonspur.gui import settings, theme
from tonspur.gui.icon import app_icon
from tonspur.gui.theme import Text
from tonspur.gui.window import MainWindow

logger = logging.getLogger(__name__)

QT_SOURCE_LANGUAGE = "en"
"""Qt's own texts (standard dialogs, the menu of a text field) are English."""
QT_CATALOGUES = ("qtbase", "qtmultimedia")

_qt_translators: list[QTranslator] = []


def install_qt_translations(app: QApplication, language: str) -> list[str]:
    """Let Qt's own texts, e.g. "Cancel" in a standard dialog or "Copy" in the menu of a
    text field, follow ``language``. Returns the catalogues that were loaded."""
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


def prepare(app: QApplication) -> None:
    """Fonts, base font, style sheet, icon and Qt's translations; once per application.
    The language is the one chosen for this run (tonspur.core.i18n)."""
    app.setOrganizationName(settings.ORGANIZATION)
    app.setApplicationName(settings.APPLICATION)
    install_qt_translations(app, i18n.language())
    theme.load_fonts()
    app.setFont(theme.font(Text.BODY))
    app.setStyleSheet(theme.STYLESHEET)
    app.setWindowIcon(app_icon())


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    i18n.setup()  # TONSPUR_LANG or the language of Windows
    app = QApplication(sys.argv)
    prepare(app)
    window = MainWindow(settings=settings.user_settings())
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
