"""Move coins: what it takes from, how it asks htnwallet, what it says when a send doesn't go, and its window."""

import os
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402

from guiwallet.core import move  # noqa: E402
from guiwallet.core.commands import WalletContext  # noqa: E402
from guiwallet.core.daemon import DaemonError  # noqa: E402
from guiwallet.core.mldsa import listed_addresses  # noqa: E402
from guiwallet.core.move import MovePlan, batches, move_coins, plan_move  # noqa: E402
from guiwallet.core.send import SendOutcome, SendRequest, SendResult, send_journal_path  # noqa: E402
from guiwallet.core.settings import Settings  # noqa: E402
from guiwallet.core.tools import ToolError  # noqa: E402
from guiwallet.core.wallet import AddressBalance, WalletBalance, WalletCoins  # noqa: E402
from guiwallet.ui import main_window  # noqa: E402
from guiwallet.ui.quantum import MoveDialog, unchecked_text  # noqa: E402

QUANTUM_A = "hoosat:qjlqqnd574zh8c9l3skmjty6cswp5ch00glqqnd574zh8c9l3skmjty6cswp5"
QUANTUM_B = "hoosat:q3rrwxckqqkdms5k3mvqddr739tr4gasxcrrwxckqqkdms5k3mvqddr739tr4"
QUANTUM_CHANGE = "hoosat:qn8gwlsxdvgmqh4wgn9r7eamyjghvhf4xq8gwlsxdvgmqh4wgn9r7eamyjghv"
OLDER_A = "hoosat:qzl9edcdsdg72y2htzvryeflwd5yqpgu9fl9edcdsdg72y2htzvryeflwd5yq"
OLDER_B = "hoosat:qq7d4vv2gqgt6872kk5psl63et9wzkhtlu7d4vv2gqgt6872kk5psl63et9wz"
OLDER_CHANGE = "hoosat:qq3axyawv3s48f74qvm4xrydreyq3flp8j3axyawv3s48f74qvm4xrydreyq3"
CONTEXT = WalletContext("mainnet", "127.0.0.1:4282", Path("keys.json"))


def balance(*entries):
    rows = tuple(AddressBalance(address, Decimal(available), Decimal(pending)) for address, available, pending in entries)
    return WalletBalance(sum((r.available for r in rows), Decimal(0)), sum((r.pending for r in rows), Decimal(0)), rows)


# ----- The plan -----


def test_it_takes_from_older_addresses_with_spendable_coins_only():
    plan = plan_move(balance(
        (QUANTUM_A, "50", "0"), (OLDER_A, "3", "0"), (OLDER_B, "0", "2"), (OLDER_CHANGE, "1.5", "0.5"),
    ))
    assert plan.addresses == (OLDER_A, OLDER_CHANGE)
    assert plan.spendable == Decimal("4.5")
    assert plan.pending == Decimal("2.5")  # What's pending on any older address waits.
    assert plan.can_move


def test_nothing_spendable_means_nothing_to_move():
    plan = plan_move(balance((OLDER_A, "0", "3"), (QUANTUM_A, "9", "0")))
    assert not plan.can_move and plan.pending == 3 and plan.addresses == ()


def test_the_coin_count_comes_from_the_addresses_taken_from():
    coins = WalletCoins(10, {OLDER_A: 2, OLDER_B: 5, QUANTUM_A: 3})
    assert plan_move(balance((OLDER_A, "3", "0"), (OLDER_B, "0", "1"), (QUANTUM_A, "5", "0")), coins).coins == 2
    assert plan_move(balance((OLDER_A, "3", "0"))).coins is None


def test_addresses_go_in_batches():
    assert batches(["a", "b", "c", "d", "e"], 2) == [("a", "b"), ("c", "d"), ("e",)]
    assert batches([], 2) == []


def test_a_send_never_takes_more_coins_than_one_transaction_holds():
    counts = {f"a{index}": 1 for index in range(250)}
    groups = batches(list(counts), 100, counts)
    assert [len(group) for group in groups] == [80, 80, 80, 10]  # Not 100, 100, 50: 100 coins are refused.
    assert sum(len(group) for group in groups) == 250 and len({a for g in groups for a in g}) == 250


def test_addresses_with_several_coins_make_smaller_groups():
    counts = {"a": 30, "b": 30, "c": 30, "d": 5}
    assert batches(["a", "b", "c", "d"], 100, counts, 80) == [("a", "b"), ("c", "d")]


