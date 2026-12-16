"""Quantum-safe addresses: reading the wallet file, which banner shows, and adding the keys via the fake htnwallet."""

import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from guiwallet.core import mldsa
from guiwallet.core.mldsa import (
    Banner,
    LargeWalletError,
    TurnOnError,
    WalletKind,
    WrongPassword,
    address_version,
    backup_keys_file,
    banner_for,
    htnwallet_supports,
    is_quantum,
    older_totals,
    quantum_first,
    turn_on,
    wallet_kind,
)
from guiwallet.core.setup import create_wallet, restore_private_key
from guiwallet.core.tools import CommandNotAllowed, CommandResult, Tool, run_tool

FAKE_WALLET = Path(os.environ.get("FAKE_HTNWALLET", "scripts/dev-tests/fakewallet/bin/htnwallet.exe"))
needs_fake = pytest.mark.skipif(not FAKE_WALLET.is_file(), reason="the fake htnwallet isn't built")

# The shape of a real keys file from htnwallet 2.17.0 (values shortened). 2.18.0+ adds "mldsa44".
OLD_WALLET = {
    "version": 1,
    "encryptedMnemonics": [{"cipher": "ab", "salt": "cd"}],
    "publicKeys": ["kpub2Hu"],
    "minimumSignatures": 1,
    "cosignerIndex": 0,
    "lastUsedExternalIndex": 0,
    "lastUsedInternalIndex": 0,
    "ecdsa": False,
}
POOL = {"externalPublicKeyHashes": ["aa"], "internalPublicKeyHashes": ["bb"]}


def write(tmp_path: Path, data) -> Path:
    path = tmp_path / "keys.json"
    path.write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")
    return path


def test_an_old_wallet_needs_keys(tmp_path):
    assert wallet_kind(write(tmp_path, OLD_WALLET)) is WalletKind.NEEDS_KEYS


def test_a_wallet_with_the_key_list_is_ready(tmp_path):
    assert wallet_kind(write(tmp_path, {**OLD_WALLET, "mldsa44": POOL})) is WalletKind.READY


def test_an_empty_key_list_still_needs_keys(tmp_path):
    empty = {"externalPublicKeyHashes": [], "internalPublicKeyHashes": []}
    assert wallet_kind(write(tmp_path, {**OLD_WALLET, "mldsa44": empty})) is WalletKind.NEEDS_KEYS


@pytest.mark.parametrize(
    "data",
    [
        {**OLD_WALLET, "encryptedMnemonics": [], "imported": {"publicKey": "x"}},
        {**OLD_WALLET, "imported": {"publicKey": "x"}},
        {**OLD_WALLET, "encryptedMnemonics": []},
    ],
)
def test_a_private_key_wallet_has_no_seed(tmp_path, data):
    assert wallet_kind(write(tmp_path, data)) is WalletKind.NO_SEED


def test_a_multisig_wallet_is_left_alone(tmp_path):
    assert wallet_kind(write(tmp_path, {**OLD_WALLET, "publicKeys": ["a", "b"]})) is WalletKind.MULTISIG


@pytest.mark.parametrize("text", ["not json", "[1, 2]", ""])
def test_an_unreadable_file_is_unknown(tmp_path, text):
    assert wallet_kind(write(tmp_path, text)) is WalletKind.UNKNOWN


def test_a_missing_file_is_unknown(tmp_path):
    assert wallet_kind(tmp_path / "missing.json") is WalletKind.UNKNOWN


@pytest.mark.parametrize(
    "version, supported",
    [
        ("2.19.2", True),
        ("2.19.2-fabe17858", True),
        ("2.20.0", True),
        ("3.0", True),
        ("2.19.1", False),
        ("2.18.3", False),
        ("0.0.0-sample", False),
        ("", False),
        (None, False),
    ],
)
def test_htnwallet_version_needed(version, supported):
    assert htnwallet_supports(version) is supported


