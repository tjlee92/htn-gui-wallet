import os
from decimal import Decimal

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from guiwallet.core.address_view import (  # noqa: E402
    AddressView,
    drop_stray_rows,
    hidden_among,
    hidden_note,
    hidden_spendable,
    load_view,
    save_view,
    without,
)
from guiwallet.core.daemon import WalletSnapshot  # noqa: E402
from guiwallet.core.wallet import AddressBalance, WalletBalance, WalletCoins  # noqa: E402
from guiwallet.ui.addresses_dialog import ManageAddressesDialog  # noqa: E402
from guiwallet.ui.pages import SendPage, WalletPage  # noqa: E402

QUANTUM = "hoosat:qj2q" + "a" * 57  # Version byte 4: quantum-safe.
OLDER = "hoosat:qz" + "r" * 59
OLDER_EMPTY = "hoosat:qp" + "y" * 59
OTHER_FORM = "hoosat:pz" + "x" * 59
ALL = [QUANTUM, OLDER, OLDER_EMPTY]


def balance(*rows, available=None):
    entries = tuple(AddressBalance(a, Decimal(spend), Decimal(pending)) for a, spend, pending in rows)
    return WalletBalance(
        sum((e.available for e in entries), Decimal(0)), sum((e.pending for e in entries), Decimal(0)), entries
    )


HELD = balance((QUANTUM, "100", "0"), (OLDER, "12.5", "1"), (OLDER_EMPTY, "0", "0"))


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_nothing_saved_means_everything_shown(tmp_path):
    assert load_view(tmp_path / "addresses.json") == AddressView()
    (tmp_path / "addresses.json").write_text("not json", encoding="utf-8")
    assert load_view(tmp_path / "addresses.json") == AddressView()


def test_the_choices_are_saved_and_read_back(tmp_path):
    view = AddressView(frozenset({OLDER, QUANTUM}), hide_empty_older=True, include_hidden=False)
    save_view(view, tmp_path / "addresses.json")
    assert load_view(tmp_path / "addresses.json") == view


def test_an_empty_row_that_is_not_one_of_the_wallets_addresses_is_dropped():
    listed = balance((OTHER_FORM, "0", "0"), (OLDER_EMPTY, "0", "0"))
    assert [e.address for e in drop_stray_rows(listed, [OLDER_EMPTY]).addresses] == [OLDER_EMPTY]


def test_another_form_holding_coins_is_kept():
    for spend, pending in (("2", "0"), ("0", "2")):
        listed = balance((OTHER_FORM, spend, pending))
        assert drop_stray_rows(listed, []) == listed


def test_nothing_is_hidden_unless_chosen():
    assert hidden_among(AddressView(), ALL, HELD, True) == set()


def test_ticked_off_and_empty_older_addresses_are_hidden():
    view = AddressView(frozenset({QUANTUM}), hide_empty_older=True)
    assert hidden_among(view, ALL, HELD, True) == {QUANTUM, OLDER_EMPTY}


def test_an_unconverted_wallet_has_no_older_addresses_to_hide():
    assert hidden_among(AddressView(hide_empty_older=True), ALL, HELD, False) == set()


def test_totals_without_the_hidden_addresses():
    shown = without(HELD, {OLDER})
    assert (shown.available, shown.pending) == (Decimal(100), Decimal(0))
    assert hidden_spendable(HELD, {OLDER}) == Decimal("12.5")


def test_the_note_counts_and_says_whether_they_are_included():
    assert hidden_note(1, True) == "1 hidden address is included in your balance."
    assert hidden_note(3, False) == "3 hidden addresses are not included in your balance."


# ----- The pages -----


def wallet_page(hidden, include):
    page = WalletPage()
    page.converted = True
    page.hidden, page.include_hidden = hidden, include
    page.show_snapshot(WalletSnapshot(HELD, WalletCoins(5, {QUANTUM: 3, OLDER: 2})))
    return page


def test_the_wallet_page_leaves_hidden_addresses_out_of_the_list(app):
    page = wallet_page({OLDER}, True)
    assert list(page.rows) == [QUANTUM, OLDER_EMPTY]
    assert page.hidden_line.text() == "1 hidden address is included in your balance."
    assert "112" in page.available.text() and page.coin_count.text() == "5"


def test_the_totals_can_leave_them_out(app):
    page = wallet_page({OLDER}, False)
    assert "100" in page.available.text() and page.coin_count.text() == "3"
    assert "not included" in page.hidden_line.text()


def test_the_header_buttons_match(app):
    page = WalletPage()
    assert page.manage_button.size() == page.add_button.size() and page.add_button.height() >= 36
    assert not page.manage_button.isEnabled()  # Nothing to manage before the wallet is read.


def send_page(hidden):
    page = SendPage("mainnet")
    page.set_hidden(hidden)
    page.show_balance(HELD)
    page.set_receive_addresses(ALL)
    page.show()
    return page


def test_hidden_addresses_are_not_offered_on_the_send_page(app):
    page = send_page({OLDER})
    offered = [page.source.itemData(i) for i in range(page.source.count())]
    assert OLDER not in offered
    assert OLDER not in [page.own_source.itemData(i) for i in range(page.own_source.count())]


def test_send_all_says_when_it_includes_hidden_coins(app):
    page = send_page({OLDER})
    page.other_tab.click()
    assert not page.hidden_holder.isVisible()
    page.send_all.setChecked(True)
    assert page.hidden_holder.isVisible()
    assert page.hidden_text.text() == "12.5 HTN of this amount is on addresses you've hidden."
    page.source.setCurrentIndex(page.source.findData(QUANTUM))
    assert not page.hidden_holder.isVisible()  # Only that address is sent from.


def test_no_notice_when_the_hidden_addresses_are_empty(app):
    page = send_page({OLDER_EMPTY})
    page.other_tab.click()
    page.send_all.setChecked(True)
    assert not page.hidden_holder.isVisible()


def test_hiding_the_chosen_from_clears_the_form(app):
    page = send_page(set())
    page.other_tab.click()
    page.source.setCurrentIndex(page.source.findData(OLDER))
    page.set_hidden({OLDER})
    assert page.tab_group.checkedButton() is None and page.source.currentData() is None


# ----- The window -----


def window(app, view, converted=True):
    parent = QWidget()
    dialog = ManageAddressesDialog(parent, ALL, HELD, {OLDER: "Mining"}, view, converted, False)
    dialog.parent_kept = parent
    return dialog


def test_saving_returns_the_ticks_and_both_boxes(app):
    dialog = window(app, AddressView())
    dialog.ticks[OLDER].click()
    dialog.include_box.click()
    dialog.save_button.click()
    assert dialog.result_view == AddressView(frozenset({OLDER}), False, False)


def test_hiding_empty_older_ones_greys_their_ticks_without_forgetting_the_others(app):
    dialog = window(app, AddressView())
    dialog.older_box.click()
    assert not dialog.ticks[OLDER_EMPTY].isEnabled() and not dialog.ticks[OLDER_EMPTY].isChecked()
    assert dialog.ticks[OLDER].isEnabled()  # It holds coins.
    dialog.older_box.click()
    assert dialog.ticks[OLDER_EMPTY].isChecked()
    dialog.save_button.click()
    assert dialog.result_view == AddressView()


def test_cancel_changes_nothing(app):
    dialog = window(app, AddressView())
    dialog.ticks[OLDER].click()
    dialog.reject()
    assert dialog.result_view is None


def test_the_older_box_is_only_for_a_converted_wallet(app):
    assert window(app, AddressView(), converted=False).older_box.isHidden()
