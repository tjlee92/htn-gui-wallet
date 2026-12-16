"""The Manage addresses window: which addresses to show."""

from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from guiwallet.core.address_view import AddressView, empty_older
from guiwallet.core.mldsa import is_quantum
from guiwallet.core.wallet import WalletBalance, format_htn_exact
from guiwallet.ui.compound_dialog import _FramedDialog
from guiwallet.ui.quantum import ShieldMark, blank_mark
from guiwallet.ui.widgets import HIDDEN_AMOUNT, card, divider, label, shorten_address

DIALOG_WIDTH = 560
LIST_HEIGHT = 310  # The list scrolls beyond this, so the window fits inside the main one.


class ManageAddressesDialog(_FramedDialog):
    """`view` is what's chosen now; after Save, `result_view` is what to use instead."""

    def __init__(
        self,
        parent: QWidget,
        addresses: list[str],
        balance: WalletBalance,
        labels: dict[str, str],
        view: AddressView,
        converted: bool,
        balances_hidden: bool,
    ) -> None:
        super().__init__(parent, "Manage addresses")
        self.view = view
        self.result_view: AddressView | None = None
        self.addresses = addresses
        self.empty_older = empty_older(addresses, balance, converted)
        self.ticks: dict[str, QCheckBox] = {}
        self.chosen_off = set(view.hidden)  # What the user ticked off by hand.
        held = {entry.address: entry.available + entry.pending for entry in balance.addresses}

        intro = label("Tick the addresses you want to see.", "muted")
        self.layout_.addWidget(intro)
        self.older_box = QCheckBox("Hide empty older addresses")
        self.older_box.setChecked(view.hide_empty_older)
        self.older_box.setVisible(converted)  # Before that, there are no older addresses.
        self.older_box.toggled.connect(self._show_ticks)
        self.layout_.addWidget(self.older_box)
        self.include_box = QCheckBox("Include hidden addresses in total balances")
        self.include_box.setChecked(view.include_hidden)
        self.layout_.addWidget(self.include_box)

        content = QWidget()
        rows = QVBoxLayout(content)
        rows.setContentsMargins(0, 0, 8, 0)
        rows.setSpacing(8)
        any_quantum = any(is_quantum(address) for address in addresses)
        for index, address in enumerate(addresses):
            line = QHBoxLayout()
            line.setSpacing(10)
            tick = QCheckBox()
            tick.clicked.connect(lambda on, address=address: self._ticked(address, on))
            self.ticks[address] = tick
            line.addWidget(tick)
            if any_quantum:
                line.addWidget(ShieldMark() if is_quantum(address) else blank_mark())
            text = QVBoxLayout()
            text.setSpacing(1)
            shown = label(shorten_address(address), "address")
            shown.setToolTip(address)
            text.addWidget(shown)
            name = label(labels.get(address) or "No label", "muted")
            name.setTextFormat(Qt.TextFormat.PlainText)
            text.addWidget(name)
            line.addLayout(text)
            line.addStretch()
            amount = HIDDEN_AMOUNT if balances_hidden else format_htn_exact(held.get(address, Decimal(0)))
            line.addWidget(label(f"{amount} HTN", "amount"))
            rows.addLayout(line)
            if index < len(addresses) - 1:
                rows.addWidget(divider())
        rows.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        content.adjustSize()
        scroll.setFixedHeight(min(LIST_HEIGHT, content.sizeHint().height() + 2))
        panel = card()
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(14, 10, 8, 10)
        panel_layout.addWidget(scroll)
        self.layout_.addWidget(panel)

        cancel, self.save_button = self._buttons("Cancel", "Save")
        self.save_button.clicked.connect(self._save)
        self._show_ticks()
        self.setFixedWidth(DIALOG_WIDTH)
        self.adjustSize()

    def _show_ticks(self) -> None:
        """An empty older address is off and can't be ticked while they're all being hidden."""
        for address, tick in self.ticks.items():
            by_rule = self.older_box.isChecked() and address in self.empty_older
            tick.setEnabled(not by_rule)
            tick.setChecked(not by_rule and address not in self.chosen_off)

    def _ticked(self, address: str, on: bool) -> None:
        if on:
            self.chosen_off.discard(address)
        else:
            self.chosen_off.add(address)

    def _save(self) -> None:
        # Choices about addresses that aren't listed now, such as another wallet's, are kept.
        self.result_view = AddressView(
            frozenset(self.chosen_off), self.older_box.isChecked(), self.include_box.isChecked()
        )
        self.accept()
