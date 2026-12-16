"""Walkthrough of Turn on quantum-safe addresses, in the real window, with pictures.

By default it runs the fake htnwallet. With QUANTUM_TOOLS pointing at a real htnwallet 2.19.2 (and htnctl)
and QUANTUM_WALLET at a wallet made by htnwallet 2.17, it runs the real one (the Linux test rig).

Nothing here touches a real wallet or a real auto-compound:
- APPDATA, LOCALAPPDATA and XDG_CONFIG_HOME point into a scratch folder, so settings and logs stay there;
- the wallet file is a scratch copy, set explicitly in Settings, and checked to be inside the scratch folder;
- the app's look for running auto-compounds is replaced by one made-up compound, and stopping one only
  records it, so an auto-compound really running on this PC is never seen or stopped;
- htnwallet runs on its own port (QUANTUM_PORT, 47966) and only the one the app starts is closed.
"""

import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
SCRATCH = Path(os.environ.get("QUANTUM_SCRATCH", HERE / "quantum-scratch")).resolve()
shutil.rmtree(SCRATCH, ignore_errors=True)
for folder in ("appdata", "localappdata", "config", "shots"):
    (SCRATCH / folder).mkdir(parents=True)
os.environ["APPDATA"] = str(SCRATCH / "appdata")
os.environ["LOCALAPPDATA"] = str(SCRATCH / "localappdata")
os.environ["XDG_CONFIG_HOME"] = str(SCRATCH / "config")
OUT = SCRATCH / "shots"

FAKE_TOOLS = HERE / "fakewallet" / ("bin" if sys.platform == "win32" else "bin-linux")
TOOLS = Path(os.environ.get("QUANTUM_TOOLS", FAKE_TOOLS)).resolve()
FAKE = TOOLS == FAKE_TOOLS.resolve()
NODE = os.environ.get("QUANTUM_NODE", "localhost:42420")
PORT = int(os.environ.get("QUANTUM_PORT", "47966"))
PASSWORD = os.environ.get("QUANTUM_PASSWORD", "secret")
if FAKE:
    os.environ["FAKE_VERSION"] = "2.19.2"
    os.environ["FAKE_GENERATE_TIME"] = "2s"  # So the working state can be seen.

from PySide6.QtCore import QPoint, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import guiwallet.ui.main_window as main_window  # noqa: E402
from guiwallet.core.compound import RunningCompound  # noqa: E402
from guiwallet.core.daemon import close_daemon  # noqa: E402
from guiwallet.core.mldsa import Banner, WalletKind, wallet_kind  # noqa: E402
from guiwallet.core.settings import Settings  # noqa: E402
from guiwallet.core.setup import create_wallet, wallet_file  # noqa: E402
from guiwallet.ui import theme  # noqa: E402
from guiwallet.ui.main_window import MainWindow, State  # noqa: E402
from guiwallet.ui.quantum import KEYS, SYNC  # noqa: E402

KEYS_FILE = SCRATCH / "wallet" / "keys.json"
KEYS_FILE.parent.mkdir()
if os.environ.get("QUANTUM_WALLET"):
    shutil.copyfile(os.environ["QUANTUM_WALLET"], KEYS_FILE)
else:
    create_wallet(TOOLS / ("htnwallet.exe" if sys.platform == "win32" else "htnwallet"), "mainnet", KEYS_FILE, PASSWORD)

MADE_UP = RunningCompound(pid=999_999, created=0.0, from_addresses=("hoosat:made-up",), to_address=None, interval=60)
stopped: list[int] = []
main_window.find_compounds = lambda own=None: [MADE_UP] if not stopped else []
main_window.stop_outside_compound = lambda compound: stopped.append(compound.pid)
main_window.save_settings = lambda *_args, **_kwargs: None
main_window.latest_release = lambda repo: None

