"""Changes from the fresh-user review: the first address, amounts under one HTN, the folder dialog's colours."""

import os
from decimal import Decimal

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget  # noqa: E402

from guiwallet.core.daemon import WalletSnapshot  # noqa: E402
from guiwallet.core.wallet import AddressBalance, WalletBalance, WalletCoins  # noqa: E402
from guiwallet.ui import theme  # noqa: E402
from guiwallet.ui.pages import NO_ADDRESS_YET_TEXT, ReceivePage, WalletPage  # noqa: E402

ADDRESS = "hoosat:qj2q" + "a" * 57


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_a_wallet_with_no_address_offers_to_make_one_on_the_receive_page(app):
    page = ReceivePage("mainnet")
    page.show_addresses([])
    texts = [label.text() for label in page.findChildren(QLabel)]
    assert NO_ADDRESS_YET_TEXT in texts
    button = page.add_button
    assert button.text().endswith("Add new address")
    clicked = []
    page.add_address_clicked.connect(lambda: clicked.append(True))
    button.click()
    assert clicked == [True]


def test_hidden_addresses_do_not_offer_to_make_one(app):
    page = ReceivePage("mainnet")
    page.show_addresses([], all_hidden=True)
    assert not [b for b in page.findChildren(QPushButton) if b.text().endswith("Add new address")]
    # Not tried with a real address row here: its click handler refers back to the page, and Python deleting
    # a page like that while Qt runs crashes on Linux. In the app the page lives until the program exits.


def test_an_amount_under_one_htn_does_not_read_as_nothing(app):
    page = WalletPage()
    small = Decimal("0.4036")
    balance = WalletBalance(small, Decimal(0), (AddressBalance(ADDRESS, small, Decimal(0)),))
    page.show_snapshot(WalletSnapshot(balance, WalletCoins(1, {ADDRESS: 1})))
    pending, total, utxos = page.rows[ADDRESS]
    assert "&lt; 1" in total.property("themeHtml") or "< 1" in total.text()
    assert total.toolTip() == "0.4036 HTN"
    assert "0&nbsp;HTN" not in total.property("themeHtml")
    page.show_snapshot(WalletSnapshot(
        WalletBalance(Decimal(0), Decimal(0), (AddressBalance(ADDRESS, Decimal(0), Decimal(0)),)), WalletCoins(0, {})
    ))
    assert "&lt; 1" not in page.rows[ADDRESS][1].property("themeHtml")  # Exactly nothing still says 0.


def test_the_empty_wallet_message_says_what_to_do(app):
    page = WalletPage()
    page.show_snapshot(WalletSnapshot(WalletBalance(Decimal(0), Decimal(0), ()), None))
    assert "Add new address" in page.message.text()


@pytest.mark.parametrize("mode", [theme.DARK, theme.LIGHT_MODE])
def test_the_folder_dialog_has_its_own_colours_in_both_modes(app, mode):
    """Its file list took the desktop's colours, so it could be dark text on a dark list: it is set here."""
    theme.set_mode(mode)
    try:
        sheet = QApplication.instance().styleSheet()
        assert "QFileDialog QAbstractItemView" in sheet and "QFileDialog QHeaderView::section" in sheet
        dark_list, light_list = "#121A2E", "#FFFFFF"
        assert (light_list if mode == theme.LIGHT_MODE else dark_list) in sheet.split("QFileDialog QAbstractItemView")[1][:200]
    finally:
        theme.set_mode(theme.DARK)


