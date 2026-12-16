"""Which of the wallet's addresses the app shows, as chosen in Manage addresses.

Purely a view: kept only in this app's addresses.json beside settings.json, never written to the wallet.
Hiding an address changes nothing about its coins: a send can still spend them.
"""

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from guiwallet.core.mldsa import is_quantum
from guiwallet.core.settings import settings_path
from guiwallet.core.wallet import WalletBalance


@dataclass(frozen=True)
class AddressView:
    hidden: frozenset[str] = frozenset()  # Ticked off one by one.
    hide_empty_older: bool = False  # Also hide older addresses while they hold nothing.
    include_hidden: bool = True  # Count hidden addresses in the totals shown.


def view_path() -> Path:
    return settings_path().parent / "addresses.json"


def load_view(path: Path | None = None) -> AddressView:
    """Whatever is missing or unreadable is left as it would be with nothing chosen: everything shown."""
    try:
        saved = json.loads((path or view_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return AddressView()
    if not isinstance(saved, dict):
        return AddressView()
    hidden = saved.get("hidden")
    return AddressView(
        frozenset(a for a in hidden if isinstance(a, str)) if isinstance(hidden, list) else frozenset(),
        saved.get("hide_empty_older") is True,
        saved.get("include_hidden") is not False,
    )


def save_view(view: AddressView, path: Path | None = None) -> None:
    """Written to a new file and swapped in, so a crash can't leave half a file."""
    path = path or view_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    data = {
        "hidden": sorted(view.hidden),
        "hide_empty_older": view.hide_empty_older,
        "include_hidden": view.include_hidden,
    }
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temporary.replace(path)


def _holds_coins(balance: WalletBalance) -> set[str]:
    return {entry.address for entry in balance.addresses if entry.available + entry.pending > 0}


def drop_stray_rows(balance: WalletBalance, known: list[str]) -> WalletBalance:
    """Leave out balance rows that hold nothing and aren't among the wallet's own addresses.

    From 2.19.2, htnwallet's `new-address` watches the p2pk, p2pkh and p2sh forms of the address, and
    `balance` lists all three until htnwallet restarts, empty or not. `show-addresses` lists only the one the
    user was given. A form that holds coins is kept.
    """
    wanted = set(known) | _holds_coins(balance)
    rows = tuple(entry for entry in balance.addresses if entry.address in wanted)
    return WalletBalance(balance.available, balance.pending, rows)  # What's dropped was empty.


def empty_older(addresses: list[str], balance: WalletBalance, converted: bool) -> set[str]:
    """The older addresses holding nothing. Only a converted wallet has "older" ones."""
    if not converted:
        return set()
    held = _holds_coins(balance)
    return {address for address in addresses if not is_quantum(address) and address not in held}


def hidden_among(view: AddressView, addresses: list[str], balance: WalletBalance, converted: bool) -> set[str]:
    hidden = {address for address in addresses if address in view.hidden}
    if view.hide_empty_older:
        hidden |= empty_older(addresses, balance, converted)
    return hidden


def without(balance: WalletBalance, hidden: set[str]) -> WalletBalance:
    """The balance as if the hidden addresses weren't there: for showing only."""
    gone = [entry for entry in balance.addresses if entry.address in hidden]
    return WalletBalance(
        balance.available - sum((entry.available for entry in gone), Decimal(0)),
        balance.pending - sum((entry.pending for entry in gone), Decimal(0)),
        tuple(entry for entry in balance.addresses if entry.address not in hidden),
    )


def hidden_spendable(balance: WalletBalance, hidden: set[str]) -> Decimal:
    return sum((entry.available for entry in balance.addresses if entry.address in hidden), Decimal(0))


def hidden_note(count: int, included: bool) -> str:
    """The line under the Wallet page's list."""
    subject = "hidden address is" if count == 1 else "hidden addresses are"
    return f"{count} {subject} {'' if included else 'not '}included in your balance."