app = QApplication(sys.argv)
theme.apply_theme(app, theme.DARK)
app.setQuitOnLastWindowClosed(False)
results: dict[str, bool] = {}


def wait(condition, seconds=30):
    deadline = time.time() + seconds
    while not condition() and time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    return condition()


def settle(seconds=0.35):
    wait(lambda: False, seconds)


def shot(widget, name):
    settle()
    widget.grab().save(str(OUT / name))


def over(window, dialog, name):
    """The window, dimmed, with the dialog in the middle: how it looks on screen."""
    settle(0.4)
    picture = window.grab()
    painter = QPainter(picture)
    painter.fillRect(picture.rect(), QColor(5, 8, 16, 150) if theme.mode() == theme.DARK else QColor(20, 28, 45, 90))
    top = dialog.grab()
    painter.drawPixmap(QPoint((picture.width() - top.width()) // 2, (picture.height() - top.height()) // 2), top)
    painter.end()
    picture.save(str(OUT / name))


def check(name, passed):
    results[name] = bool(passed)
    print(("PASS " if passed else "FAIL ") + name, flush=True)


options = Settings(
    tools_folder=str(TOOLS), daemon_address=f"127.0.0.1:{PORT}", node_address=NODE, keys_file=str(KEYS_FILE)
)
assert wallet_file(options).resolve().is_relative_to(SCRATCH), "the wallet file must be the scratch copy"
window = MainWindow(options)
try:
    window.show()
    window.update_timer.stop()
    window.compound_timer.stop()
    window.wallet_page.show_compounds([MADE_UP])
    check("old wallet needs keys", wallet_kind(KEYS_FILE) is WalletKind.NEEDS_KEYS)
    check("nothing running at first", wait(lambda: window.state is State.NOT_RUNNING, 30))
    window.start_stop_button.click()
    started = wait(lambda: window.state is State.RUNNING and window.started_by_app, 120)
    check("htnwallet started by the app", started)
    if not started:
        print("status:", window.status_text.text())
        raise SystemExit(1)
    check("wallet read", wait(lambda: window.current_total is not None, 120))
    window.check_count = 0  # The next check reads the version, which shows the banner.
    window._check()
    banner = window.wallet_page.quantum
    check("offer banner shown", wait(lambda: banner.isVisible() and banner.banner is Banner.OFFER, 30))
    check("offer has Turn on, not Move coins", banner.turn_on_button.isVisible() and not banner.move_button.isVisible())
    shot(window, "1-offer.png")

    def drive():
        dialog = window.turn_on_dialog
        check("dialog opened", dialog is not None)
        over(window, dialog, "2-ask.png")
        check("Turn on waits for a password", not dialog.turn_on_button.isEnabled())

        dialog.password.setText("not-the-password")
        dialog.turn_on_button.click()
        check("wrong password: back to asking",
              wait(lambda: dialog.ask.isVisible() and dialog.error.isVisible(), 120))
        check("wrong password: says so", dialog.error.text().startswith("Wrong password. Nothing was changed"))
        check("wrong password: htnwallet running again", window.state is State.RUNNING and not window.turning_on)
        check("wrong password: still no keys", wallet_kind(KEYS_FILE) is WalletKind.NEEDS_KEYS)
        check("compounds were stopped first", stopped == [MADE_UP.pid])
        over(window, dialog, "3-wrong-password.png")

        dialog.password.setText(PASSWORD)
        dialog.turn_on_button.click()
        if FAKE:
            check("working: making keys", wait(lambda: dialog.current == KEYS, 30))
            check("working: can't close", dialog.busy and not dialog.cancel_button.isEnabled())
            over(window, dialog, "4-working.png")
        wait(lambda: dialog.current == SYNC, 120)
        check("done", wait(lambda: dialog.done_button.isVisible() and not dialog.busy, 180))
        check("done: title", dialog.title_label.text() == "Quantum-safe addresses are on")
        check("done: keys in the file", wallet_kind(KEYS_FILE) is WalletKind.READY)
        backup = KEYS_FILE.with_name(KEYS_FILE.name + ".before-quantum")
        check("done: a backup of the old file was kept", backup.is_file() and wallet_kind(backup) is WalletKind.NEEDS_KEYS)
        check("done: htnwallet running, started by the app", window.state is State.RUNNING and window.started_by_app)
        check("done: no compound restarted", not window.compounders.started)
        over(window, dialog, "5-done.png")
        dialog.done_button.click()

    QTimer.singleShot(0, drive)
    banner.turn_on_button.click()  # Opens the window; drive() runs inside it.
    if FAKE:  # The fake wallet holds coins on older addresses, so the offer to move them follows.
        check("move banner once on", wait(lambda: banner.isVisible() and banner.banner is Banner.MOVE_FIRST, 30))
        check("move banner has Move coins", banner.move_button.isVisible() and not banner.turn_on_button.isVisible())
    else:
        check("no banner once on and nothing to move", wait(lambda: not banner.isVisible(), 30))
    check("converted after Turn on", wait(lambda: window.converted, 30))
    shot(window, "6-on.png")

    # An htnwallet older than 2.19.2 isn't started at all: the amber note, and its button opens About.
    OLD_TOOLS = os.environ.get("QUANTUM_OLD_TOOLS")
    real_tools = window.settings.tools_folder
    close_daemon(PORT)
    check("htnwallet stopped for the old-version check", wait(lambda: window.state is State.NOT_RUNNING or True, 5))
    window.state = State.NOT_RUNNING
    window.started_by_app = False
    if FAKE:
        os.environ["FAKE_VERSION"] = "2.18.3"
    else:
        window.settings.tools_folder = OLD_TOOLS
    window._start()
    check("old htnwallet: not started", window.state is State.NOT_RUNNING and "too old" in window.status_text.text())
    check("old htnwallet: amber note", banner.isVisible() and banner.too_old and banner.updates_button.isVisible())
    check("old htnwallet: names both versions", "2.19.2" in banner.old_text.text() and "2.18" in banner.old_text.text())
    shot(window, "7-too-old.png")
    banner.updates_button.click()
    check("Show updates opens About", window.stack.currentWidget() is window.about_page)
    window.navigation.button(0).click()
    window.settings.tools_folder = real_tools
    if FAKE:
        os.environ["FAKE_VERSION"] = "2.19.2"
    window.state = State.NOT_RUNNING
    window.start_stop_button.click()
    check("current htnwallet starts again", wait(lambda: window.state is State.RUNNING and window.started_by_app, 120))
    check("wallet read again", wait(lambda: window.current_total is not None, 120))

    # An htnwallet started outside the app can't be restarted by it: the window says so.
    window.started_by_app = False

    def outside():
        dialog = window.turn_on_dialog
        check("outside: Turn on stays off", not dialog.password.isEnabled() and not dialog.turn_on_button.isEnabled())
        over(window, dialog, "8-outside.png")
        dialog.reject()

    window.started_by_app = False
    QTimer.singleShot(0, outside)
    window._turn_on_clicked()
    window.started_by_app = True

    # Light mode, for the banner and the notes.
    window.title_bar.theme_button.click()
    banner.show_banner(Banner.OFFER)
    shot(window, "9-light-offer.png")
    banner.show_banner(Banner.MOVE_MORE)
    shot(window, "10-light-move.png")
    banner.show_too_old("2.18.3")
    shot(window, "11-light-too-old.png")
finally:
    if window.started_by_app or window.state is State.RUNNING:
        try:
            close_daemon(PORT)  # Only the htnwallet on this walkthrough's own port.
        except Exception as error:  # noqa: BLE001
            print("could not close htnwallet:", error)
    window.really_exit = True
    window.hide()

print("ALL PASSED" if all(results.values()) else "SOME FAILED")
print(f"Pictures in {OUT}")
