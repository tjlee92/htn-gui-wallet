"""Quantum-safe (ML-DSA-44) addresses: whether a wallet has the keys for them, and adding them.

htnwallet does all the work. Its daemon runs without the password, but ML-DSA public keys can't be worked
out from a public key the way ordinary ones can, so htnwallet computes them once, while the password is
known, and stores their hashes in the wallet file under "mldsa44". Wallets made by htnwallet 2.18.0 or
later have them from the start; older ones get them from `generate-mldsa44-keys`, which needs the
password and needs the daemon stopped (it locks the wallet file while it runs).
"""

import json
import os
import re
from datetime import datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path

from guiwallet.core.tools import ToolError, run_setup_command
from guiwallet.core.updates import parse_version
from guiwallet.core.validation import BECH32_CHARACTERS, InvalidInput, validate_password
from guiwallet.core.wallet import WalletBalance

COMMAND = "generate-mldsa44-keys"
MIN_HTNWALLET = (2, 19, 2)
MIN_HTNWALLET_TEXT = "2.19.2"
# Making the default 500 keys per chain took 0.2 s on a mining rig. The limit only guards against a hang.
TURN_ON_TIMEOUT_SECONDS = 300

WRONG_PASSWORD = "Wrong password."
FILE_IN_USE = "The wallet file is still in use, so the keys couldn't be added. Nothing was changed."
NO_SEED = "This wallet has no seed phrase, so quantum-safe keys can't be made for it."
NOT_ADDED = "htnwallet finished, but the wallet file still has no quantum-safe keys."
LARGE_WALLET = (
    "htnwallet doesn't add the keys to a wallet this large unless it's asked to. Nothing was changed."
)
# What htnwallet says when a wallet has used so many addresses that the default run would be big (generate_mldsa44_keys.go):
# it names how many hashes it would add and store, and the count that asks for them. The refusal comes before
# the password is looked at and before anything is written.
LARGE_REFUSAL = re.compile(
    r"default generation would add (\d+) new hashes, derive (\d+) hashes in all and store about (\d+) bytes "
    r"of hashes; pass --count (\d+) to request this explicitly"
)
KEEP_PAST_USED = 500  # htnwallet's default: keys for this many indexes beyond the highest one used.
MAX_COUNT = 2**31  # htnwallet's own limit: the end of the addressable range.


class WalletKind(Enum):
    READY = "ready"  # Has the keys.
    NEEDS_KEYS = "needs keys"  # Made by htnwallet 2.17 or older: Turn on adds them.
    NO_SEED = "no seed"  # Restored from a private key: there's no seed phrase to make them from.
    MULTISIG = "multisig"  # Not something this app handles.
    UNKNOWN = "unknown"  # Missing or unreadable.


class Banner(Enum):
    OFFER = "offer"  # Turn on.
    MOVE_FIRST = "move first"  # On, and the coins are still on older addresses.
    MOVE_MORE = "move more"  # On, some coins are already quantum-safe, and more are on older addresses.


class TurnOnError(Exception):
    """Adding the keys failed. The message is meant for the user."""


class WrongPassword(TurnOnError):
    pass


class LargeWalletError(TurnOnError):
    """htnwallet refused the default run: the wallet has used so many addresses that it would be a big job.

    `count` is what htnwallet says to pass to go ahead, and the other figures are its own estimate.
    Nothing was changed. Asking again with that count makes the same keys the default run would have.
    """

    def __init__(self, count: int, added: int, size_bytes: int) -> None:
        super().__init__(LARGE_WALLET)
        self.count, self.added, self.size_bytes = count, added, size_bytes

    @property
    def used(self) -> int:
        """About how many addresses the wallet has used."""
        return max(self.count - KEEP_PAST_USED, 0)