def test_a_wallet_that_just_started_says_it_is_loading_not_stopped(app):
    from types import SimpleNamespace

    import guiwallet.ui.main_window as main_window

    shown = []
    page = SimpleNamespace(snapshot=None, show_message=shown.append)
    receive = SimpleNamespace(show_message=shown.append)
    owner = SimpleNamespace(
        state=main_window.State.STARTING, check_count=0, started_by_app=True, daemon_version=None, htnd_version=None,
        wallet_page=page, receive_page=receive, settings=SimpleNamespace(daemon_address="127.0.0.1:4282"),
        settings_page=SimpleNamespace(set_htnwallet_running=lambda on: None),
        _running_text=lambda: "htnwallet 2.19.3", _update_status=lambda *values: None,
        _show_updates=lambda: None,
    )
    main_window.MainWindow._show_running(owner, "2.19.3")
    assert shown == [main_window.LOADING_MESSAGE, main_window.LOADING_MESSAGE]
    assert owner.state is main_window.State.RUNNING and "isn't running" not in main_window.LOADING_MESSAGE
    main_window.MainWindow._show_running(owner, "2.19.3")  # The next refresh leaves the page alone.
    assert len(shown) == 2


def test_a_very_long_address_is_split_in_the_review_window_but_a_usual_one_is_not(app):
    from guiwallet.ui.send_dialog import LONG_ADDRESS, _address_lines

    usual = "hoosat:" + "q" * 61
    assert _address_lines(usual) == usual
    multisig = "hoosat:" + "q" * 173
    lines = _address_lines(multisig).split("\n")
    assert "".join(lines) == multisig and max(len(line) for line in lines) <= 68 and len(multisig) > LONG_ADDRESS


def test_the_fee_count_is_left_out_while_coins_are_pending(app):
    from guiwallet.core.send import SendAllDetails  # noqa: F401
    from guiwallet.ui.pages import SendPage

    page = SendPage("mainnet")
    other = "hoosat:qz" + "r" * 59
    balance = WalletBalance(
        Decimal(10), Decimal(2), (AddressBalance(ADDRESS, Decimal(10), Decimal(2)), AddressBalance(other, Decimal(0), Decimal(0)))
    )
    page.show_balance(balance)
    page.coin_counts = {ADDRESS: 5, other: 0}
    page.other_tab.click()
    page.send_all.click()
    details = page.send_all_details()
    assert details.amount == "10 HTN" and details.fee is None and details.receives is None  # Pending: no figure.
    settled = WalletBalance(Decimal(10), Decimal(0), (AddressBalance(ADDRESS, Decimal(10), Decimal(0)),))
    page.show_balance(settled)
    page.coin_counts = {ADDRESS: 5}
    assert "5 coins" in page.send_all_details().fee


def test_a_failed_auto_compound_check_before_sending_says_nothing_was_sent(app, monkeypatch):
    from types import SimpleNamespace

    import guiwallet.ui.main_window as main_window
    from guiwallet.core.send import SendRequest, SendResult

    shown, ran = [], []
    owner = SimpleNamespace(
        send_page=SimpleNamespace(compounds=[]), sending=False,
        start_stop_button=SimpleNamespace(setEnabled=lambda on: None),
        _blame_compound=lambda outcome, request: outcome,
        _send_finished=lambda dialog, outcome: shown.append(outcome), _send_failed=lambda d, e: shown.append(e),
    )
    dialog = SimpleNamespace(show_sending=lambda: None, show_outcome=shown.append)

    def now(work, done, failed):
        try:
            done(work())
        except Exception as error:
            failed(error)

    def broken():
        raise OSError("no process list")

    monkeypatch.setattr(main_window, "run_in_background", now)
    monkeypatch.setattr(main_window, "record_send_started", lambda *values: None)
    monkeypatch.setattr(main_window, "send_journal_path", lambda *values: "journal")
    monkeypatch.setattr(main_window, "settings_path", lambda: "settings")
    monkeypatch.setattr(main_window, "find_compounds", broken)
    monkeypatch.setattr(main_window, "run_send", lambda *values: ran.append(1))
    main_window.MainWindow._run_send(owner, dialog, "htnwallet", SendRequest("hoosat:" + "q" * 61, "1"), [])
    assert ran == [] and shown[-1].result is SendResult.NOT_SENT and "nothing was sent" in shown[-1].message


# ----- Turn on for a wallet that htnwallet finds too large for its default run -----