@pytest.mark.parametrize(
    "version, kind, banner",
    [
        ("2.19.2", WalletKind.NEEDS_KEYS, Banner.OFFER),
        ("2.19.2", WalletKind.READY, None),  # Nothing on older addresses to move (no balance given).
        ("2.18.3", WalletKind.NEEDS_KEYS, None),  # The app doesn't run with this htnwallet at all.
        ("2.18.3", WalletKind.READY, None),
        ("2.19.2", WalletKind.NO_SEED, None),
        ("2.18.3", WalletKind.NO_SEED, None),
        ("2.19.2", WalletKind.MULTISIG, None),
        ("2.19.2", WalletKind.UNKNOWN, None),
        (None, WalletKind.NEEDS_KEYS, None),
    ],
)
def test_which_banner(version, kind, banner):
    assert banner_for(version, kind) is banner


def test_generate_is_only_for_run_setup_command(tmp_path):
    with pytest.raises(CommandNotAllowed):
        run_tool(tmp_path / "htnwallet.exe", Tool.HTNWALLET, mldsa.COMMAND, [])


@needs_fake
def test_turn_on_adds_the_keys_and_can_run_again(tmp_path):
    keys = tmp_path / "keys.json"
    create_wallet(FAKE_WALLET, "mainnet", keys, "secret")
    assert wallet_kind(keys) is WalletKind.NEEDS_KEYS
    turn_on(FAKE_WALLET, "mainnet", keys, "secret")
    assert wallet_kind(keys) is WalletKind.READY
    turn_on(FAKE_WALLET, "mainnet", keys, "secret")  # Already there: changes nothing, still succeeds.
    assert wallet_kind(keys) is WalletKind.READY


@needs_fake
def test_turn_on_with_the_wrong_password_changes_nothing(tmp_path):
    keys = tmp_path / "keys.json"
    create_wallet(FAKE_WALLET, "mainnet", keys, "secret")
    before = keys.read_text()
    with pytest.raises(WrongPassword, match="Wrong password"):
        turn_on(FAKE_WALLET, "mainnet", keys, "wrong")
    assert keys.read_text() == before


def test_turn_on_refuses_a_password_htnwallet_cannot_take_before_touching_anything(tmp_path):
    keys = tmp_path / "keys.json"
    keys.write_text("{}")
    for password in ('"starts with a quote', "has\x00nul", ""):
        with pytest.raises(mldsa.TurnOnError, match=r"Nothing was changed\.$"):
            turn_on(tmp_path / "no-htnwallet", "mainnet", keys, password)
    assert [path.name for path in tmp_path.iterdir()] == ["keys.json"]  # No backup copy either.


@needs_fake
def test_turn_on_while_htnwallet_holds_the_file(tmp_path, monkeypatch):
    keys = tmp_path / "keys.json"
    create_wallet(FAKE_WALLET, "mainnet", keys, "secret")
    monkeypatch.setenv("FAKE_GENERATE", "locked")
    with pytest.raises(TurnOnError) as raised:
        turn_on(FAKE_WALLET, "mainnet", keys, "secret")
    assert str(raised.value) == mldsa.FILE_IN_USE
    assert not isinstance(raised.value, WrongPassword)


@needs_fake
def test_turn_on_a_private_key_wallet(tmp_path):
    keys = tmp_path / "keys.json"
    restore_private_key(FAKE_WALLET, "mainnet", keys, "secret", "ab" * 32)
    assert wallet_kind(keys) is WalletKind.NO_SEED
    with pytest.raises(TurnOnError) as raised:
        turn_on(FAKE_WALLET, "mainnet", keys, "secret")
    assert str(raised.value) == mldsa.NO_SEED


# ----- Telling quantum-safe addresses from older ones, by the version byte every address starts with -----