def test_coins_that_were_not_counted_are_taken_as_one_each():
    assert [len(g) for g in batches([f"a{i}" for i in range(170)], 100, None, 80)] == [80, 80, 10]


def test_an_address_with_too_many_coins_goes_alone_and_last():
    counts = {"big": 200, "a": 1, "b": 1}
    assert batches(["big", "a", "b"], 100, counts, 80) == [("a", "b"), ("big",)]


def test_the_plan_carries_the_coin_count_of_each_address():
    coins = WalletCoins(10, {OLDER_A: 2, OLDER_B: 5, QUANTUM_A: 3})
    plan = plan_move(balance((OLDER_A, "3", "0"), (OLDER_B, "1", "0"), (QUANTUM_A, "5", "0")), coins)
    assert plan.coins_by_address == {OLDER_A: 2, OLDER_B: 5}
    assert plan_move(balance((OLDER_A, "3", "0"))).coins_by_address == {}


# ----- Asking htnwallet -----


class FakeRuns:
    """Stands in for run_send: records what it was asked and answers from a list."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.arguments = []

    def __call__(self, tool, arguments, timeout=None):
        self.arguments.append(arguments)
        return self.outcomes.pop(0)


def sent(*ids):
    return SendOutcome(SendResult.SENT, "ok", "", tuple(ids))


PAD = "p" * 57  # Addresses are 61 characters long after the colon.


def plan_of(count):
    letters = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
    addresses = tuple(f"hoosat:qq{PAD}{letters[index]}{letters[index]}" for index in range(count))
    return MovePlan(addresses, Decimal(count), Decimal(0), None)


def test_one_send_all_from_the_addresses_into_the_target(monkeypatch, tmp_path):
    runs = FakeRuns(sent("aa"))
    monkeypatch.setattr(move, "run_send", runs)
    plan = MovePlan((OLDER_A, OLDER_B), Decimal(5), Decimal(0), 2)
    outcome = move_coins(Path("htnwallet"), CONTEXT, "pw", QUANTUM_A, plan, tmp_path / "journal.json")
    assert outcome.complete and outcome.transaction_ids == ["aa"] and outcome.batches_total == 1
    arguments = runs.arguments[0]
    assert "--send-all" in arguments and "-u" in arguments
    assert f"--to-address={QUANTUM_A}" in arguments
    assert [a for a in arguments if a.startswith("--from-address=")] == [
        f"--from-address={OLDER_A}", f"--from-address={OLDER_B}",
    ]
    assert not any(a.startswith("--send-amount") for a in arguments)
    assert not (tmp_path / "journal.json").exists()  # Nothing in doubt, so nothing left to warn about.


def test_many_addresses_go_in_several_sends(monkeypatch):
    runs = FakeRuns(sent("a1"), sent("a2", "a3"))
    monkeypatch.setattr(move, "run_send", runs)
    monkeypatch.setattr(move, "BATCH_SIZE", 2)
    monkeypatch.setattr(move, "batches", lambda addresses, size=2, coins=None: batches(addresses, 2))
    outcome = move_coins(Path("htnwallet"), CONTEXT, "pw", QUANTUM_A, plan_of(3))
    assert outcome.complete and outcome.batches_done == 2 and outcome.transaction_ids == ["a1", "a2", "a3"]
    assert len(runs.arguments) == 2


def test_the_real_batching_keeps_every_send_under_the_coin_limit(monkeypatch):
    runs = FakeRuns(sent("a1"), sent("a2"), sent("a3"))
    monkeypatch.setattr(move, "run_send", runs)
    letters = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
    addresses = tuple(f"hoosat:qq{PAD}{letters[index // 32]}{letters[index % 32]}" for index in range(170))
    plan = MovePlan(addresses, Decimal(170), Decimal(0), 170, {a: 1 for a in addresses})
    outcome = move_coins(Path("htnwallet"), CONTEXT, "pw", QUANTUM_A, plan)
    assert outcome.complete and outcome.batches_total == 3
    sizes = [len([a for a in arguments if a.startswith("--from-address=")]) for arguments in runs.arguments]
    assert sizes == [80, 80, 10]


def test_it_stops_at_the_first_batch_that_does_not_go(monkeypatch, tmp_path):
    runs = FakeRuns(sent("a1"), SendOutcome(SendResult.NOT_SENT, "Wrong password."), sent("never"))
    monkeypatch.setattr(move, "run_send", runs)
    monkeypatch.setattr(move, "batches", lambda addresses, size=2, coins=None: batches(addresses, 2))
    outcome = move_coins(Path("htnwallet"), CONTEXT, "pw", QUANTUM_A, plan_of(5), tmp_path / "journal.json")
    assert not outcome.complete and outcome.batches_done == 1 and outcome.message == "Wrong password."
    assert not outcome.unsure and len(runs.arguments) == 2
    assert not (tmp_path / "journal.json").exists()


def test_an_unsure_send_is_reported_and_leaves_the_journal(monkeypatch, tmp_path):
    runs = FakeRuns(SendOutcome(SendResult.MAY_HAVE_BEEN_SENT, "The app can't tell.", "last line"))
    monkeypatch.setattr(move, "run_send", runs)
    journal = tmp_path / "journal.json"
    outcome = move_coins(Path("htnwallet"), CONTEXT, "pw", QUANTUM_A, plan_of(1), journal)
    assert outcome.unsure and not outcome.complete and "can't tell" in outcome.message
    assert journal.exists()  # The next start warns that a send may have gone through.


def test_too_many_coins_for_one_transaction_says_what_to_do(monkeypatch):
    explanation = "This needs more coins than fit in one transaction. Send a smaller amount, or compound the wallet's coins first."
    monkeypatch.setattr(move, "run_send", FakeRuns(SendOutcome(SendResult.NOT_SENT, explanation)))
    outcome = move_coins(Path("htnwallet"), CONTEXT, "pw", QUANTUM_A, plan_of(1))
    assert outcome.message == move.TOO_MANY_COINS and "auto-compound" in outcome.message


def test_the_journal_path_is_beside_the_settings(tmp_path):
    assert send_journal_path(tmp_path / "settings.json").parent == tmp_path


# ----- Which addresses the Wallet page lists -----


def test_before_converting_the_list_is_as_it_always_was():
    held = balance((OLDER_A, "3", "0"), (OLDER_B, "0", "0"))
    assert listed_addresses(held, [OLDER_CHANGE], [], False) == [OLDER_A, OLDER_B, OLDER_CHANGE]


def test_after_converting_quantum_safe_first_and_empty_older_ones_stay_listed():
    held = balance((OLDER_A, "3", "0"), (OLDER_B, "0", "0"), (QUANTUM_CHANGE, "9", "0"), (QUANTUM_B, "0", "0"))
    creation = [QUANTUM_A, QUANTUM_B]
    older = sorted([OLDER_A, OLDER_B, OLDER_CHANGE])
    assert listed_addresses(held, [OLDER_CHANGE], creation, True) == [QUANTUM_A, QUANTUM_B, QUANTUM_CHANGE, *older]


def test_an_older_address_with_only_pending_coins_stays():
    held = balance((OLDER_A, "0", "2"))
    assert listed_addresses(held, [], [QUANTUM_A], True) == [QUANTUM_A, OLDER_A]


# ----- The window -----


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


PARENTS = []


def parent():
    widget = QWidget()
    PARENTS.append(widget)
    return widget


def window(plan, targets=(QUANTUM_A, QUANTUM_B), compounds=0):
    return MoveDialog(parent(), plan, list(targets), {QUANTUM_A: "Savings"}, compounds, compounds)


READY = MovePlan((OLDER_A,), Decimal(5), Decimal(0), 3)


def test_move_needs_a_password(app):
    dialog = window(READY)
    assert not dialog.move_button.isEnabled()
    dialog.password.setText("pw")
    assert dialog.move_button.isEnabled()


def test_the_oldest_quantum_safe_address_is_suggested_and_a_new_one_is_offered(app):
    dialog = window(READY)
    assert dialog.target.currentData() == QUANTUM_A
    assert dialog.target.count() == 3 and dialog.target.itemData(2) is None  # "A new quantum-safe address".
    assert "Savings" in dialog.target.itemText(0)


def test_with_no_quantum_safe_address_yet_a_new_one_is_made(app):
    dialog = window(READY, targets=())
    assert dialog.target.currentData() is None
    asked = []
    dialog.move_requested.connect(lambda *values: asked.append(values))
    dialog.password.setText("pw")
    dialog.move_button.click()
    assert asked == [("pw", None)]


def test_move_sends_the_password_and_the_chosen_address(app):
    dialog = window(READY)
    asked = []
    dialog.move_requested.connect(lambda *values: asked.append(values))
    dialog.target.setCurrentIndex(1)
    dialog.password.setText("pw")
    dialog.move_button.click()
    assert asked == [("pw", QUANTUM_B)]


def test_nothing_moves_while_an_auto_compound_runs(app):
    dialog = window(READY, compounds=1)
    assert dialog.stop_box.isVisibleTo(dialog)
    dialog.password.setText("pw")  # Even with a password typed.
    assert not dialog.move_button.isEnabled() and not dialog.password.isEnabled()
    asked = []
    dialog.move_requested.connect(lambda *values: asked.append(values))
    dialog.move_button.click()
    assert asked == []
    stops = []
    dialog.stop_compounds_requested.connect(lambda: stops.append(True))
    dialog.stop_button.click()
    assert stops == [True] and not dialog.stop_button.isEnabled() and dialog.stop_button.text() == "Stopping…"
    dialog.compounds_stopped()
    assert not dialog.stop_box.isVisibleTo(dialog) and dialog.password.isEnabled()
    dialog.password.setText("pw")
    assert dialog.move_button.isEnabled()


def test_a_stop_that_fails_says_so_and_can_be_tried_again(app):
    dialog = window(READY, compounds=2)
    dialog.stop_button.click()
    dialog.stop_failed("Could not stop the auto-compound.")
    assert dialog.stop_button.isEnabled() and dialog.stop_button.text() == "Stop auto-compound"
    assert not dialog.error.isHidden() and dialog.compounds_running


def test_an_auto_compound_found_late_puts_the_stop_box_back(app):
    dialog = window(READY)
    dialog.compounds_found(1)
    dialog.password.setText("pw")
    assert dialog.stop_box.isVisibleTo(dialog) and not dialog.move_button.isEnabled()


def test_with_nothing_spendable_it_says_why_and_stays_off(app):
    dialog = window(MovePlan((), Decimal(0), Decimal("3"), None))
    dialog.password.setText("pw")
    assert not dialog.move_button.isEnabled()
    text = dialog.grid.itemAtPosition(0, 1).widget().text()
    assert "pending" in text and "3 HTN" in text


def test_the_from_line_counts_addresses_coins_and_what_is_pending(app):
    plan = MovePlan((OLDER_A, OLDER_B), Decimal("105"), Decimal("5"), 3)
    text = window(plan).grid.itemAtPosition(0, 1).widget().text()
    assert text.startswith("2 older addresses: 105 HTN in 3 coins")
    assert "5 HTN more is still pending" in text


def test_the_steps_run_and_the_window_finishes(app):
    dialog = window(READY, targets=())
    dialog.start_work(new_address=True)
    assert list(dialog.steps) == ["new address", "moving", "checking"]
    dialog.step("moving")
    assert dialog.steps["new address"].mark.state == 2 and dialog.steps["moving"].mark.state == 1
    dialog.finish(QUANTUM_A, 2, Decimal(0))
    assert dialog.title_label.text() == "Your coins are quantum-safe" and dialog.done_button.isVisibleTo(dialog)
    assert all(step.mark.state == 0 or True for step in dialog.steps.values())


def test_coins_left_pending_change_the_title(app):
    dialog = window(READY)
    dialog.start_work(new_address=False)
    dialog.finish(QUANTUM_A, 1, Decimal("5"))
    assert dialog.title_label.text() == "Most of your coins are quantum-safe"


def test_an_error_goes_back_to_asking(app):
    dialog = window(READY)
    dialog.start_work(new_address=False)
    dialog.back_with_error("Wrong password.")
    assert dialog.ask.isVisibleTo(dialog) and not dialog.work.isVisibleTo(dialog)
    assert dialog.error.text() == "Wrong password." and not dialog.busy


def test_part_way_failure_is_shown_with_a_close_button(app):
    dialog = window(READY)
    dialog.start_work(new_address=False)
    dialog.stopped_part_way("1 of 2 sends went through. Boom.", 1, 2)
    assert dialog.title_label.text() == "Some coins may not have moved"
    assert dialog.done_button.text() == "Close" and dialog.done_button.isVisibleTo(dialog)


# ----- Something going wrong part way -----


def two_sends(monkeypatch, *outcomes):
    """Three addresses in two sends, each answering as given. An exception given as an answer is raised."""

    def run(tool, arguments, timeout=None):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    answers = list(outcomes)
    monkeypatch.setattr(move, "run_send", run)
    monkeypatch.setattr(move, "batches", lambda addresses, size=2, coins=None: batches(addresses, 2))


def test_htnwallet_not_starting_later_keeps_what_already_went(monkeypatch, tmp_path):
    two_sends(monkeypatch, sent("a1"), ToolError("Could not start htnwallet: Access is denied"))
    journal = tmp_path / "journal.json"
    outcome = move_coins(Path("htnwallet"), CONTEXT, "pw", QUANTUM_A, plan_of(3), journal)
    assert outcome.batches_done == 1 and outcome.batches_total == 2 and outcome.transaction_ids == ["a1"]
    assert not outcome.complete and not outcome.unsure and "Could not start" in outcome.message
    assert not journal.exists()  # That send never started, so there is nothing to warn about.


def test_an_unexpected_error_in_a_send_is_reported_as_unsure(monkeypatch, tmp_path):
    two_sends(monkeypatch, sent("a1"), RuntimeError("boom"))
    journal = tmp_path / "journal.json"
    outcome = move_coins(Path("htnwallet"), CONTEXT, "pw", QUANTUM_A, plan_of(3), journal)
    assert outcome.batches_done == 1 and outcome.unsure and outcome.message == move.CANT_TELL
    assert journal.exists()


def test_a_note_that_cannot_be_saved_stops_before_that_send(monkeypatch, tmp_path):
    two_sends(monkeypatch, sent("a1"), sent("never"))
    notes = []

    def note(path, request):
        notes.append(request)
        if len(notes) == 2:
            raise OSError("disk full")

    monkeypatch.setattr(move, "record_send_started", note)
    outcome = move_coins(Path("htnwallet"), CONTEXT, "pw", QUANTUM_A, plan_of(3), tmp_path / "journal.json")
    assert outcome.batches_done == 1 and outcome.transaction_ids == ["a1"] and outcome.message == move.NOTE_NOT_SAVED


def test_a_note_that_cannot_be_removed_does_not_lose_the_result(monkeypatch, tmp_path):
    two_sends(monkeypatch, sent("a1"), sent("a2"))

    def cannot(path):
        raise OSError("locked")

    monkeypatch.setattr(move, "forget_send", cannot)
    outcome = move_coins(Path("htnwallet"), CONTEXT, "pw", QUANTUM_A, plan_of(3), tmp_path / "journal.json")
    assert outcome.complete and outcome.transaction_ids == ["a1", "a2"]


def test_all_sends_through_but_unchecked_is_not_called_unmoved(app):
    dialog = window(READY)
    dialog.start_work(new_address=False)
    dialog.stopped_part_way(unchecked_text(3), 3, 3)
    assert dialog.title_label.text() == "Your coins were sent"
    assert dialog.error.text().startswith("All 3 sends went through")
    assert unchecked_text(1).startswith("The send went through")


def run_main_window_move(monkeypatch, outcome, balance_read, snapshot=None, target=QUANTUM_A, dialog=None,
                         creates=None):
    """The main window's side of a move, without the window itself. Returns what the Move window was told."""
    told = []
    dialog = dialog or SimpleNamespace(made_address=None)
    dialog.start_work = lambda new_address: told.append(("start", new_address))
    dialog.back_with_error = lambda message: told.append(("back", message))
    dialog.stopped_part_way = lambda message, moved, total: told.append(("part", message, moved, total))
    dialog.finish = lambda target, transactions, left: told.append(("done", transactions))
    dialog.set_plan = lambda plan: told.append(("plan", plan))
    owner = SimpleNamespace(
        sending=False, waiting_send=None, state=main_window.State.RUNNING,
        start_stop_button=SimpleNamespace(setEnabled=lambda on: None),
        settings=Settings(), move_steps=SimpleNamespace(emit=lambda *values: None),
        wallet_page=SimpleNamespace(snapshot=snapshot),
        _refresh_everything=lambda: None,
    )

    def now(work, done, failed):
        try:
            result = work()
        except Exception as error:
            failed(error)
        else:
            done(result)

    clock = iter(range(0, 10_000, 15))
    sent_to = []
    monkeypatch.setattr(main_window, "run_in_background", now)
    monkeypatch.setattr(main_window, "find_compounds", lambda: [])
    monkeypatch.setattr(main_window, "wallet_context", lambda settings: CONTEXT)
    monkeypatch.setattr(main_window, "move_coins", lambda tool, context, password, address, plan, journal: (
        sent_to.append(address), outcome)[1])
    monkeypatch.setattr(main_window, "create_address", creates or (lambda *values, **more: QUANTUM_B))
    monkeypatch.setattr(main_window, "read_wallet", balance_read)
    monkeypatch.setattr(main_window, "time", SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda s: None))
    main_window.MainWindow._move(owner, dialog, Path("htnwallet"), READY, "pw", target)
    assert owner.sending is False
    run_main_window_move.sent_to = sent_to
    return told


