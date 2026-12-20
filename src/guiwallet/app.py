"""Starts the app."""

import sys

from PySide6.QtCore import QLoggingCategory
from PySide6.QtWidgets import QApplication, QDialog

from guiwallet.core.settings import load_settings, save_settings, settings_path
from guiwallet.core.setup import is_first_launch
from guiwallet.ui.main_window import APP_NAME, MainWindow
from guiwallet.ui.setup_wizard import SetupWizard
from guiwallet.ui.single_instance import SingleInstance
from guiwallet.ui.theme import app_icon, apply_theme


def quiet_qt_logs() -> None:
    """Keep Qt's text input warnings on Linux (Wayland) out of the terminal: they repeat, and users can do
    nothing about them. The QT_LOGGING_RULES environment variable still overrides this."""
    QLoggingCategory.setFilterRules("qt.qpa.wayland.textinput=false")


def main() -> int:
    quiet_qt_logs()
    application = QApplication(sys.argv)
    application.setApplicationName(APP_NAME)
    settings = load_settings()
    apply_theme(application, settings.theme)
    application.setWindowIcon(app_icon())
    # Closing the window may only minimize it to the tray, so the app decides when to exit.
    application.setQuitOnLastWindowClosed(False)
    instance = SingleInstance(settings_path().parent)
    if not instance.claim():
        return 0  # Already open: that copy has been asked to show its window.
    shown: dict = {}

    def show_existing() -> None:
        if "window" in shown:
            shown["window"].show_from_tray()
        elif "wizard" in shown:
            shown["wizard"].raise_()
            shown["wizard"].activateWindow()

    instance.on_show_requested(show_existing)
    action, process, node = None, None, None
    if is_first_launch():
        # Shown once: finishing it saves the settings, and saved settings mean it isn't the first launch.
        wizard = shown["wizard"] = SetupWizard(None, settings)
        if wizard.exec() != QDialog.DialogCode.Accepted or not wizard.action:
            return 0
        del shown["wizard"]
        action, process, node = wizard.action, wizard.started_process, wizard.started_node
        try:
            save_settings(settings)
        except OSError:
            pass  # The wizard will simply show again next time.
    window = shown["window"] = MainWindow(settings)
    window.show()
    if action:
        window.after_wizard(action, process=process, node=node)
    return application.exec()