QUANTUM_A = "hoosat:qjlqqnd574zh8c9l3skmjty6cswp5ch00glqqnd574zh8c9l3skmjty6cswp5"
QUANTUM_B = "hoosat:q3rrwxckqqkdms5k3mvqddr739tr4gasxcrrwxckqqkdms5k3mvqddr739tr4"
QUANTUM_CHANGE = "hoosat:qn8gwlsxdvgmqh4wgn9r7eamyjghvhf4xq8gwlsxdvgmqh4wgn9r7eamyjghv"
OLDER_A = "hoosat:qzl9edcdsdg72y2htzvryeflwd5yqpgu9fl9edcdsdg72y2htzvryeflwd5yq"
OLDER_CHANGE = "hoosat:qq3axyawv3s48f74qvm4xrydreyq3flp8j3axyawv3s48f74qvm4xrydreyq3"


@pytest.mark.parametrize(
    "address, version",
    [
        (QUANTUM_A, 4),
        (QUANTUM_B, 4),
        (QUANTUM_CHANGE, 4),
        (OLDER_A, 0),
        (OLDER_CHANGE, 0),
        ("hoosattest:qj2qm7cmr56", 4),
        ("hoosat:q", None),
        ("hoosat:", None),
        ("nonsense", None),
        ("hoosat:Bq", None),
    ],
)
def test_address_version(address, version):
    assert address_version(address) == version
    assert is_quantum(address) is (version == 4)


def test_quantum_addresses_come_first_oldest_first():
    wallet = [OLDER_A, QUANTUM_CHANGE, QUANTUM_B, OLDER_CHANGE, QUANTUM_A]
    # htnwallet lists the receiving ones in the order they were made; change addresses follow them.
    assert quantum_first(wallet, [QUANTUM_A, QUANTUM_B]) == [QUANTUM_A, QUANTUM_B, QUANTUM_CHANGE, OLDER_A, OLDER_CHANGE]
    # Without that list they're still first, in a steady order.
    shown = quantum_first(wallet, [])
    assert shown[:3] == sorted([QUANTUM_A, QUANTUM_B, QUANTUM_CHANGE]) and shown[3:] == [OLDER_A, OLDER_CHANGE]


def _balance(*entries):
    from decimal import Decimal

    from guiwallet.core.wallet import AddressBalance, WalletBalance

    rows = tuple(AddressBalance(address, Decimal(available), Decimal(pending)) for address, available, pending in entries)
    return WalletBalance(sum((r.available for r in rows), Decimal(0)), sum((r.pending for r in rows), Decimal(0)), rows)


def test_older_totals_ignore_quantum_addresses():
    balance = _balance((QUANTUM_A, "50", "0"), (OLDER_A, "3", "1"), (OLDER_CHANGE, "2", "0"))
    assert older_totals(balance) == (5, 1)


@pytest.mark.parametrize(
    "entries, banner",
    [
        # Coins on older addresses and none on quantum-safe ones yet: the first time.
        ([(OLDER_A, "3", "0")], Banner.MOVE_FIRST),
        ([(OLDER_A, "0", "3")], Banner.MOVE_FIRST),  # Only pending: the offer stays, the window explains.
        # Some already quantum-safe, more arrived on an older one.
        ([(QUANTUM_A, "50", "0"), (OLDER_CHANGE, "1", "0")], Banner.MOVE_MORE),
        # Nothing left on older addresses: no banner.
        ([(QUANTUM_A, "50", "0"), (OLDER_A, "0", "0")], None),
        ([], None),
    ],
)
def test_move_banner(entries, banner):
    assert banner_for("2.19.2", WalletKind.READY, _balance(*entries)) is banner


def test_backup_is_made_before_and_never_overwrites(tmp_path):
    keys = write(tmp_path, OLD_WALLET)
    first = backup_keys_file(keys)
    assert first.name == "keys.json.before-quantum" and first.read_text() == keys.read_text()
    keys.write_text(json.dumps({**OLD_WALLET, "lastUsedExternalIndex": 9}))
    second = backup_keys_file(keys)
    assert second != first and "before-quantum-" in second.name
    assert json.loads(first.read_text())["lastUsedExternalIndex"] == 0  # The first copy is untouched.


def test_no_backup_no_change(tmp_path):
    with pytest.raises(TurnOnError, match="backup copy"):
        turn_on(FAKE_WALLET, "mainnet", tmp_path / "missing.json", "secret")