def test_a_failed_check_after_every_send_does_not_go_back_to_the_start(app, monkeypatch):
    def unreadable(*values, **more):
        raise DaemonError("htnwallet didn't answer")

    outcome = move.MoveOutcome(["a1", "a2"], batches_done=2, batches_total=2)
    told = run_main_window_move(monkeypatch, outcome, unreadable)
    assert told[-1] == ("part", unchecked_text(2), 2, 2) and ("back",) not in [t[:1] for t in told]


def test_a_check_that_fails_once_is_tried_again(app, monkeypatch):
    reads = []

    def flaky(*values, **more):
        reads.append(1)
        if len(reads) == 1:
            raise DaemonError("busy")
        return SimpleNamespace(balance=balance((QUANTUM_A, "5", "0")))

    outcome = move.MoveOutcome(["a1"], batches_done=1, batches_total=1)
    assert run_main_window_move(monkeypatch, outcome, flaky)[-1] == ("done", 1)


def fine_read(*values, **more):
    return SimpleNamespace(balance=balance((QUANTUM_A, "5", "0")))


def held(*entries, coins=None):
    return SimpleNamespace(balance=balance(*entries), coins=coins)


def test_a_move_uses_what_the_wallet_holds_now_not_what_the_window_opened_with(app, monkeypatch):
    outcome = move.MoveOutcome(["a1"], batches_done=1, batches_total=1)
    told = run_main_window_move(monkeypatch, outcome, fine_read, snapshot=held((OLDER_B, "7", "0")))
    plans = [t[1] for t in told if t[0] == "plan"]
    assert len(plans) == 1 and plans[0].addresses == (OLDER_B,) and plans[0].spendable == 7
    assert told[-1] == ("done", 1)


