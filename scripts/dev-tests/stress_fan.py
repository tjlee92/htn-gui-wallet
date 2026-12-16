"""Stress setup for the Move tests: spreads one throwaway coin over many addresses, then piles coins on one.

htnwallet sends the change back to an address of the same kind as the one that paid (a quantum-safe coin has
quantum-safe change, an older one has older change). So:

1. Doubling. Each round, every address that holds a spendable coin sends half of it to a brand new address of
   its own kind. That leaves the payment and the change, so the number of coins doubles. Coins just sent can't
   be spent for a few minutes, so each round waits until nothing is pending. Until there are TARGET addresses.
2. If there are fewer than TARGET older addresses holding a coin (the wallet began with a quantum-safe coin),
   every address sends a small coin to a new older address.
3. The pile: every address sends a small coin to ONE older address, which then holds as many coins as there
   were addresses.

Run it only on a throwaway wallet: it makes hundreds of real sends (the fee is about 0.0001 HTN each).

    python stress_fan.py TOOL KEYS_FILE DAEMON PASSWORD [TARGET_ADDRESSES]

The daemon for KEYS_FILE must already be running at DAEMON (host:port). It writes stress-state.json beside the
keys file for the Move scenarios in e2e_quantum.py.
"""

import json
import os
import subprocess
import sys
import time
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))

from guiwallet.core.mldsa import is_quantum  # noqa: E402
from guiwallet.core.wallet import parse_balance, parse_coins  # noqa: E402

TOOL, KEYS, DAEMON, PASSWORD = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
TARGET = int(sys.argv[5]) if len(sys.argv) > 5 else 110
NO_PILE = len(sys.argv) > 6 and sys.argv[6] == "nopile"  # The wallet already has one: don't make another.
MAX_COINS_TO_SPEND_FROM = 60  # An address with more coins than this can't be sent from in one go.
MIN_COIN = Decimal(os.environ.get("STRESS_MIN", "0.2"))  # An address needs at least this to take part: half of it, or 0.05, plus the fee.
SMALL = Decimal(os.environ.get("STRESS_SMALL", "0.05"))
STATE = Path(KEYS).with_name("stress-state.json")
LOG = Path(KEYS).with_name("stress-fan.log")


def say(text: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {text}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def tool(*args: str, timeout: float = 180) -> str:
    done = subprocess.run([TOOL, *args], capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise RuntimeError(lines[-1][:200] if lines else "failed")
    return done.stdout


def balance():
    return parse_balance(tool("balance", "-v", "-d", DAEMON, timeout=90))


def new_address(quantum: bool) -> str:
    extra = ["--address-type=mldsa44"] if quantum else []
    lines = [line.strip() for line in tool("new-address", "-d", DAEMON, *extra, timeout=90).splitlines()]
    return lines[lines.index("New address:") + 1]


def holders():
    state = balance()
    counts = parse_coins(tool("utxos", "-d", DAEMON, timeout=600)).by_address
    return [a for a in state.addresses if a.available >= MIN_COIN and counts.get(a.address, 0) <= MAX_COINS_TO_SPEND_FROM], state


def wait_until_spendable(limit: float = 1800) -> None:
    started = time.time()
    time.sleep(20)
    while True:
        _, state = holders()
        if state.pending == 0:
            return
        if time.time() - started > limit:
            say(f"gave up waiting; pending is {state.pending}")
            return
        time.sleep(15)


def send(address, to: str, amount: Decimal, reuse_change: bool = False) -> bool:
    """`reuse_change` is the app's own -u: the change goes back to one existing address instead of a new one.

    A new change address each send uses up one of the wallet's quantum-safe keys, and a wallet only has so many
    (502 after Turn on): the doubling rounds do it on purpose, and the rest don't.
    """
    amount = amount.quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)
    for attempt in (1, 2, 3):
        try:
            out = tool("send", "-f", KEYS, "-d", DAEMON, "-p", PASSWORD, "-t", to, "-v", format(amount, "f"),
                       "-a", address.address, *(["-u"] if reuse_change else []))
            return "Broadcasted Transaction ID" in out
        except Exception as error:  # noqa: BLE001
            say(f"   send from {address.address[:20]} failed (try {attempt}): {error}")
            time.sleep(10)
    return False


def round_of_sends(name: str, ready, destination, amount, reuse_change: bool = False) -> None:
    sent = failed = 0
    for address in ready:
        if send(address, destination(address), amount(address), reuse_change):
            sent += 1
        else:
            failed += 1
    say(f"{name}: {sent} sent, {failed} failed")
    wait_until_spendable()


def older_count(ready) -> int:
    return sum(1 for a in ready if not is_quantum(a.address))


def main() -> None:
    wait_until_spendable()
    number = 0
    while True:
        ready, state = holders()
        say(f"{len(ready)} addresses hold a spendable coin ({older_count(ready)} older); total {state.available}")
        if len(ready) >= TARGET or not ready:
            break
        number += 1
        round_of_sends(f"doubling round {number}", ready, lambda a: new_address(is_quantum(a.address)), lambda a: a.available / 2)

    ready, _ = holders()
    if older_count(ready) < TARGET:
        round_of_sends("giving each address an older address with a small coin", ready, lambda a: new_address(False), lambda a: SMALL, True)
        ready, state = holders()
        say(f"{len(ready)} addresses hold a spendable coin ({older_count(ready)} older); total {state.available}")

    pile = ""
    if not NO_PILE:
        pile = new_address(False)
        say(f"the pile address: {pile}")
        round_of_sends("pile", ready, lambda a: pile, lambda a: SMALL, True)
    ready, state = holders()
    older_with_coin = sum(1 for a in state.addresses if a.available >= Decimal("0.04") and not is_quantum(a.address))
    coins = parse_coins(tool("utxos", "-d", DAEMON, timeout=600))
    say(f"done: {older_with_coin} older addresses hold a spendable coin, the pile holds "
        f"{coins.by_address.get(pile, 0)} coins, {coins.total} coins in all, total {state.available}")
    STATE.write_text(json.dumps({"pile": pile, "older_holders": older_with_coin, "coins": coins.total}), encoding="utf-8")


main()