def test_the_backup_is_a_byte_for_byte_copy_made_in_one_piece(tmp_path):
    keys = tmp_path / "keys.json"
    keys.write_bytes(b'{"a": 1}\n\x00line\r\n')  # Newlines and bytes a text-mode copy would change.
    backup = backup_keys_file(keys)
    assert backup.read_bytes() == keys.read_bytes()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keys.json", "keys.json.before-quantum"]  # No .part left.
    if os.name == "posix":
        assert backup.stat().st_mode & 0o077 == 0  # Readable by the user only.


def test_a_backup_cut_short_leaves_no_copy_that_looks_real(tmp_path, monkeypatch):
    keys = write(tmp_path, OLD_WALLET)

    def full_disk(descriptor):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(mldsa.os, "fsync", full_disk)
    with pytest.raises(TurnOnError, match="backup copy"):
        backup_keys_file(keys)
    assert [p.name for p in tmp_path.iterdir()] == ["keys.json"]


def test_two_backups_in_the_same_second_keep_both(tmp_path, monkeypatch):
    keys = write(tmp_path, OLD_WALLET)
    monkeypatch.setattr(mldsa, "datetime", type("Clock", (), {"now": staticmethod(lambda: datetime(2026, 12, 15, 9, 0, 0))}))
    names = {backup_keys_file(keys).name for _ in range(4)}
    assert len(names) == 4


def fake_generate(monkeypatch, output, exit_code=1, changes=None):
    def run(tool, command, arguments, stdin_text=None, timeout=120):
        if changes is not None:
            keys = Path(next(a for a in arguments if a.startswith("--keys-file=")).split("=", 1)[1])
            keys.write_text(changes)
        return CommandResult(Tool.HTNWALLET, command, exit_code, output, "")

    monkeypatch.setattr(mldsa, "run_setup_command", run)


@pytest.mark.parametrize("output, error", [
    ("cipher: message authentication failed", WrongPassword),
    ("wallet.json is locked and cannot be used", TurnOnError),
    ("no mnemonic", TurnOnError),
    ("something else broke", TurnOnError),
])
def test_a_try_that_changes_nothing_keeps_no_backup(tmp_path, monkeypatch, output, error):
    keys = write(tmp_path, OLD_WALLET)
    before = keys.read_bytes()
    fake_generate(monkeypatch, output)
    with pytest.raises(error):
        turn_on(tmp_path / "htnwallet", "mainnet", keys, "pw")
    assert keys.read_bytes() == before and [p.name for p in tmp_path.iterdir()] == ["keys.json"]


def test_a_failure_after_the_file_changed_keeps_the_backup(tmp_path, monkeypatch):
    keys = write(tmp_path, OLD_WALLET)
    before = keys.read_bytes()
    fake_generate(monkeypatch, "died part way", changes='{"half": "written"}')
    with pytest.raises(TurnOnError):
        turn_on(tmp_path / "htnwallet", "mainnet", keys, "pw")
    assert (tmp_path / "keys.json.before-quantum").read_bytes() == before


def test_turn_on_says_which_copy_it_kept(tmp_path, monkeypatch):
    keys = write(tmp_path, OLD_WALLET)
    ready = json.dumps({**OLD_WALLET, "mldsa44": {"externalPublicKeyHashes": ["aa"]}})
    fake_generate(monkeypatch, "done", exit_code=0, changes=ready)
    backup = turn_on(tmp_path / "htnwallet", "mainnet", keys, "pw")
    assert backup == tmp_path / "keys.json.before-quantum" and json.loads(backup.read_text()) == OLD_WALLET


@needs_fake
def test_turn_on_leaves_a_backup_of_the_old_file(tmp_path):
    keys = tmp_path / "keys.json"
    create_wallet(FAKE_WALLET, "mainnet", keys, "secret")
    original = keys.read_text()
    turn_on(FAKE_WALLET, "mainnet", keys, "secret")
    assert (tmp_path / "keys.json.before-quantum").read_text() == original