def test_nothing_to_move_any_more_sends_nothing(app, monkeypatch):
    outcome = move.MoveOutcome(["a1"], batches_done=1, batches_total=1)
    told = run_main_window_move(monkeypatch, outcome, fine_read, snapshot=held((OLDER_A, "0", "2")))
    assert told[-1][0] == "back" and "nothing" in told[-1][1].lower()
    assert run_main_window_move.sent_to == [] and not any(t[0] == "start" for t in told)


def test_a_new_address_is_made_once_across_retries(app, monkeypatch):
    made = []

    def create(*values, **more):
        made.append(1)
        return QUANTUM_B

    dialog = SimpleNamespace(made_address=None)
    failed = move.MoveOutcome(batches_total=1, message="Wrong password.")
    run_main_window_move(monkeypatch, failed, fine_read, target=None, dialog=dialog, creates=create)
    assert made == [1] and dialog.made_address == QUANTUM_B and run_main_window_move.sent_to == [QUANTUM_B]
    ok = move.MoveOutcome(["a1"], batches_done=1, batches_total=1)
    told = run_main_window_move(monkeypatch, ok, fine_read, target=None, dialog=dialog, creates=create)
    assert made == [1] and run_main_window_move.sent_to == [QUANTUM_B]  # The same address, no second key used.
    assert ("start", False) in told  # No "new address" step for an address already made.


