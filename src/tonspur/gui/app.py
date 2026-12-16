"""GUI entry point."""

import logging
import sys

from PySide6.QtWidgets import QApplication

from tonspur.core import i18n
from tonspur.core.about import app_version
from tonspur.gui import settings, theme
from tonspur.gui.icon import app_icon
from tonspur.gui.language import install_qt_translations
from tonspur.gui.theme import Text
from tonspur.gui.window import MainWindow

logger = logging.getLogger(__name__)

__all__ = ["install_qt_translations", "main", "prepare"]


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
    if sys.argv[1:] == ["--version"]:
        # For scripts and packaging/smoke_test.py: the version the info field shows, on
        # stdout, without a window. Started without a console and without redirection
        # there is no stdout (sys.stdout is None), and nothing is shown.
        if sys.stdout is not None:
            print(f"tonspur-gui {app_version()}")
        return 0
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    user_settings = settings.user_settings()
    # TONSPUR_LANG, else the language chosen in the settings, else that of Windows.
    i18n.setup(settings.load_language(user_settings))
    app = QApplication(sys.argv)
    prepare(app)
    window = MainWindow(settings=user_settings)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
