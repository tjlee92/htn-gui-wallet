"""End to end: the app's own windows and code driving a real htnwallet on a throwaway wallet (the Linux rig).

Scenarios, chosen with E2E_SCENARIO:
  converted    a wallet that already has quantum-safe keys: the list, shields, Receive, Add new address,
               and that nothing is sent or moved while an auto-compound runs.
  migrate      a wallet made by htnwallet 2.17 holding real coins: Turn on, coins put on older addresses
               by Send, then Move coins, the whole way, with the app's own windows.
  unconverted  the two prompts before an ordinary address is made.
  manage       a converted wallet holding coins: the Manage addresses window, hiding, the totals, the Send
               all notice, and that nothing is left out until asked.
  onerow       a wallet without the keys: one Add new address gives one row, though htnwallet lists three.
  bigwallet    a wallet without the keys whose scratch copy says it used 75,845 change addresses, as one that
               compounds a lot does: htnwallet refuses the default Turn on, the window explains, and the second try works.
  faults       a converted wallet: htnwallet failing to start for a later send of a Move, and the wallet not
               being readable after every send went through. The sends before each failure are real.

It really sends real HTN between addresses of the throwaway wallet, so run it only on one.
Nothing outside the scratch folder is written, and the app never sees or stops a process that isn't its own:
- APPDATA, LOCALAPPDATA and XDG_CONFIG_HOME point into the scratch folder;
- the wallet is a scratch copy of E2E_WALLET;
- htnwallet runs on E2E_PORT, and only the one the app starts is closed;
- the look for running auto-compounds only keeps the ones this app started.

Environment: E2E_TOOLS (htnwallet and htnctl 2.19.2), E2E_OLD_TOOLS (a folder whose htnwallet is older),
E2E_WALLET, E2E_PASSWORD, E2E_NODE, E2E_PORT, E2E_SCRATCH.
"""

import os
import shutil
import sys
import time
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).parent
SCENARIO = os.environ.get("E2E_SCENARIO", "converted")
SCRATCH = Path(os.environ.get("E2E_SCRATCH", HERE / "e2e-scratch")).resolve()
shutil.rmtree(SCRATCH, ignore_errors=True)
for folder in ("appdata", "localappdata", "config", "shots", "wallet"):
    (SCRATCH / folder).mkdir(parents=True)
os.environ["APPDATA"] = str(SCRATCH / "appdata")
os.environ["LOCALAPPDATA"] = str(SCRATCH / "localappdata")
os.environ["XDG_CONFIG_HOME"] = str(SCRATCH / "config")
OUT = SCRATCH / "shots"

TOOLS = Path(os.environ["E2E_TOOLS"]).resolve()
NODE = os.environ.get("E2E_NODE", "localhost:42420")
PORT = int(os.environ.get("E2E_PORT", "47990"))
PASSWORD = os.environ["E2E_PASSWORD"]  # No default: the throwaway wallets hold real coins.
SOURCE_WALLET = Path(os.environ["E2E_WALLET"])

from PySide6.QtCore import QPoint, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import guiwallet.ui.main_window as main_window  # noqa: E402
from guiwallet.core.commands import wallet_context  # noqa: E402
from guiwallet.core.compound import Compounders  # noqa: E402
from guiwallet.core.address_view import load_view  # noqa: E402
from guiwallet.core.daemon import (  # noqa: E402
    DaemonError, close_daemon, create_address, read_quantum_addresses, read_receive_addresses, read_wallet,
)
from guiwallet.core.mldsa import Banner, WalletKind, is_quantum, older_totals, wallet_kind  # noqa: E402
from guiwallet.core.send import SendRequest  # noqa: E402
from guiwallet.core.settings import Settings  # noqa: E402
from guiwallet.core.setup import wallet_file  # noqa: E402
from guiwallet.core.tools import Tool, find_tool  # noqa: E402
from guiwallet.core.wallet import format_htn_exact  # noqa: E402
from guiwallet.ui import theme  # noqa: E402
from guiwallet.ui.main_window import MainWindow, State  # noqa: E402
from guiwallet.ui.quantum import ShieldMark  # noqa: E402

KEYS_FILE = SCRATCH / "wallet" / "keys.json"
shutil.copyfile(SOURCE_WALLET, KEYS_FILE)