def big_error():
    from guiwallet.core.mldsa import LargeWalletError

    return LargeWalletError(76345, 152690, 10230230)


def test_the_large_wallet_notice_gives_plain_round_figures(app):
    from guiwallet.ui.quantum import large_wallet_text

    text = large_wallet_text(big_error())
    assert "about 75,800 addresses" in text and "about 153,000 key hashes" in text and "about 10 MB" in text
    assert "Turn on to go ahead" in text and "seed phrase" in text and "copy of the wallet file is kept" in text


def test_the_turn_on_window_shows_the_notice_once_and_remembers_the_count(app):
    from types import SimpleNamespace

    from guiwallet.ui.quantum import TurnOnDialog

    owner = QWidget()  # Kept alive: a dialog goes with its parent.
    dialog = TurnOnDialog(owner, 0, False)
    dialog.start_work()
    dialog.ask_again_large(big_error())
    first = dialog.large_notice
    assert dialog.large_count == 76345 and first.isVisibleTo(dialog) and not dialog.error.isVisibleTo(dialog)
    assert dialog.ask.isVisibleTo(dialog) and dialog.password.text() == "" and dialog.turn_on_button.text() == "Turn on"
    dialog.start_work()
    dialog.ask_again_large(big_error())  # Asked and refused again: still one notice, not two.
    notices = [w for w in dialog.ask.findChildren(QLabel) if w.objectName() == "warnBox"
               and w.text().startswith("This wallet is unusually large")]
    assert len(notices) == 1
    stopped = TurnOnDialog(owner, 2, False)
    stopped.ask_again_large(big_error())
    assert "Auto-compound stays stopped." in stopped.large_notice.text()


def watch_owner(error, state, dialog):
    from types import SimpleNamespace

    import guiwallet.ui.main_window as main_window

    return SimpleNamespace(
        turn_on_dialog=dialog, turn_on_error=error, state=state, current_total=1, turning_on=True,
        turn_on_timer=SimpleNamespace(stop=lambda: None), status_text=SimpleNamespace(text=lambda: "stopped"),
        _show_quantum_banner=lambda: None,
    )


def test_the_window_asks_again_after_the_refusal_when_htnwallet_is_back(app):
    from types import SimpleNamespace

    import guiwallet.ui.main_window as main_window

    calls = []
    dialog = SimpleNamespace(
        compounds=0, current=None, step=lambda key: None,
        ask_again_large=lambda error: calls.append(("large", error.count)),
        back_with_error=lambda message: calls.append(("error", message)),
    )
    main_window.MainWindow._turn_on_watch(watch_owner(big_error(), main_window.State.RUNNING, dialog))
    assert calls == [("large", 76345)]
    calls.clear()  # htnwallet didn't start again: the plain message, with what to do.
    main_window.MainWindow._turn_on_watch(watch_owner(big_error(), main_window.State.NOT_RUNNING, dialog))
    assert calls and calls[0][0] == "error" and "Nothing was changed" in calls[0][1] and "Press Start" in calls[0][1]


def test_the_count_goes_to_turn_on_only_after_a_refusal(app, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace

    import guiwallet.ui.main_window as main_window

    given = []
    owner = SimpleNamespace(
        settings=SimpleNamespace(network="mainnet"), turn_on_error=None, turn_on_backup=None,
        _turn_on_start_again=lambda dialog: None,
    )
    monkeypatch.setattr(main_window, "wallet_file", lambda settings: Path("keys.json"))
    monkeypatch.setattr(main_window, "run_in_background", lambda work, done, failed: done(work()))
    monkeypatch.setattr(main_window, "turn_on", lambda tool, network, keys, password, count=None: given.append(count) or Path("b"))
    for large in (None, 76345):
        main_window.MainWindow._turn_on_add_keys(
            owner, SimpleNamespace(step=lambda key: None, large_count=large), Path("htnwallet"), "pw"
        )
    assert given == [None, 76345]