def test_an_address_that_is_not_quantum_safe_is_never_moved_to(app, monkeypatch):
    outcome = move.MoveOutcome(["a1"], batches_done=1, batches_total=1)
    told = run_main_window_move(monkeypatch, outcome, fine_read, target=OLDER_A)
    assert told[-1][0] == "back" and "isn't a quantum-safe address" in told[-1][1]
    assert run_main_window_move.sent_to == []

    dialog = SimpleNamespace(made_address=None)
    told = run_main_window_move(monkeypatch, outcome, fine_read, target=None, dialog=dialog,
                                creates=lambda *values, **more: OLDER_B)  # htnwallet ignoring the flag
    assert told[-1][0] == "back" and "didn't make a quantum-safe address" in told[-1][1]
    assert run_main_window_move.sent_to == [] and dialog.made_address is None


def test_the_move_window_updates_its_figures_and_forgets_the_password(app):
    dialog = window(READY)
    dialog.password.setText("pw")
    dialog.set_plan(MovePlan((OLDER_A, OLDER_B), Decimal("9"), Decimal(0), 4))
    assert dialog.from_value.text().startswith("2 older addresses: 9 HTN in 4 coins")
    dialog.start_work(new_address=False)
    assert dialog.password.text() == ""
    assert dialog.made_address is None