real_find_compounds = main_window.find_compounds
main_window.find_compounds = lambda own=None: [c for c in real_find_compounds(own) if own and c.pid in own]
recorded_stops: list[int] = []
main_window.stop_outside_compound = lambda compound: recorded_stops.append(compound.pid)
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
    settle(0.4)
    picture = window.grab()
    painter = QPainter(picture)
    painter.fillRect(picture.rect(), QColor(5, 8, 16, 150))
    top = dialog.grab()
    painter.drawPixmap(QPoint((picture.width() - top.width()) // 2, (picture.height() - top.height()) // 2), top)
    painter.end()
    picture.save(str(OUT / name))


def check(name, passed):
    results[name] = bool(passed)
    print(("PASS " if passed else "FAIL ") + name, flush=True)


def inside(drive):
    """Run `drive` inside the modal window the next call opens."""
    QTimer.singleShot(0, drive)


options = Settings(tools_folder=str(TOOLS), daemon_address=f"127.0.0.1:{PORT}", node_address=NODE, keys_file=str(KEYS_FILE))
assert wallet_file(options).resolve().is_relative_to(SCRATCH), "the wallet file must be the scratch copy"
window = MainWindow(options)
tool = find_tool(Tool.HTNWALLET, [TOOLS])
context = wallet_context(options)


def start_htnwallet():
    window.start_stop_button.click()
    ok = wait(lambda: window.state is State.RUNNING and window.started_by_app, 180)
    check("htnwallet started by the app", ok)
    if not ok:
        print("status:", window.status_text.text())
        raise SystemExit(1)
    check("wallet read", wait(lambda: window.current_total is not None, 180))


def read_again():
    """Read the wallet and its addresses now, then wait for the figures to land."""
    window.check_count = 0
    window._check()
    wait(lambda: not window.checking, 60)
    settle(0.5)


def send_through_the_app(to_address: str, amount: str, from_address: str | None = None) -> bool:
    """The Send page, Review, the window, Send now: as a person would, with the throwaway wallet's password."""
    page = window.send_page
    window.navigation.button(1).click()
    page.clear()
    page.other_tab.click()
    if from_address:
        page.source.setCurrentIndex(page.source.findData(from_address))
    page.recipient.setText(to_address)
    page.amount.setText(amount)
    if not page.review.isEnabled():
        print("   Review is off:", page.error.text() or "(no message)")
        return False
    outcome = {}

    def drive():
        dialog = app.activeModalWidget()
        dialog.password.setText(PASSWORD)
        dialog.send_button.click()
        wait(lambda: window.waiting_send is not None, 10)
        window._send_now()
        wait(lambda: dialog.outcome is not None, 120)
        outcome["result"] = dialog.outcome
        over(window, dialog, f"send-{amount}.png")
        dialog.accept()

    inside(drive)
    page.review.click()
    result = outcome.get("result")
    print("   send:", result.result.name if result else None, result.message if result else "")
    return bool(result and result.result.name == "SENT")


def spendable_older() -> Decimal:
    snapshot = window.wallet_page.snapshot
    return older_totals(snapshot.balance)[0] if snapshot else Decimal(0)


def pending_older() -> Decimal:
    snapshot = window.wallet_page.snapshot
    return older_totals(snapshot.balance)[1] if snapshot else Decimal(0)


# ---------------------------------------------------------------------------------------------------------
def scenario_converted():
    check("wallet file has the quantum-safe keys", wallet_kind(KEYS_FILE) is WalletKind.READY)
    start_htnwallet()
    read_again()
    check("the app knows the wallet is quantum-safe", wait(lambda: window.converted, 60))
    check("it listed quantum-safe addresses", len(window.quantum_addresses) > 0)
    page = window.wallet_page
    rows = list(page.rows)
    quantum_rows = [a for a in rows if is_quantum(a)]
    older_rows = [a for a in rows if not is_quantum(a)]
    check("Wallet page: quantum-safe addresses first", rows[: len(quantum_rows)] == quantum_rows and bool(quantum_rows))
    in_creation_order = [a for a in window.quantum_addresses if a in quantum_rows]
    check("Wallet page: they're in creation order", quantum_rows[: len(in_creation_order)] == in_creation_order)
    held = {e.address for e in page.snapshot.balance.addresses if e.available + e.pending > 0}
    check("Wallet page: every ordinary address is listed, empty or not", set(window.ordinary_addresses) <= set(older_rows))
    own = set(window.ordinary_addresses) | set(window.quantum_addresses)
    check("Wallet page: no other formats of an address", all(a in own or a in held for a in rows))
    check("Wallet page: a shield before each quantum-safe address", len(page.findChildren(ShieldMark)) == len(quantum_rows))
    shot(window, "converted-1-wallet.png")

    window.navigation.button(2).click()
    receive = window.receive_page
    offered_quantum = [a for a in receive.addresses if is_quantum(a)]
    check("Receive page: quantum-safe addresses first", bool(offered_quantum) and receive.addresses[: len(offered_quantum)] == offered_quantum)
    check("Receive page: a shield on each quantum-safe row", len(receive.findChildren(ShieldMark)) == len(offered_quantum))
    shot(window, "converted-2-receive.png")

    window.navigation.button(1).click()
    send = window.send_page
    send.other_tab.click()
    first = next((i for i in range(1, send.source.count()) if is_quantum(send.source.itemData(i))), None)
    check("Send page: quantum-safe addresses in the From list, with a shield", first == 1 and not send.source.itemIcon(1).isNull())
    shot(window, "converted-3-send.png")
    window.navigation.button(0).click()

    # Add new address: quantum-safe, no prompts.
    before = len(window.quantum_addresses)
    made: dict = {}

    def add():
        dialog = app.activeModalWidget()
        made["intro"] = dialog.intro.text()
        made["quantum"] = dialog.quantum
        dialog.label_box.setText("e2e new quantum")
        over(window, dialog, "converted-4-add.png")
        dialog.add_button.click()
        made["done"] = wait(lambda: dialog.done_button.isVisible(), 60)
        made["address"] = dialog.result_address.text()
        made["shield_line"] = dialog.result_quantum.isVisible()
        over(window, dialog, "converted-5-added.png")
        dialog.done_button.click()

    inside(add)
    window._add_address_clicked()
    check("Add new address: went straight to the window", made.get("quantum") is True and "quantum-safe" in made.get("intro", ""))
    check("Add new address: made an address", made.get("done"))
    check("Add new address: it's quantum-safe", is_quantum(made.get("address", "")))
    check("Add new address: result shows QUANTUM-SAFE", made.get("shield_line") is True)
    read_again()
    check("the new address is listed, last of the quantum-safe ones",
          made["address"] in window.quantum_addresses and window.quantum_addresses[-1] == made["address"]
          and len(window.quantum_addresses) == before + 1)
    new_rows = [a for a in window.wallet_page.rows if is_quantum(a)]
    receiving = [a for a in new_rows if a in window.quantum_addresses]  # Change addresses follow those.
    check("Wallet page lists it after the other receiving ones", bool(receiving) and receiving[-1] == made["address"])

    # While an auto-compound runs: nothing can be reviewed or moved.
    target = window.quantum_addresses[0]
    started = Compounders.launch(tool, context, target, target, 60, PASSWORD)
    window.compounders.add(started)
    window._scan_compounds()
    check("an auto-compound the app started is seen", wait(lambda: len(window.send_page.compounds) == 1, 30))
    window.navigation.button(1).click()
    send.clear()
    send.other_tab.click()
    send.recipient.setText(window.quantum_addresses[1])
    send.amount.setText("0.01")
    settle()
    check("Send: the notice shows", send.notice_holder.isVisible() and send.notice_title.text() == "Stop auto-compound before sending")
    check("Send: Review stays off", not send.review.isEnabled())
    shot(window, "converted-6-send-compound.png")
    send.notice_button.click()
    check("Send: its button stops auto-compound", wait(lambda: not window.send_page.compounds and not send.notice_holder.isVisible(), 40))
    check("Send: Review is on again", send.review.isEnabled())
    check("the process is really gone", wait(lambda: started.tied.process.poll() is not None, 10))

    started = Compounders.launch(tool, context, target, target, 60, PASSWORD)
    window.compounders.add(started)
    window._scan_compounds()
    wait(lambda: len(window.send_page.compounds) == 1, 30)
    window.navigation.button(0).click()
    facts: dict = {}

    def move_window():
        dialog = app.activeModalWidget()
        dialog.password.setText(PASSWORD)
        facts["stop_box"] = dialog.stop_box.isVisible()
        facts["move_off"] = not dialog.move_button.isEnabled()
        over(window, dialog, "converted-7-move-stop-first.png")
        dialog.stop_button.click()
        facts["stopped"] = wait(lambda: not dialog.compounds_running, 40)
        facts["row_shown"] = dialog.compound_row[1].isVisible()
        over(window, dialog, "converted-8-move-stopped.png")
        dialog.reject()

    inside(move_window)
    window._move_clicked()
    check("Move: asks to stop auto-compound first", facts.get("stop_box") is True)
    check("Move: stays off while it runs", facts.get("move_off") is True)
    check("Move: its Stop button stops it", facts.get("stopped") is True and facts.get("row_shown") is True)
    check("Move: no auto-compound left", wait(lambda: not window.send_page.compounds, 20))


# ---------------------------------------------------------------------------------------------------------
def scenario_migrate():
    check("starts as a wallet without the keys", wallet_kind(KEYS_FILE) is WalletKind.NEEDS_KEYS)
    start_htnwallet()
    read_again()
    banner = window.wallet_page.quantum
    check("the offer shows", wait(lambda: banner.isVisible() and banner.banner is Banner.OFFER, 30))
    shot(window, "migrate-1-offer.png")

    # Two older (ordinary) addresses to put coins on later, made the way a person would before turning it on.
    def make_ordinary():
        done = {}

        def add(dialog):
            dialog.add_button.click()
            done["ok"] = wait(lambda: dialog.done_button.isVisible(), 60)
            dialog.done_button.click()

        seen: list[str] = []
        script(
            seen,
            ("NotYetQuantumDialog", lambda d: d._pick("continue")),
            ("SureOrdinaryDialog", lambda d: d._pick("continue")),
            ("AddAddressDialog", add),
        )
        window._add_address_clicked()
        return done.get("ok") and seen == ["NotYetQuantumDialog", "SureOrdinaryDialog", "AddAddressDialog"]

    check("an older address made through the prompts", make_ordinary())
    check("another older address made through the prompts", make_ordinary())

    turned = {}

    def turn_on():
        dialog = window.turn_on_dialog
        # A wrong password first: it must change nothing, and leave no copy of the wallet file behind.
        dialog.password.setText("not-the-password")
        dialog.turn_on_button.click()
        wait(lambda: dialog.ask.isVisible() and dialog.error.isVisible(), 240)
        turned["wrong"] = dialog.error.text()
        turned["copies_after_wrong"] = sorted(p.name for p in KEYS_FILE.parent.glob("keys.json.before-quantum*"))
        dialog.password.setText(PASSWORD)
        over(window, dialog, "migrate-2-turn-on.png")
        dialog.turn_on_button.click()
        wait(lambda: dialog.done_button.isVisible() and not dialog.busy, 240)
        turned["note"] = dialog.backup_note.text() if dialog.backup_note.isVisible() else ""
        over(window, dialog, "migrate-3-turned-on.png")
        dialog.done_button.click()

    inside(turn_on)
    banner.turn_on_button.click()
    check("Turn on finished", wallet_kind(KEYS_FILE) is WalletKind.READY)
    check("a wrong password refused, nothing changed", "Wrong password" in turned.get("wrong", ""))
    check("a wrong password left no copy of the wallet file", turned.get("copies_after_wrong") == [])
    check("it left a backup", KEYS_FILE.with_name("keys.json.before-quantum").is_file())
    check("the done window says which copy it is, and that it holds the seed",
          "keys.json.before-quantum" in turned.get("note", "") and "encrypted seed phrase" in turned.get("note", ""))
    check("only one copy is left", sorted(p.name for p in KEYS_FILE.parent.glob("keys.json.before-quantum*")) == ["keys.json.before-quantum"])
    check("htnwallet is running again", wait(lambda: window.state is State.RUNNING and window.current_total is not None, 180))
    read_again()
    check("the app now treats the wallet as quantum-safe", wait(lambda: window.converted, 60))
    check("it lists quantum-safe addresses", len(window.quantum_addresses) > 0)
    def older_addresses():
        return [a for a in read_receive_addresses(tool, context, PORT) if not is_quantum(a)]

    # htnwallet lists the addresses it has found so far, which can be few just after it starts.
    check("the wallet has older addresses to put coins on", wait(lambda: len(older_addresses()) >= 2, 120))
    older = older_addresses()
    if len(older) < 2:
        raise SystemExit("not enough older addresses to carry on")
    shot(window, "migrate-4-converted.png")

    # Put real coins on two older addresses, through the Send page.
    check("send 0.3 HTN to an older address", send_through_the_app(older[0], "0.3"))
    check("send 0.2 HTN to another older address", send_through_the_app(older[1], "0.2"))
    window.navigation.button(0).click()
    check("older addresses now hold coins (pending at first)",
          wait(lambda: (read_again(), spendable_older() + pending_older() >= Decimal("0.5"))[1], 120))
    check("the banner offers to move them", wait(lambda: banner.isVisible() and banner.banner in (Banner.MOVE_FIRST, Banner.MOVE_MORE), 30))
    shot(window, "migrate-5-move-banner.png")

    # While the coins are still pending the window says nothing can move yet; once they're spendable, it moves them.
    facts: dict = {}

    def early_look():
        dialog = app.activeModalWidget()
        facts["early_can_move"] = dialog.plan.can_move
        facts["early_text"] = dialog.grid.itemAtPosition(0, 1).widget().text()
        over(window, dialog, "migrate-6-move-early.png")
        dialog.reject()

    if spendable_older() == 0:
        inside(early_look)
        window._move_clicked()
        check("Move: while coins are pending it says nothing can move yet", facts.get("early_can_move") is False and "pending" in facts.get("early_text", ""))
    else:
        print("   (the coins were already spendable: the pending view wasn't seen this time)")

    print("   waiting for the coins to become spendable (3 to 4 minutes)...")
    check("the coins become spendable", wait(lambda: (read_again(), spendable_older() >= Decimal("0.5") and pending_older() == 0)[1], 420))
    quantum_before = sum(e.available + e.pending for e in window.wallet_page.snapshot.balance.addresses if is_quantum(e.address))

    result: dict = {}

    def move():
        dialog = app.activeModalWidget()
        result["from_text"] = dialog.grid.itemAtPosition(0, 1).widget().text()
        result["targets"] = [dialog.target.itemData(i) for i in range(dialog.target.count())]
        result["can_move"] = dialog.plan.can_move
        dialog.password.setText(PASSWORD)
        over(window, dialog, "migrate-7-move-ask.png")
        result["button_on"] = dialog.move_button.isEnabled()
        result["target_chosen"] = dialog.target.currentData()
        dialog.move_button.click()
        wait(lambda: dialog.done_button.isVisible() and not dialog.busy, 240)
        result["title"] = dialog.title_label.text()
        result["error"] = dialog.error.text() if dialog.error.isVisible() else ""
        result["done"] = dialog.done_button.isVisible()
        over(window, dialog, "migrate-8-move-done.png")
        dialog.done_button.click()

    inside(move)
    window._move_clicked()
    print("   move window:", result)
    check("Move: the window offered to move the older coins", result.get("can_move") is True and "older address" in result.get("from_text", ""))
    check("Move: the oldest quantum-safe address is suggested", result.get("target_chosen") == window.quantum_addresses[0])
    check("Move: the button was on", result.get("button_on") is True)
    check("Move: finished", result.get("done") is True and result.get("error") == "")
    check("Move: says the coins are quantum-safe", result.get("title") in ("Your coins are quantum-safe", "Most of your coins are quantum-safe"))
    check("older addresses have nothing spendable left", wait(lambda: (read_again(), spendable_older() == 0)[1], 90))
    quantum_after = sum(e.available + e.pending for e in window.wallet_page.snapshot.balance.addresses if is_quantum(e.address))
    # The two sends put 0.5 HTN on older addresses; all of it must show up on quantum-safe ones, less a small fee.
    gained = quantum_after - quantum_before
    print(f"   quantum-safe total: before {quantum_before}, after {quantum_after}, gained {gained}")
    check("the coins arrived on quantum-safe addresses (about 0.5 HTN, less the fee)",
          Decimal("0.4900") <= gained <= Decimal("0.5"))
    check("the banner follows what's left", wait(lambda: (not banner.isVisible()) or pending_older() > 0, 30))
    shot(window, "migrate-9-after.png")


# ---------------------------------------------------------------------------------------------------------
def script(seen, *steps):
    """Drive a run of windows that open one after another. Each step is (the window's class, what to do with it);
    it waits for that window to be the open one, so a slow machine can't make it act on the wrong one."""

    def run(index):
        if index >= len(steps):
            return
        name, action = steps[index]

        def drive():
            if not wait(lambda: type(app.activeModalWidget()).__name__ == name, 30):
                seen.append(f"(no {name})")
                if app.activeModalWidget() is not None:
                    app.activeModalWidget().reject()  # Never leave a window open to hang the run.
                return
            dialog = app.activeModalWidget()
            seen.append(name)
            action(dialog)
            QTimer.singleShot(0, lambda: run(index + 1))

        QTimer.singleShot(0, drive)

    run(0)


def scenario_unconverted():
    check("wallet has no quantum-safe keys", wallet_kind(KEYS_FILE) is WalletKind.NEEDS_KEYS)
    start_htnwallet()
    read_again()
    check("the app treats it as not quantum-safe", not window.converted)

    # 1. "Turn on" on the first notice opens the Turn on window.
    seen: list[str] = []
    script(
        seen,
        ("NotYetQuantumDialog", lambda d: (over(window, d, "unconverted-1-notice.png"), d._pick("turn on"))),
        ("TurnOnDialog", lambda d: (over(window, d, "unconverted-1b-turn-on.png"), d.reject())),
    )
    window._add_address_clicked()
    check("first notice: Turn on opens the Turn on window", seen == ["NotYetQuantumDialog", "TurnOnDialog"])

    # 2. Continue, then "Turn on" on the second prompt.
    seen = []
    script(
        seen,
        ("NotYetQuantumDialog", lambda d: d._pick("continue")),
        ("SureOrdinaryDialog", lambda d: (over(window, d, "unconverted-2-sure.png"), d._pick("turn on"))),
        ("TurnOnDialog", lambda d: d.reject()),
    )
    window._add_address_clicked()
    check("second prompt: Turn on opens the Turn on window", seen == ["NotYetQuantumDialog", "SureOrdinaryDialog", "TurnOnDialog"])

    # 3. Closing a prompt makes nothing.
    before = len(read_receive_addresses(tool, context, PORT))
    seen = []
    script(seen, ("NotYetQuantumDialog", lambda d: d.reject()))
    window._add_address_clicked()
    check("closing the first notice makes no address", seen == ["NotYetQuantumDialog"] and len(read_receive_addresses(tool, context, PORT)) == before)
    seen = []
    script(seen, ("NotYetQuantumDialog", lambda d: d._pick("continue")), ("SureOrdinaryDialog", lambda d: d.reject()))
    window._add_address_clicked()
    check("closing the second prompt makes no address", seen == ["NotYetQuantumDialog", "SureOrdinaryDialog"] and len(read_receive_addresses(tool, context, PORT)) == before)

    # 4. Continue, then "Make ordinary": the window asks for an ordinary address, and makes one.
    made: dict = {}

    def add_window(dialog):
        made["intro"] = dialog.intro.text()
        made["warning"] = dialog.warning.text()
        over(window, dialog, "unconverted-3-add.png")
        dialog.add_button.click()
        made["done"] = wait(lambda: dialog.done_button.isVisible(), 60)
        made["address"] = dialog.result_address.text()
        made["quantum_line"] = dialog.result_quantum.isVisible()
        over(window, dialog, "unconverted-4-added.png")
        dialog.done_button.click()

    seen = []
    script(
        seen,
        ("NotYetQuantumDialog", lambda d: d._pick("continue")),
        ("SureOrdinaryDialog", lambda d: d._pick("continue")),
        ("AddAddressDialog", add_window),
    )
    window._add_address_clicked()
    check("the prompts came in order", seen == ["NotYetQuantumDialog", "SureOrdinaryDialog", "AddAddressDialog"])
    check("the window says it's an ordinary address", "ordinary" in made.get("intro", "") and "won't be quantum-safe" in made.get("warning", ""))
    check("an ordinary address was made", bool(made.get("done")) and made.get("address", "").startswith("hoosat:") and not is_quantum(made["address"]))
    check("no quantum-safe line for it", made.get("quantum_line") is False)
    check("one more address in the wallet", len(read_receive_addresses(tool, context, PORT)) == before + 1)
    shot(window, "unconverted-5-after.png")


def manage(actions, picture):
    """Open Manage addresses with its button, do `actions` in the window, and Save."""
    seen = {}

    def drive():
        dialog = app.activeModalWidget()
        seen["name"] = type(dialog).__name__
        actions(dialog)
        over(window, dialog, picture)
        dialog.save_button.click()

    window.navigation.button(0).click()
    inside(drive)
    window.wallet_page.manage_button.click()
    settle(0.6)
    return seen.get("name") == "ManageAddressesDialog"


def scenario_manage():
    check("wallet file has the quantum-safe keys", wallet_kind(KEYS_FILE) is WalletKind.READY)
    start_htnwallet()
    read_again()
    check("the app knows the wallet is quantum-safe", wait(lambda: window.converted, 60))
    page = window.wallet_page
    check("Manage addresses is on, and the size of Add new address",
          page.manage_button.isEnabled() and page.manage_button.size() == page.add_button.size())
    every = list(page.rows)
    total = window.current_total
    held = {e.address: e.available + e.pending for e in page.snapshot.balance.addresses}
    target = max(held, key=held.get)
    check("the wallet holds coins", held[target] > 0 and total > 0)
    check("nothing hidden to start with", not page.hidden_line.isVisible() and set(window.ordinary_addresses) <= set(every))
    shot(window, "manage-1-all.png")

    check("hide the address with the most coins", manage(lambda d: d.ticks[target].click(), "manage-2-window.png"))
    check("it's gone from the Wallet page", target not in page.rows and len(page.rows) == len(every) - 1)
    check("the note says it's included", page.hidden_line.isVisible() and page.hidden_line.text() == "1 hidden address is included in your balance.")
    check("the total is unchanged", window.current_total == total)
    check("the choice is saved", target in load_view().hidden and load_view().include_hidden)
    shot(window, "manage-3-hidden.png")
    window.navigation.button(2).click()
    check("not offered on Receive", target not in window.receive_page.addresses)
    window.navigation.button(1).click()
    send = window.send_page
    send.clear()
    send.other_tab.click()
    check("not offered in Send's From list", send.source.findData(target) == -1)
    check("no notice before Send all", not send.hidden_holder.isVisible())
    send.send_all.click()
    settle()
    spendable = next(e.available for e in page.snapshot.balance.addresses if e.address == target)
    check("Send all says hidden coins are included",
          send.hidden_holder.isVisible() and send.hidden_text.text().startswith(f"{format_htn_exact(spendable)} HTN"))
    shot(window, "manage-4-send-all.png")
    send.recipient.setText(window.quantum_addresses[0])
    review_seen: dict = {}

    def look_at_review():
        from PySide6.QtWidgets import QLabel

        dialog = app.activeModalWidget()
        review_seen["texts"] = [w.text() for w in dialog.form.findChildren(QLabel)]
        over(window, dialog, "manage-4b-review.png")
        dialog.reject()

    inside(look_at_review)
    send.review.click()
    texts = review_seen.get("texts", [])
    check("the review window shows what Send all covers",
          any(t.startswith("All spendable: ") and t.endswith(" HTN") for t in texts))
    check("the review window says the fee and what they receive",
          any(t.startswith("About ") and "for each of the" in t for t in texts) and "They receive" in texts)
    check("the review window says hidden coins are included",
          "Includes hidden addresses" in texts and any(t.startswith(f"{format_htn_exact(spendable)} HTN of this amount") for t in texts))
    send.clear()

    check("leave hidden addresses out of the totals", manage(lambda d: d.include_box.click(), "manage-5-window.png"))
    check("the sidebar total drops by what's hidden", window.current_total == total - held[target])
    check("the note says it's not included", "not included" in page.hidden_line.text())
    shot(window, "manage-6-not-included.png")

    check("hide empty older addresses too", manage(lambda d: d.older_box.click(), "manage-7-window.png"))
    left = [a for a in page.rows if not is_quantum(a)]
    check("no empty older address is left", all(held.get(a, 0) > 0 for a in left))
    check("the note counts them", page.hidden_line.text().split()[0] == str(len(every) - len(page.rows)))
    shot(window, "manage-8-older-hidden.png")

    def restore(dialog):
        dialog.older_box.click()
        dialog.ticks[target].click()
        dialog.include_box.click()

    check("put everything back", manage(restore, "manage-9-window.png"))
    check("every address is back", list(page.rows) == every and not page.hidden_line.isVisible())
    check("the total is as before", window.current_total == total)


def scenario_bigwallet():
    import json

    assert KEYS_FILE.resolve().is_relative_to(SCRATCH), "only the scratch copy is edited"
    data = json.loads(KEYS_FILE.read_text(encoding="utf-8"))
    # The change chain, as a wallet that has compounded or sent a great deal does. Not the receive chain: htnwallet
    # lists every receive address, and a wallet with 75,845 of them is no real case (the app drew a row each).
    data["lastUsedInternalIndex"] = 75844
    KEYS_FILE.write_text(json.dumps(data), encoding="utf-8")
    before = KEYS_FILE.read_bytes()
    check("starts as a wallet without the keys", wallet_kind(KEYS_FILE) is WalletKind.NEEDS_KEYS)
    start_htnwallet()
    read_again()
    banner = window.wallet_page.quantum
    check("the offer shows", wait(lambda: banner.isVisible() and banner.banner is Banner.OFFER, 30))
    seen = {}

    def turn_on():
        dialog = window.turn_on_dialog
        dialog.password.setText(PASSWORD)
        dialog.turn_on_button.click()
        asked = wait(lambda: dialog.large_notice is not None and dialog.large_notice.isVisible(), 240)
        seen["asked"] = asked
        seen["text"] = dialog.large_notice.text() if asked else dialog.error.text()
        seen["error_shown"] = dialog.error.isVisible()
        seen["file_unchanged"] = KEYS_FILE.read_bytes() == before
        seen["copies"] = sorted(path.name for path in KEYS_FILE.parent.glob("keys.json.before-quantum*"))
        seen["running_again"] = window.state is State.RUNNING
        seen["count"] = dialog.large_count
        over(window, dialog, "bigwallet-1-notice.png")
        if not asked:
            dialog.reject()
            return
        dialog.password.setText(PASSWORD)
        dialog.turn_on_button.click()
        wait(lambda: dialog.done_button.isVisible() and not dialog.busy, 600)
        seen["done_text"] = dialog.done_text.text() if dialog.done_text.isVisible() else ""
        seen["note"] = dialog.backup_note.text() if dialog.backup_note.isVisible() else ""
        over(window, dialog, "bigwallet-2-done.png")
        dialog.done_button.click()

    inside(turn_on)
    banner.turn_on_button.click()
    print("   notice:", seen.get("text"))
    check("htnwallet's refusal became the plain notice", seen.get("asked") and "unusually large" in seen.get("text", ""))
    check("the notice has the figures (about 75,800 addresses, about 10 MB)",
          "about 75,800 addresses" in seen.get("text", "") and "about 10 MB" in seen.get("text", ""))
    check("no raw htnwallet message was shown", not seen.get("error_shown") and "--count" not in seen.get("text", ""))
    check("the first try changed nothing and kept no copy", seen.get("file_unchanged") and seen.get("copies") == [])
    check("htnwallet was running again to ask the question", seen.get("running_again"))
    check("the count htnwallet named was remembered", seen.get("count") == 76345)
    check("the second try finished", wallet_kind(KEYS_FILE) is WalletKind.READY)
    check("the done window names the kept copy", "keys.json.before-quantum" in seen.get("note", ""))
    copies = sorted(path.name for path in KEYS_FILE.parent.glob("keys.json.before-quantum*"))
    check("exactly one copy, byte for byte the wallet from before",
          copies == ["keys.json.before-quantum"] and (KEYS_FILE.parent / copies[0]).read_bytes() == before)
    size = KEYS_FILE.stat().st_size
    print(f"   wallet file is now {size:,} bytes")
    check("the wallet file holds the keys for 76,345 indexes (about 10 MB)", 9_000_000 < size < 12_000_000)
    check("the wallet reads again after the restart", wait(lambda: window.current_total is not None, 300))
    check("htnwallet is running again", window.state is State.RUNNING)
    read_again()
    check("the quantum-safe offer is gone", wait(lambda: not (banner.isVisible() and banner.banner is Banner.OFFER), 30))
    address = create_address(tool, context, PORT, quantum=True)
    check("a quantum-safe address can be made on it", is_quantum(address))
    shot(window, "bigwallet-3-wallet.png")


def scenario_onerow():
    check("wallet has no quantum-safe keys", wallet_kind(KEYS_FILE) is WalletKind.NEEDS_KEYS)
    start_htnwallet()
    read_again()
    page = window.wallet_page
    before = list(page.rows)

    def add(dialog):
        dialog.add_button.click()
        wait(lambda: dialog.done_button.isVisible(), 60)
        add.address = dialog.result_address.text()
        dialog.done_button.click()

    seen: list[str] = []
    script(seen, ("NotYetQuantumDialog", lambda d: d._pick("continue")),
           ("SureOrdinaryDialog", lambda d: d._pick("continue")), ("AddAddressDialog", add))
    window._add_address_clicked()
    check("the prompts came in order", seen == ["NotYetQuantumDialog", "SureOrdinaryDialog", "AddAddressDialog"])
    for _ in range(3):
        settle(5)
        read_again()
    raw = read_wallet(tool, context, PORT, False).balance.addresses
    print(f"   htnwallet's balance lists {len(raw)} rows; the Wallet page {len(page.rows)} (before: {len(before)})")
    check("htnwallet itself lists three formats", len(raw) - len(before) == 3)
    check("the Wallet page adds one row", len(page.rows) == len(before) + 1)
    window.navigation.button(1).click()
    window.send_page.other_tab.click()
    check("Send's From list has one row per address", window.send_page.source.count() == len(page.rows) + 1)
    window.navigation.button(0).click()
    shot(window, "onerow-wallet.png")


# ---------------------------------------------------------------------------------------------------------
# The two stress scenarios need a wallet that stress_fan.py has prepared: many older addresses with a coin each,
# and a pile of coins on one. They send real coins, in many transactions.
import dataclasses  # noqa: E402

import guiwallet.core.move as move_module  # noqa: E402
import guiwallet.core.send as send_module  # noqa: E402
from guiwallet.core.daemon import find_port_owner  # noqa: E402
from guiwallet.core.move import MovePlan  # noqa: E402
from guiwallet.core.send import interrupted_send_message, send_journal_path  # noqa: E402
from guiwallet.core.settings import settings_path  # noqa: E402


def wallet_state():
    """(per-address available+pending for older addresses, the wallet's total including pending)."""
    snapshot = window.wallet_page.snapshot
    older = {e.address: e.available + e.pending for e in snapshot.balance.addresses if not is_quantum(e.address)}
    total = snapshot.balance.available + snapshot.balance.pending
    return older, total


def quantum_total():
    return sum((e.available + e.pending for e in window.wallet_page.snapshot.balance.addresses if is_quantum(e.address)), Decimal(0))


def older_ready(leave_out_the_pile=False):
    """Older addresses holding a spendable coin, in the order the app plans them."""
    snapshot = window.wallet_page.snapshot
    coins = snapshot.coins.by_address if snapshot.coins else {}
    return [e.address for e in snapshot.balance.addresses
            if not is_quantum(e.address) and e.available > 0 and not (leave_out_the_pile and coins.get(e.address, 0) > 3)]


def labels_of(dialog):
    from PySide6.QtWidgets import QLabel
    return [w.text() for w in dialog.findChildren(QLabel) if w.text()]


def run_move(seconds=1500):
    """Open Move, enter the password, press it, wait for the window to finish; return what it said."""
    result = {}

    def drive():
        dialog = app.activeModalWidget()
        result["plan_addresses"] = len(dialog.plan.addresses)
        result["spendable"] = dialog.plan.spendable
        result["can_move"] = dialog.plan.can_move
        dialog.password.setText(PASSWORD)
        result["button_on"] = dialog.move_button.isEnabled()
        dialog.move_button.click()
        wait(lambda: dialog.busy, 10)
        result["ended"] = wait(lambda: not dialog.busy, seconds)
        settle(0.6)
        result["title"] = dialog.title_label.text()
        result["error"] = dialog.error.text() if dialog.error.isVisible() else ""
        result["finished_view"] = dialog.done_button.isVisible()
        result["texts"] = labels_of(dialog)
        over(window, dialog, f"move-{len(list(OUT.iterdir()))}.png")
        (dialog.done_button if dialog.done_button.isVisible() else dialog.cancel_button).click()

    inside(drive)
    window._move_clicked()
    return result


def bring_back_htnwallet():
    """After htnwallet was killed under the app: the app notices, and Start brings it back."""
    window.check_count = 0
    window._check()
    wait(lambda: not window.checking, 60)
    check("the app noticed htnwallet stopped", wait(lambda: window.state is State.NOT_RUNNING, 90))
    start_htnwallet()
    read_again()


def settle_chain(older_before: set, seconds=200):
    """Let the daemon's view catch up after sends, then read it."""
    wait(lambda: False, 5)
    read_again()


def scenario_failmove():
    start_htnwallet()
    read_again()
    ready = older_ready(leave_out_the_pile=True)
    print(f"   older addresses with a spendable coin (not the pile): {len(ready)}")
    check("the wallet has enough older addresses for the failure test", len(ready) >= 14)
    if len(ready) < 14:
        raise SystemExit(1)
    journal = send_journal_path(settings_path())
    selection: list[str] = []
    real_plan = main_window.plan_move
    real_run_send = move_module.run_send
    real_stop = send_module._stop_when_it_cannot_send
    real_batches = move_module.batches
    calls = {"n": 0, "kill_at": None, "broadcast_at": None, "killed": None}

    def narrowed_plan(balance, coins=None):
        plan = real_plan(balance, coins)
        chosen = tuple(a for a in plan.addresses if a in selection)
        spend = sum((e.available for e in balance.addresses if e.address in chosen), Decimal(0))
        return MovePlan(addresses=chosen, spendable=spend, pending=plan.pending, coins=None)

    def injected_run_send(tool_path, arguments, timeout=send_module.SEND_TIMEOUT_SECONDS):
        calls["n"] += 1
        if calls["n"] == calls["kill_at"]:
            owner = find_port_owner(PORT)
            calls["killed"] = owner.pid if owner else None
            print(f"   [injected] killing htnwallet pid {calls['killed']} before send {calls['n']}")
            if owner:
                owner.kill()
                owner.wait(15)
        if calls["n"] == calls["broadcast_at"]:
            print(f"   [injected] stopping send {calls['n']} the moment it says Broadcasting")
            send_module._stop_when_it_cannot_send = lambda line: real_stop(line) or "Broadcasting" in line
        try:
            return real_run_send(tool_path, arguments, timeout)
        finally:
            send_module._stop_when_it_cannot_send = real_stop

    main_window.plan_move = narrowed_plan
    move_module.run_send = injected_run_send
    move_module.batches = lambda addresses, size=2, coins=None: real_batches(addresses, 2)

    # ---- F1: htnwallet dies before the 3rd of 3 sends -------------------------------------------------
    selection[:] = ready[:6]
    older_before, total_before = wallet_state()
    q_before = quantum_total()
    calls.update(n=0, kill_at=3, broadcast_at=None)
    result = run_move()
    print("   F1 window:", result.get("title"), "|", result.get("error"))
    check("F1: the window ended", result.get("ended"))
    check("F1: it says some coins may not have moved", result.get("title") == "Some coins may not have moved")
    check("F1: it says how many sends went through (2 of 3)", "2 of 3 sends went through" in result.get("error", ""))
    check("F1: it says why (htnwallet isn't running)", "isn't running" in result.get("error", "") or "not running" in result.get("error", "").lower())
    check("F1: no send left in the journal (nothing was in flight)", not journal.exists())
    bring_back_htnwallet()
    # A freshly started htnwallet takes a while to see the coins that just arrived: wait for the total to be whole.
    print("   waiting for the restarted htnwallet to see every coin again...")
    wait(lambda: (read_again(), wallet_state()[1] >= total_before - Decimal("0.01"))[1], 300)
    older_after, total_after = wallet_state()
    left = [a for a in selection if older_after.get(a, 0) > 0]
    moved = [a for a in selection if older_after.get(a, 0) == 0]
    print(f"   F1 truth: moved {len(moved)} addresses, {len(left)} still hold coins; total {total_before} -> {total_after}")
    check("F1: truth: the first 4 addresses were emptied", moved == selection[:4])
    check("F1: truth: the last 2 still hold their coins", left == selection[4:])
    check("F1: truth: only fees left the wallet (under 0.01)", Decimal(0) <= total_before - total_after < Decimal("0.01"))
    check("F1: truth: the moved coins arrived on quantum-safe addresses", quantum_total() - q_before >= Decimal("0.9") * sum(older_before[a] for a in moved))

    # ---- F1b: Move again picks up exactly what is left ----------------------------------------------
    calls.update(n=0, kill_at=None, broadcast_at=None)
    result = run_move()
    print("   F1b window:", result.get("title"), "|", result.get("error"))
    check("F1b: moving again finishes", result.get("finished_view") and not result.get("error"))
    check("F1b: it only offered what was left", result.get("plan_addresses") == 2)
    read_again()
    older_after, total_after2 = wallet_state()
    check("F1b: truth: all six addresses are empty now", all(older_after.get(a, 0) == 0 for a in selection))

    # ---- F2: a send is cut off the moment it says "Broadcasting" (the app can't know if it went) --------
    selection[:] = [a for a in older_ready(leave_out_the_pile=True) if a not in selection][:6]
    older_before, total_before = wallet_state()
    q_before = quantum_total()
    calls.update(n=0, kill_at=None, broadcast_at=2)
    result = run_move()
    print("   F2 window:", result.get("title"), "|", result.get("error"))
    check("F2: the window ended", result.get("ended"))
    check("F2: it says some coins may not have moved", result.get("title") == "Some coins may not have moved")
    check("F2: it does not claim it all went through", "1 of 3 sends went through" in result.get("error", ""))
    check("F2: it tells the person to check before trying again",
          any(word in result.get("error", "").lower() for word in ("check", "may have")))
    note = interrupted_send_message(journal)
    check("F2: the next start would warn about the unfinished send", bool(note))
    print("   F2 warning at next start:", note)
    wait(lambda: False, 10)
    read_again()
    older_after, total_after = wallet_state()
    moved = [a for a in selection if older_after.get(a, 0) == 0]
    left = [a for a in selection if older_after.get(a, 0) > 0]
    print(f"   F2 truth: moved {len(moved)} of 6: {[selection.index(a) for a in moved]}; total {total_before} -> {total_after}")
    check("F2: truth: the first two addresses (send 1) moved", set(selection[:2]) <= set(moved))
    check("F2: truth: the last two (send 3) were never touched", set(selection[4:]) <= set(left))
    print(f"   F2 truth: the cut-off send (addresses 3 and 4) {'DID' if set(selection[2:4]) <= set(moved) else 'did NOT'} go through")
    check("F2: truth: only fees left the wallet", Decimal(0) <= total_before - total_after < Decimal("0.01"))
    # What a person does next: Move again. It must finish and leave nothing behind.
    calls.update(n=0, kill_at=None, broadcast_at=None)
    result = run_move()
    print("   F2b window:", result.get("title"), "|", result.get("error"))
    check("F2b: moving again finishes", result.get("finished_view") and not result.get("error"))
    read_again()
    older_after, total_after2 = wallet_state()
    check("F2b: truth: all six addresses are empty", all(older_after.get(a, 0) == 0 for a in selection))
    check("F2b: truth: only fees left the wallet", Decimal(0) <= total_before - total_after2 < Decimal("0.01"))

    main_window.plan_move = real_plan
    move_module.run_send = real_run_send
    move_module.batches = real_batches


def scenario_bigmove():
    """More older addresses than fit in one send, and one address holding far more coins than fit in one."""
    start_htnwallet()
    read_again()
    leave_pile = bool(os.environ.get("E2E_LEAVE_PILE"))
    ready = older_ready(leave_out_the_pile=leave_pile)
    if leave_pile:
        # Move everything except the one address that holds many coins.
        real_plan = main_window.plan_move
        keep = set(ready)

        def without_the_pile(balance, coins=None):
            plan = real_plan(balance, coins)
            chosen = tuple(a for a in plan.addresses if a in keep)
            spend = sum((e.available for e in balance.addresses if e.address in chosen), Decimal(0))
            return MovePlan(addresses=chosen, spendable=spend, pending=plan.pending, coins=None)

        main_window.plan_move = without_the_pile
    snapshot = window.wallet_page.snapshot
    counts = snapshot.coins.by_address if snapshot.coins else {}
    piles = [a for a in ready if counts.get(a, 0) > move_module.MAX_COINS_PER_SEND]
    biggest = max(counts.values(), default=0)
    older_before, total_before = wallet_state()
    q_before = quantum_total()
    ordinary = [a for a in ready if a not in piles]
    spendable = sum((e.available for e in snapshot.balance.addresses if e.address in set(ordinary)), Decimal(0))
    print(f"   older addresses with a spendable coin: {len(ready)} ({len(piles)} hold too many coins for one send); "
          f"the most coins on one address: {biggest}; total {total_before}; to move now {spendable}")
    check("there are more older addresses than one send can take", len(ordinary) > 100)
    expected = move_module.batches(ready, move_module.BATCH_SIZE, {a: counts.get(a, 1) for a in ready})
    print(f"   expected sends: {[sum(counts.get(a, 1) for a in g) for g in expected]} coins each")
    real_run_send = move_module.run_send
    sends = []

    def counted(tool_path, arguments, timeout=send_module.SEND_TIMEOUT_SECONDS):
        started = time.time()
        outcome = real_run_send(tool_path, arguments, timeout)
        froms = [a.split("=", 1)[1] for a in arguments if a.startswith("--from-address=")]
        sends.append((len(froms), sum(counts.get(a, 1) for a in froms), outcome.result.name, len(outcome.transaction_ids),
                      round(time.time() - started, 1)))
        print(f"   [send {len(sends)}] {sends[-1][0]} addresses, {sends[-1][1]} coins: {sends[-1][2]}, "
              f"{sends[-1][3]} transactions, {sends[-1][4]} s", flush=True)
        return outcome

    move_module.run_send = counted
    result = run_move(seconds=2400)
    print("   window:", result.get("title"), "|", result.get("error"))
    check("the window ended", result.get("ended"))
    check("it offered every address", result.get("plan_addresses") == len(ready))
    check("it needed several sends", len(sends) >= 2)
    check("no send had more coins than one transaction can take", all(coins <= move_module.MAX_COINS_PER_SEND for _, coins, *_ in sends[:len(expected) - len(piles)]))
    wait(lambda: False, 10)
    read_again()
    older_after, total_after = wallet_state()
    left = {a for a, v in older_after.items() if v > 0}
    gained = quantum_total() - q_before
    print(f"   truth: quantum-safe gained {gained} of {spendable}; older addresses still holding coins: {len(left)}; "
          f"total {total_before} -> {total_after}")
    check("truth: every address that fits was emptied", not (left & set(ordinary)))
    check("truth: the quantum-safe total rose by what was moved, less fees", spendable - Decimal("0.05") <= gained <= spendable)
    check("truth: only fees left the wallet", Decimal(0) <= total_before - total_after < Decimal("0.05"))
    if not piles:
        check("it finished and said the coins are quantum-safe", result.get("finished_view") and not result.get("error"))
        move_module.run_send = real_run_send
        return

    # The address with too many coins: what the person is told, then doing what it says.
    check("with a too-big address it says some coins didn't move", result.get("title") == "Some coins may not have moved")
    check("it says which sends went through", f"{len(expected) - 1} of {len(expected)} sends went through" in result.get("error", ""))
    check("it tells the person to use auto-compound on it", "auto-compound" in result.get("error", ""))
    check("truth: the big address still holds its coins", set(piles) <= left)
    pile = piles[0]
    target = window.quantum_addresses[0]
    started = Compounders.launch(tool, context, pile, pile, 60, PASSWORD)
    window.compounders.add(started)
    print(f"   auto-compound started on the big address ({counts.get(pile)} coins)")

    def pile_coins():
        return read_wallet(tool, context, PORT, True).coins.by_address.get(pile, 0)

    ok = wait(lambda: pile_coins() <= move_module.MAX_COINS_PER_SEND, 900)
    print(f"   the big address now holds {pile_coins()} coins")
    check("auto-compound brought it down to what one send can take", ok)
    window.compounders.stop_all()
    wait(lambda: False, 5)
    print("   waiting for the compounded coins to become spendable...")
    wait(lambda: (read_again(), pending_older() == 0)[1], 900)
    older_before, total_before = wallet_state()
    q_before = quantum_total()
    spendable = sum((e.available for e in window.wallet_page.snapshot.balance.addresses if e.address == pile), Decimal(0))
    sends.clear()
    result = run_move(seconds=1200)
    print("   window:", result.get("title"), "|", result.get("error"))
    move_module.run_send = real_run_send
    check("moving the big address now finishes", result.get("finished_view") and not result.get("error"))
    wait(lambda: False, 10)
    read_again()
    older_after, total_after = wallet_state()
    gained = quantum_total() - q_before
    print(f"   truth: quantum-safe gained {gained} of {spendable}; total {total_before} -> {total_after}")
    check("truth: nothing is left on older addresses", all(v == 0 for v in older_after.values()))
    check("truth: the quantum-safe total rose by what was moved, less fees", spendable - Decimal("0.05") <= gained <= spendable)
    check("truth: only fees left the wallet", Decimal(0) <= total_before - total_after < Decimal("0.05"))
    shot(window, "bigmove-after.png")


def scenario_faults():
    """Things going wrong after some of a Move's sends have gone through, with real sends before them."""
    start_htnwallet()
    read_again()
    check("the app knows the wallet is quantum-safe", wait(lambda: window.converted, 60))
    held = window.wallet_page.snapshot.balance.addresses
    source = max((e for e in held if is_quantum(e.address)), key=lambda e: e.available).address
    empty = [a for a in window.ordinary_addresses if a not in older_ready()]
    def source_available() -> Decimal:
        return next((e.available for e in window.wallet_page.snapshot.balance.addresses if e.address == source), Decimal(0))

    for address in empty[: max(0, 3 - len(older_ready()))]:
        # The change from the last send is pending for a few minutes: a source holding one coin can't send again yet.
        sent_ok = False
        for _attempt in range(8):  # Refused while the change is still pending: nothing was sent, so try again.
            wait(lambda: (read_again(), source_available() >= Decimal("0.5"))[1], 420)
            sent_ok = send_through_the_app(address, "0.2", source)
            if sent_ok:
                break
            wait(lambda: False, 45)
        check("send 0.2 HTN to an older address", sent_ok)
    window.navigation.button(0).click()
    print("   waiting until three older addresses have spendable coins...")
    check("three older addresses hold spendable coins",
          wait(lambda: (read_again(), len(older_ready()) >= 3 and pending_older() == 0)[1], 600))
    selection = older_ready()
    total = len(selection)
    journal = send_journal_path(settings_path())
    real_run_send = move_module.run_send
    real_batches = move_module.batches
    real_read = main_window.read_wallet
    move_module.batches = lambda addresses, size=2, coins=None: real_batches(addresses, 1)
    calls = {"n": 0}

    def second_cannot_start(tool_path, arguments, timeout=send_module.SEND_TIMEOUT_SECONDS):
        calls["n"] += 1
        if calls["n"] == 2:
            tool_path = SCRATCH / "not-there" / "htnwallet"
        return real_run_send(tool_path, arguments, timeout)

    # ---- F5: a wrong password twice, with "a new address" chosen, makes one address, not two ---------
    made_before = len(read_quantum_addresses(tool, context, PORT))
    wrong: dict = {}

    def wrong_twice():
        dialog = app.activeModalWidget()
        dialog.target.setCurrentIndex(dialog.target.count() - 1)  # "A new quantum-safe address".
        for attempt in (1, 2):
            dialog.password.setText("not-the-password")
            dialog.move_button.click()
            wait(lambda: dialog.busy, 10)
            wait(lambda: not dialog.busy, 120)
            wrong[attempt] = dialog.error.text() if dialog.error.isVisible() else ""
        wrong["made"] = dialog.made_address
        wrong["password_left"] = dialog.password.text()
        dialog.reject()

    inside(wrong_twice)
    window._move_clicked()
    print("   F5 errors:", wrong.get(1), "|", wrong.get(2))
    check("F5: both tries were refused for the password",
          all("password" in wrong.get(n, "").lower() for n in (1, 2)))
    check("F5: the new address was kept for the retry", is_quantum(wrong.get("made") or ""))
    check("F5: only one new address was made", len(read_quantum_addresses(tool, context, PORT)) == made_before + 1)
    read_again()
    check("F5: truth: nothing moved", sorted(older_ready()) == sorted(selection))

    # ---- F3: htnwallet can't be started for the second send -------------------------------------------
    older_before, total_before = wallet_state()
    move_module.run_send = second_cannot_start
    result = run_move()
    move_module.run_send = real_run_send
    print("   F3 window:", result.get("title"), "|", result.get("error"))
    check("F3: it says some coins may not have moved", result.get("title") == "Some coins may not have moved")
    check("F3: it says 1 send went through, and why the next didn't",
          f"1 of {total} sends went through" in result.get("error", "") and "Could not start" in result.get("error", ""))
    check("F3: nothing left in the journal", not journal.exists())
    wait(lambda: False, 8)
    read_again()
    older_after, _total = wallet_state()
    check("F3: truth: only the first address was emptied",
          older_after.get(selection[0], 0) == 0 and all(older_after.get(a, 0) > 0 for a in selection[1:]))

    # ---- F4: every send goes through, and the wallet can't be read afterwards -------------------------
    def unreadable(*values, **more):
        if window.sending and more.get("include_coins") is False:
            raise DaemonError("[injected] htnwallet didn't answer")
        return real_read(*values, **more)

    q_before = quantum_total()
    left = total - 1
    main_window.read_wallet = unreadable
    result = run_move()
    main_window.read_wallet = real_read
    move_module.batches = real_batches
    print("   F4 window:", result.get("title"), "|", result.get("error"))
    check("F4: it says the coins were sent", result.get("title") == "Your coins were sent")
    check("F4: it says every send went through",
          result.get("error", "").startswith(f"All {left} sends went through" if left > 1 else "The send went through"))
    check("F4: nothing left in the journal", not journal.exists())
    wait(lambda: False, 10)
    read_again()
    older_after, total_after = wallet_state()
    check("F4: truth: all the older addresses are empty", all(older_after.get(a, 0) == 0 for a in selection))
    check("F4: truth: the coins arrived on quantum-safe addresses", quantum_total() > q_before)
    check("F4: truth: only fees left the wallet", Decimal(0) <= total_before - total_after < Decimal("0.01"))


try:
    window.show()
    window.update_timer.stop()
    window.compound_timer.stop() if hasattr(window, "compound_timer") else None
    check("nothing running at first", wait(lambda: window.state is State.NOT_RUNNING, 30))
    {
        "converted": scenario_converted, "migrate": scenario_migrate, "unconverted": scenario_unconverted,
        "manage": scenario_manage, "onerow": scenario_onerow, "bigwallet": scenario_bigwallet,
        "failmove": scenario_failmove, "bigmove": scenario_bigmove, "faults": scenario_faults,
    }[SCENARIO]()
finally:
    try:
        window.compounders.stop_all()
    except Exception as error:  # noqa: BLE001
        print("could not stop the app's own auto-compounds:", error)
    if window.started_by_app or window.state is State.RUNNING:
        try:
            close_daemon(PORT)
        except Exception as error:  # noqa: BLE001
            print("could not close htnwallet:", error)
    window.really_exit = True
    window.hide()

print("ALL PASSED" if all(results.values()) else "SOME FAILED: " + ", ".join(k for k, v in results.items() if not v))
print(f"Pictures in {OUT}")
