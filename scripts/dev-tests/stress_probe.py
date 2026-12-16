"""How many single-coin older addresses fit in one Move send? Uses the app's own send code on a throwaway wallet.

    python stress_probe.py TOOL KEYS_FILE DAEMON PASSWORD

The daemon for KEYS_FILE must already be running. It tries Move batches of decreasing size, 100 first. A batch
that doesn't fit is refused by htnwallet before anything is sent; the first that fits really sends (to the
wallet's own first quantum-safe address) and the probe then stops.
"""

import sys
import time
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from guiwallet.core.commands import WalletContext  # noqa: E402
from guiwallet.core.daemon import read_quantum_addresses, read_wallet  # noqa: E402
from guiwallet.core.mldsa import is_quantum  # noqa: E402
from guiwallet.core.send import SendRequest, run_send  # noqa: E402

TOOL, KEYS, DAEMON, PASSWORD = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
context = WalletContext("mainnet", DAEMON, KEYS)
port = int(DAEMON.rsplit(":", 1)[1])

snapshot = read_wallet(TOOL, context, port, include_coins=True)
coins = snapshot.coins.by_address
single = [e.address for e in snapshot.balance.addresses
          if not is_quantum(e.address) and e.available > 0 and coins.get(e.address, 0) == 1]
target = read_quantum_addresses(TOOL, context, port)[0]
print(f"{len(single)} older addresses with exactly one spendable coin; target {target[:30]}...", flush=True)

for size in (100, 90, 80, 70, 60, 50, 40, 30, 20):
    if size > len(single):
        continue
    group = tuple(single[:size])
    started = time.time()
    outcome = run_send(TOOL, SendRequest(target, None, from_addresses=group).arguments(context, PASSWORD), timeout=120)
    print(f"size {size}: {outcome.result.name}, {len(outcome.transaction_ids)} transactions, {time.time() - started:.1f} s", flush=True)
    print(f"   app message: {outcome.message}", flush=True)
    print(f"   htnwallet said: {outcome.detail[-400:]}", flush=True)
    if outcome.result.name == "SENT":
        break
