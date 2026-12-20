"""Start, and what the app sets up before its windows open."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QLoggingCategory

from guiwallet.app import quiet_qt_logs
from guiwallet.core.settings import Settings
from guiwallet.ui import main_window


def press_start(monkeypatch, tool, keys_file):
    """Run Start against a stand-in window, and say what it did."""
    did = SimpleNamespace(reasons=[], messages=[], started=[])
    owner = SimpleNamespace(
        generation=0,
        settings=Settings(keys_file=keys_file, node_address="node.example:42422"),
        wallet_page=SimpleNamespace(show_message=did.messages.append),
        receive_page=SimpleNamespace(show_message=did.messages.append),
        _show_not_running=did.reasons.append,
        _start_on=lambda *values: did.started.append(values),
    )
    monkeypatch.setattr(main_window, "find_tool", lambda which, folders: tool)
    monkeypatch.setattr(main_window, "installed_version", lambda path: "2.19.3")
    main_window.MainWindow._start(owner)
    return did


def test_start_without_a_wallet_file_says_how_to_get_one(monkeypatch, tmp_path):
    did = press_start(monkeypatch, tmp_path / "htnwallet", str(tmp_path / "keys.json"))
    assert did.started == []
    assert did.reasons == ["No wallet file yet"]
    assert did.messages == [main_window.NO_WALLET_MESSAGE] * 2


def test_start_goes_ahead_with_a_wallet_file(monkeypatch, tmp_path):
    keys = tmp_path / "keys.json"
    keys.write_text("{}")
    did = press_start(monkeypatch, tmp_path / "htnwallet", str(keys))
    assert len(did.started) == 1 and did.reasons == []


def test_a_relative_wallet_file_is_looked_for_where_htnwallet_runs(monkeypatch, tmp_path):
    (tmp_path / "mine.json").write_text("{}")
    did = press_start(monkeypatch, tmp_path / "htnwallet", "mine.json")
    assert len(did.started) == 1 and did.reasons == []


def test_qt_text_input_warnings_are_off():
    try:
        quiet_qt_logs()
        assert not QLoggingCategory("qt.qpa.wayland.textinput").isWarningEnabled()
        assert QLoggingCategory("qt.qpa.wayland").isWarningEnabled()  # Only that one kind.
    finally:
        QLoggingCategory.setFilterRules("")