def wallet_kind(path: Path) -> WalletKind:
    """What the wallet file says about quantum-safe keys. Reads only its structure, never a secret."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return WalletKind.UNKNOWN
    if not isinstance(data, dict):
        return WalletKind.UNKNOWN
    if data.get("imported") or not data.get("encryptedMnemonics"):
        return WalletKind.NO_SEED
    public_keys = data.get("publicKeys")
    if isinstance(public_keys, list) and len(public_keys) > 1:
        return WalletKind.MULTISIG
    pool = data.get("mldsa44")
    if isinstance(pool, dict) and pool.get("externalPublicKeyHashes"):
        return WalletKind.READY
    return WalletKind.NEEDS_KEYS


def htnwallet_supports(version: str | None) -> bool:
    numbers = parse_version(version)
    return numbers is not None and numbers >= MIN_HTNWALLET


# ----- Which addresses are quantum-safe -----

ML_DSA_ADDRESS_VERSION = 4  # The version byte of an ML-DSA-44 address: htnwallet's util/address.go.


def address_version(address: str) -> int | None:
    """The version byte every Hoosat address starts with (0 for an ordinary one, 4 for ML-DSA-44).

    It's the first eight bits of the part after the colon, which is five bits to a character. The address's
    checksum isn't checked here: htnwallet does that. None if the address is too short or has odd characters.
    """
    body = address.partition(":")[2]
    if len(body) < 2 or body[0] not in BECH32_CHARACTERS or body[1] not in BECH32_CHARACTERS:
        return None
    first, second = BECH32_CHARACTERS.index(body[0]), BECH32_CHARACTERS.index(body[1])
    return (first << 3) | (second >> 2)


def is_quantum(address: str) -> bool:
    return address_version(address) == ML_DSA_ADDRESS_VERSION


def quantum_first(addresses: list[str], creation_order: list[str]) -> list[str]:
    """The wallet's addresses with the quantum-safe ones first, oldest first, then the rest as they came.

    `creation_order` is htnwallet's list of quantum-safe receiving addresses, which it gives in the order
    they were made. Quantum-safe addresses it doesn't list, such as change addresses, follow those.
    """
    position = {address: index for index, address in enumerate(creation_order)}
    quantum = [address for address in addresses if is_quantum(address)]
    quantum.sort(key=lambda address: (position.get(address, len(position)), address))
    return quantum + [address for address in addresses if not is_quantum(address)]


def listed_addresses(
    balance: WalletBalance, handed_out: list[str], creation_order: list[str], converted: bool
) -> list[str]:
    """The wallet's addresses, in the order the pages list them.

    The addresses with a balance, then the ones handed out and still empty. Once the wallet is quantum-safe,
    the quantum-safe addresses come first, oldest first, and every older one follows, empty or not: which of
    them to leave out is the user's choice, in Manage addresses.
    """
    listed = [entry.address for entry in balance.addresses]
    listed += [a for a in handed_out if a not in listed]
    if not converted:
        return listed
    listed += [a for a in creation_order if a not in listed]
    older = sorted(a for a in listed if not is_quantum(a))
    return quantum_first([a for a in listed if is_quantum(a)] + older, creation_order)


def older_totals(balance: WalletBalance) -> tuple[Decimal, Decimal]:
    """What's spendable and what's still pending on the wallet's older (not quantum-safe) addresses."""
    older = [entry for entry in balance.addresses if not is_quantum(entry.address)]
    return sum((entry.available for entry in older), Decimal(0)), sum((entry.pending for entry in older), Decimal(0))


def has_quantum_coins(balance: WalletBalance) -> bool:
    return any(is_quantum(entry.address) and entry.available + entry.pending > 0 for entry in balance.addresses)


def banner_for(version: str | None, kind: WalletKind, balance: WalletBalance | None = None) -> Banner | None:
    """The Wallet page's banner for this wallet. None hides it."""
    if version is None or kind in (WalletKind.NO_SEED, WalletKind.MULTISIG, WalletKind.UNKNOWN):
        return None
    if not htnwallet_supports(version):
        return None  # The app doesn't run with it at all.
    if kind is WalletKind.NEEDS_KEYS:
        return Banner.OFFER
    if balance is None:
        return None
    spendable, pending = older_totals(balance)
    if spendable + pending <= 0:
        return None
    return Banner.MOVE_MORE if has_quantum_coins(balance) else Banner.MOVE_FIRST