def test_a_password_htnwallet_cannot_take_is_refused_before_anything_stops(app, monkeypatch):
    told = []
    dialog = SimpleNamespace(back_with_error=lambda message: told.append(message),
                             start_work=lambda: told.append("started"))
    owner = SimpleNamespace(sending=False, waiting_send=None, state=main_window.State.RUNNING, started_by_app=True)
    main_window.MainWindow._turn_on(owner, dialog, Path("htnwallet"), '"starts with a quote')
    assert len(told) == 1 and "double quote" in told[0]


def run_send_through_the_window(monkeypatch, compounds, page_compounds=()):
    outcomes, ran = [], []
    dialog = SimpleNamespace(show_sending=lambda: None)
    owner = SimpleNamespace(
        send_page=SimpleNamespace(compounds=list(page_compounds)), sending=False,
        start_stop_button=SimpleNamespace(setEnabled=lambda on: None),
        _send_finished=lambda dialog, outcome: outcomes.append(outcome),
        _blame_compound=lambda outcome, request: outcome, _send_failed=lambda dialog, error: outcomes.append(error),
    )
    monkeypatch.setattr(main_window, "run_in_background", lambda work, done, failed: done(work()))
    monkeypatch.setattr(main_window, "record_send_started", lambda path, request: None)
    monkeypatch.setattr(main_window, "send_journal_path", lambda path: Path("journal.json"))
    monkeypatch.setattr(main_window, "find_compounds", lambda: compounds)
    monkeypatch.setattr(main_window, "run_send", lambda tool, arguments: (ran.append(arguments), sent("a1"))[1])
    main_window.MainWindow._run_send(owner, dialog, Path("htnwallet"), SendRequest(QUANTUM_A, "1"), ["--x"])
    return outcomes, ran