# ----- A wallet htnwallet finds too large for the default run -----

REFUSAL = (
    "default generation would add 152690 new hashes, derive 152690 hashes in all and store about 10230230 bytes "
    "of hashes; pass --count 76345 to request this explicitly or choose a smaller --count"
)


def test_the_refusal_of_a_large_wallet_is_told_apart_and_changes_nothing(tmp_path, monkeypatch):
    keys = write(tmp_path, OLD_WALLET)
    before = keys.read_bytes()
    fake_generate(monkeypatch, REFUSAL)
    with pytest.raises(LargeWalletError) as caught:
        turn_on(tmp_path / "htnwallet", "mainnet", keys, "pw")
    error = caught.value
    assert (error.count, error.added, error.size_bytes, error.used) == (76345, 152690, 10230230, 75845)
    assert keys.read_bytes() == before and [p.name for p in tmp_path.iterdir()] == ["keys.json"]  # No copy kept.


def test_asking_again_passes_the_count_htnwallet_named(tmp_path, monkeypatch):
    keys = write(tmp_path, OLD_WALLET)
    seen = []

    def run(tool, command, arguments, stdin_text=None, timeout=120):
        seen.append(arguments)
        keys.write_text(json.dumps({**OLD_WALLET, "mldsa44": POOL}))
        return CommandResult(Tool.HTNWALLET, command, 0, "Wrote ML-DSA-44 keys", "")

    monkeypatch.setattr(mldsa, "run_setup_command", run)
    backup = turn_on(tmp_path / "htnwallet", "mainnet", keys, "pw", count=76345)
    assert "--count=76345" in seen[0] and backup.name == "keys.json.before-quantum"
    assert not any(a.startswith("--count") for a in turn_on_arguments(tmp_path, monkeypatch))  # Not by default.


def turn_on_arguments(tmp_path, monkeypatch):
    keys = write(tmp_path / "plain", OLD_WALLET) if (tmp_path / "plain").exists() else None
    (tmp_path / "plain").mkdir(exist_ok=True)
    keys = write(tmp_path / "plain", OLD_WALLET)
    seen = []

    def run(tool, command, arguments, stdin_text=None, timeout=120):
        seen.append(arguments)
        keys.write_text(json.dumps({**OLD_WALLET, "mldsa44": POOL}))
        return CommandResult(Tool.HTNWALLET, command, 0, "ok", "")

    monkeypatch.setattr(mldsa, "run_setup_command", run)
    turn_on(tmp_path / "htnwallet", "mainnet", keys, "pw")
    return seen[0]


@pytest.mark.parametrize("count", [0, -5, 2**31 + 1])
def test_a_count_outside_what_htnwallet_allows_is_refused_before_anything_runs(tmp_path, monkeypatch, count):
    keys = write(tmp_path, OLD_WALLET)
    ran = []
    monkeypatch.setattr(mldsa, "run_setup_command", lambda *a, **k: ran.append(1))
    with pytest.raises(TurnOnError):
        turn_on(tmp_path / "htnwallet", "mainnet", keys, "pw", count=count)
    assert ran == [] and [p.name for p in tmp_path.iterdir()] == ["keys.json"]


def test_a_refusal_that_still_comes_with_a_count_does_not_loop(tmp_path, monkeypatch):
    keys = write(tmp_path, OLD_WALLET)
    fake_generate(monkeypatch, REFUSAL)
    with pytest.raises(TurnOnError) as caught:
        turn_on(tmp_path / "htnwallet", "mainnet", keys, "pw", count=76345)
    assert not isinstance(caught.value, LargeWalletError)


def test_a_made_up_refusal_with_an_absurd_count_is_not_trusted(tmp_path, monkeypatch):
    keys = write(tmp_path, OLD_WALLET)
    fake_generate(monkeypatch, REFUSAL.replace("--count 76345", "--count 99999999999"))
    with pytest.raises(TurnOnError) as caught:
        turn_on(tmp_path / "htnwallet", "mainnet", keys, "pw")
    assert not isinstance(caught.value, LargeWalletError)
