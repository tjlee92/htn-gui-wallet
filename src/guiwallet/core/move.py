"""Move coins: everything on the wallet's older addresses goes to one quantum-safe address.

It's a `send --send-all` from every older address that has spendable coins. Auto-compound can't do this: it
needs at least two coins on what it compounds, so a single coin would never move. htnwallet takes the coins
of just the From addresses given, and sends them in as many transactions as they need.

Coins that were moved or received a few minutes ago show as pending, and htnwallet won't spend them yet, so
only addresses with spendable coins are asked for. Whatever is still pending is left, and the Wallet page
offers to move it later.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from guiwallet.core.commands import WalletContext
from guiwallet.core.mldsa import is_quantum
from guiwallet.core.send import (
    SendOutcome,
    SendRequest,
    SendResult,
    forget_send,
    record_send_started,
    run_send,
)
from guiwallet.core.tools import ToolError
from guiwallet.core.wallet import WalletBalance, WalletCoins

# Addresses per send, so that a wallet with very many of them never meets a command line's length limit.
BATCH_SIZE = 100
# Coins per send. One transaction can't be bigger than the network allows, and htnwallet won't split a send into
# several: in real tests 100 coins were refused on Windows and Linux, 90 were refused (1% over the limit) and
# 80 went through on Windows. A wallet with a coin on each of 100 addresses is already too much for one send.
MAX_COINS_PER_SEND = 80
# To reach the broadcast of a big send: htnwallet builds and signs every transaction first.
MOVE_TIMEOUT_SECONDS = 120

TOO_MANY_COINS = (
    "One of the older addresses holds too many coins to move in one transaction. Use auto-compound on it "
    "first to combine them, then move the coins."
)
_TOO_MANY_COINS_FROM_SEND = "This needs more coins than fit in one transaction."
NOTE_NOT_SAVED = "The app couldn't save its note of the next send, so it wasn't made."
CANT_TELL = (
    "Something went wrong in the app during a send, so it can't tell whether that one went through. Check your "
    "balance before trying again."
)


@dataclass(frozen=True)
class MovePlan:
    addresses: tuple[str, ...]  # Older addresses with spendable coins, which are the ones to take from.
    spendable: Decimal  # What they hold that can be moved now.
    pending: Decimal  # What older addresses hold that can't be spent yet: left for later.
    coins: int | None  # How many coins are on those addresses, when the app has counted them.
    coins_by_address: dict[str, int] = field(default_factory=dict, compare=False)  # Empty when not counted.

    @property
    def can_move(self) -> bool:
        return bool(self.addresses)


def plan_move(balance: WalletBalance, coins: WalletCoins | None = None) -> MovePlan:
    older = [entry for entry in balance.addresses if not is_quantum(entry.address)]
    ready = [entry for entry in older if entry.available > 0]
    count = None
    per_address: dict[str, int] = {}
    if coins is not None:
        # Coins still pending are counted too: all that's known is how many each address holds.
        per_address = {entry.address: coins.by_address.get(entry.address, 0) for entry in ready}
        count = sum(per_address.values())
    return MovePlan(
        addresses=tuple(entry.address for entry in ready),
        spendable=sum((entry.available for entry in ready), Decimal(0)),
        pending=sum((entry.pending for entry in older), Decimal(0)),
        coins=count,
        coins_by_address=per_address,
    )


def batches(
    addresses: Iterable[str],
    size: int = BATCH_SIZE,
    coins: dict[str, int] | None = None,
    max_coins: int = MAX_COINS_PER_SEND,
) -> list[tuple[str, ...]]:
    """Groups of addresses for one send each: at most `size` addresses and `max_coins` coins.

    An address whose coins are not counted is taken to hold one. An address that alone holds more than
    `max_coins` can't be made to fit, so it goes by itself and last: everything else moves first, and htnwallet's
    answer for it (use auto-compound on it) is the last thing said.
    """
    counts = coins or {}
    fitting: list[str] = []
    too_big: list[str] = []
    for address in addresses:
        (too_big if counts.get(address, 1) > max_coins else fitting).append(address)
    groups: list[tuple[str, ...]] = []
    current: list[str] = []
    held = 0
    for address in fitting:
        count = max(counts.get(address, 1), 1)
        if current and (len(current) >= size or held + count > max_coins):
            groups.append(tuple(current))
            current, held = [], 0
        current.append(address)
        held += count
    if current:
        groups.append(tuple(current))
    return groups + [(address,) for address in too_big]


@dataclass
class MoveOutcome:
    """How a move went. `unsure` means a send may have gone through even though the app saw it fail."""

    transaction_ids: list[str] = field(default_factory=list)
    batches_done: int = 0
    batches_total: int = 0
    message: str = ""  # Why it stopped early, in words for the user. Empty when everything was moved.
    detail: str = ""
    unsure: bool = False

    @property
    def complete(self) -> bool:
        return not self.message and self.batches_done == self.batches_total


def move_coins(
    tool: Path,
    context: WalletContext,
    password: str,
    target: str,
    plan: MovePlan,
    journal: Path | None = None,
    progress=None,
) -> MoveOutcome:
    """Send everything on the plan's addresses to `target`. It stops at the first batch that doesn't go.

    `progress(done, total)` is called before each batch. Nothing that goes wrong with a send is raised: the
    outcome always says how many went through before it.
    """
    groups = batches(plan.addresses, BATCH_SIZE, plan.coins_by_address)
    outcome = MoveOutcome(batches_total=len(groups))
    for done, group in enumerate(groups):
        if progress is not None:
            progress(done, len(groups))
        result = _send_batch(tool, context, password, SendRequest(target, None, from_addresses=group), journal)
        outcome.transaction_ids += list(result.transaction_ids)
        if result.result is SendResult.SENT:
            outcome.batches_done += 1
            _forget(journal)
            continue
        outcome.detail = result.detail
        if result.result is SendResult.MAY_HAVE_BEEN_SENT:
            outcome.unsure = True  # The journal stays, so the next start warns about it.
            outcome.message = result.message
        else:
            _forget(journal)
            outcome.message = TOO_MANY_COINS if _TOO_MANY_COINS_FROM_SEND in result.message else result.message
        break
    return outcome


def _send_batch(
    tool: Path, context: WalletContext, password: str, request: SendRequest, journal: Path | None
) -> SendOutcome:
    """One send, noted in the journal first. It answers with an outcome whatever goes wrong."""
    try:
        arguments = request.arguments(context, password)
        if journal is not None:
            record_send_started(journal, request)
    except ValueError as error:
        return SendOutcome(SendResult.NOT_SENT, str(error))
    except OSError:
        return SendOutcome(SendResult.NOT_SENT, NOTE_NOT_SAVED)
    try:
        return run_send(tool, arguments, timeout=MOVE_TIMEOUT_SECONDS)
    except ToolError as error:  # htnwallet never started.
        return SendOutcome(SendResult.NOT_SENT, str(error))
    except Exception:  # No telling how far it got.
        return SendOutcome(SendResult.MAY_HAVE_BEEN_SENT, CANT_TELL)


def _forget(journal: Path | None) -> None:
    if journal is None:
        return
    try:
        forget_send(journal)
    except OSError:
        pass  # At worst the next start warns about a send that has already been reported.