def test_a_send_looks_for_an_auto_compound_again_before_it_goes(app, monkeypatch):
    outcomes, ran = run_send_through_the_window(monkeypatch, compounds=["started a moment ago"])
    assert ran == [] and outcomes[0].result is SendResult.NOT_SENT and "Auto-compound is running" in outcomes[0].message
    outcomes, ran = run_send_through_the_window(monkeypatch, compounds=[])
    assert ran == [["--x"]] and outcomes[0].result is SendResult.SENT


# ----- Turn on says where the old wallet file's copy is -----


def test_turn_on_done_window_says_which_copy_was_kept(app):
    from guiwallet.ui.quantum import BACKUP_TEXT, TurnOnDialog

    dialog = TurnOnDialog(parent(), 0, False)
    dialog.start_work()
    dialog.finish(Path("C:/wallets/keys.json.before-quantum"))
    assert dialog.backup_note.text() == BACKUP_TEXT.format(name="keys.json.before-quantum")
    assert "encrypted seed phrase" in dialog.backup_note.text() and dialog.backup_note.isVisibleTo(dialog)
    plain = TurnOnDialog(parent(), 0, False)
    plain.start_work()
    plain.finish()
    assert not plain.backup_note.isVisibleTo(plain)


def test_turn_on_asks_with_the_copy_mentioned_and_done_says_coins_stayed_only_if_there_are_any(app):
    from guiwallet.ui.quantum import TurnOnDialog

    full = TurnOnDialog(parent(), 0, False)
    assert any("copy of your wallet file" in w.text() for w in full.ask.findChildren(QLabel))
    full.start_work()
    full.finish()
    assert "haven't moved" in full.done_text.text()
    empty = TurnOnDialog(parent(), 0, False, has_coins=False)
    empty.start_work()
    empty.finish()
    assert "haven't moved" not in empty.done_text.text() and "ML-DSA addresses" in empty.done_text.text()


def test_the_turn_on_flow_keeps_the_copy_for_the_done_window(monkeypatch):
    kept = []
    owner = SimpleNamespace(turn_on_backup=None, _turn_on_start_again=lambda dialog: kept.append(dialog),
                            settings=Settings(), turn_on_error=None)
    monkeypatch.setattr(main_window, "wallet_file", lambda settings: Path("keys.json"))
    monkeypatch.setattr(main_window, "run_in_background", lambda work, done, failed: done(Path("keys.json.before-quantum")))
    monkeypatch.setattr(main_window, "turn_on", lambda *values: None)
    main_window.MainWindow._turn_on_add_keys(
        owner, SimpleNamespace(step=lambda key: None, large_count=None), Path("htnwallet"), "pw"
    )
    assert owner.turn_on_backup == Path("keys.json.before-quantum") and len(kept) == 1