def _unused_backup_name(keys_file: Path) -> Path:
    target = keys_file.with_name(keys_file.name + ".before-quantum")
    if not target.exists():
        return target
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
    target = keys_file.with_name(f"{keys_file.name}.before-quantum-{stamp}")
    number = 1
    while target.exists():  # Two within the same second: the second must not replace the first.
        number += 1
        target = keys_file.with_name(f"{keys_file.name}.before-quantum-{stamp}-{number}")
    return target


def backup_keys_file(keys_file: Path) -> Path:
    """Copy the wallet file next to itself before it's changed, and say where. Never overwrites a copy.

    It's written under a temporary name, readable by the user only, and moved into place once it's complete,
    so a copy cut short by a full disk is never left looking like a backup.
    """
    target = _unused_backup_name(keys_file)
    temporary = target.with_name(target.name + ".part")
    try:
        data = keys_file.read_bytes()
        temporary.unlink(missing_ok=True)  # Left behind by a crash.
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(temporary, flags, 0o600), "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except OSError as error:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise TurnOnError(
            f"The app couldn't make a backup copy of the wallet file first ({error.strerror or 'error'}), "
            "so nothing was changed."
        ) from None
    return target


def _drop_backup_if_unchanged(backup: Path, keys_file: Path) -> None:
    """The wallet file wasn't changed, so the copy isn't needed: a failed try leaves nothing behind."""
    try:
        if keys_file.read_bytes() == backup.read_bytes():
            backup.unlink()
    except OSError:
        pass  # Keeping a copy that wasn't needed does no harm.


def turn_on(tool: Path, network: str, keys_file: Path, password: str, count: int | None = None) -> Path:
    """Add the quantum-safe keys to the wallet file. The daemon must be stopped first.

    Returns the copy of the old wallet file that was kept. A try that fails without changing the file keeps
    no copy. Running it on a wallet that already has the keys changes nothing and succeeds.

    `count` is only for a wallet that htnwallet refused (LargeWalletError): the count it asked for.
    """
    try:
        validate_password(password)
    except InvalidInput as error:
        raise TurnOnError(f"{str(error).rstrip('.')}. Nothing was changed.") from None
    backup = backup_keys_file(keys_file)  # Before anything runs: if this fails, nothing has been touched.
    try:
        _generate(tool, network, keys_file, password, count)
    except TurnOnError:
        _drop_backup_if_unchanged(backup, keys_file)
        raise
    return backup


def _generate(tool: Path, network: str, keys_file: Path, password: str, count: int | None = None) -> None:
    arguments = [f"--keys-file={keys_file}", f"--password={password}"]
    arguments += ["--testnet"] if network == "testnet" else []
    if count is not None:
        if not 0 < count <= MAX_COUNT:
            raise TurnOnError("That isn't a number of keys htnwallet can make. Nothing was changed.")
        arguments.append(f"--count={count}")
    try:
        result = run_setup_command(tool, COMMAND, arguments, timeout=TURN_ON_TIMEOUT_SECONDS)
    except ToolError as error:
        raise TurnOnError(str(error)) from None
    output = f"{result.stdout}\n{result.stderr}"
    if (large := LARGE_REFUSAL.search(output)) and count is None:
        added, _derived, size_bytes, needed = (int(number) for number in large.groups())
        if 0 < needed <= MAX_COUNT:
            raise LargeWalletError(needed, added, size_bytes)
    if "message authentication failed" in output:
        raise WrongPassword(WRONG_PASSWORD)
    if "is locked and cannot be used" in output:
        raise TurnOnError(FILE_IN_USE)
    if "no mnemonic" in output:
        raise TurnOnError(NO_SEED)
    if not result.succeeded:
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        raise TurnOnError(lines[-1] if lines else "htnwallet couldn't add the quantum-safe keys.")
    if wallet_kind(keys_file) is not WalletKind.READY:
        raise TurnOnError(NOT_ADDED)