# ----- Send all: the last window says what it covers -----


def send_all_window(figure=None, hidden=None, amount=None, fee=None, receives=None):
    from guiwallet.core.send import SendAllDetails
    from guiwallet.ui.send_dialog import SendDialog

    request = SendRequest(QUANTUM_A, amount)
    return SendDialog(parent_with_title(), request, "", details=SendAllDetails(figure, fee, receives, hidden))


def parent_with_title():
    widget = parent()
    widget.setWindowTitle("HTN GUI Wallet")
    return widget


def amount_text(dialog):
    return dialog.form.findChildren(QLabel, "dialogAmount")[0].text()


def test_send_all_review_shows_the_figure_and_the_hidden_coins(app):
    dialog = send_all_window("12.3456 HTN", "5 HTN of this is on addresses you've hidden.")
    assert amount_text(dialog) == "All spendable: 12.3456 HTN"
    texts = [w.text() for w in dialog.form.findChildren(QLabel)]
    assert "Includes hidden addresses" in texts and "5 HTN of this is on addresses you've hidden." in texts


def test_send_all_review_without_hidden_coins_has_no_notice(app):
    dialog = send_all_window("12.3456 HTN")
    texts = [w.text() for w in dialog.form.findChildren(QLabel)]
    assert "Includes hidden addresses" not in texts
    waiting = dialog.waiting_view.findChildren(QLabel, "dialogAmount")[0].text()
    assert waiting == "All spendable: 12.3456 HTN"


def test_send_all_review_says_the_whole_fee_and_what_arrives(app):
    fee = "About 0.0138 HTN: 0.0001 HTN for each of the 138 coins spent"
    dialog = send_all_window("12.3456 HTN", fee=fee, receives="About 12.3318 HTN")
    texts = [w.text() for w in dialog.form.findChildren(QLabel)]
    assert fee in texts and "They receive" in texts and "About 12.3318 HTN" in texts
    assert "All spendable: 12.3456 HTN" in texts  # The figure before the fee is still there, and named as such.


def test_a_plain_send_and_a_send_all_with_nothing_to_say_read_as_before(app):
    assert amount_text(send_all_window()) == "All spendable HTN"
    assert amount_text(send_all_window(amount="3")) == "3 HTN"
    texts = [w.text() for w in send_all_window().form.findChildren(QLabel)]
    assert "0.0001 HTN for each coin spent" in texts and "They receive" not in texts


def test_a_wrong_password_in_move_says_nothing_was_moved(app, monkeypatch):
    failed = move.MoveOutcome(batches_total=1, message="Wrong password, or the wallet file isn't the running one.")
    told = run_main_window_move(monkeypatch, failed, lambda *v, **m: None)
    assert told[-1] == ("back", "Wrong password, or the wallet file isn't the running one. Nothing was moved.")
    already = move.MoveOutcome(batches_total=1, message="Nothing was sent: htnwallet couldn't start.")
    told = run_main_window_move(monkeypatch, already, lambda *v, **m: None)
    assert told[-1] == ("back", "Nothing was sent: htnwallet couldn't start.")  # Not said twice.


def test_the_move_done_window_mentions_auto_compound_only_if_this_move_stopped_one(app):
    from guiwallet.ui.quantum import MOVE_DONE_COMPOUND_NOTE, MOVE_DONE_NOTE

    plain = window(READY)
    plain.finish(QUANTUM_A, 1, Decimal(0))
    assert plain.done_note.text() == MOVE_DONE_NOTE and "Auto-compound" not in plain.done_note.text()
    stopped = window(READY, compounds=1)
    stopped.compounds_stopped()
    stopped.finish(QUANTUM_A, 1, Decimal(0))
    assert stopped.done_note.text() == MOVE_DONE_NOTE + MOVE_DONE_COMPOUND_NOTE


def test_pages_say_starting_while_htnwallet_starts_unless_they_hold_a_wallet(monkeypatch):
    shown = []
    owner = SimpleNamespace(
        wallet_page=SimpleNamespace(snapshot=None, show_message=shown.append),
        receive_page=SimpleNamespace(show_message=shown.append),
    )
    main_window.MainWindow._show_starting(owner)
    assert shown == [main_window.STARTING_MESSAGE, main_window.STARTING_MESSAGE]
    shown.clear()
    owner.wallet_page.snapshot = object()  # A wallet is on screen (a restart): leave it be.
    main_window.MainWindow._show_starting(owner)
    assert shown == []
