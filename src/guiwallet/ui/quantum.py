"""Quantum-safe addresses: the Wallet page's banner and the Turn on window."""

import time

from PySide6.QtCore import QPointF, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from decimal import Decimal
from pathlib import Path

from guiwallet.core.mldsa import MIN_HTNWALLET_TEXT, Banner, LargeWalletError
from guiwallet.core.move import MovePlan
from guiwallet.core.wallet import format_htn_exact
from guiwallet.core.updates import plain_version
from guiwallet.ui import theme
from guiwallet.ui.compound_dialog import BUTTON_WIDTH, _FramedDialog
from guiwallet.ui.send_dialog import _add_detail, _selectable
from guiwallet.ui.widgets import address_text, cycle_icon, fixed_width, label, warn_box

DIALOG_WIDTH = 600
CONTENT_WIDTH = DIALOG_WIDTH - 54  # Less the margins and the frame: what the password field gets.
BANNER_BUTTON_WIDTH = 130

OFFER_TITLE = "Quantum-safe addresses are here"
OFFER_TEXT = (
    "Hoosat now supports ML-DSA addresses, built to resist quantum computers. Your seed phrase stays the same."
)
UPDATE_TITLE = f"Update HTND to {MIN_HTNWALLET_TEXT} or newer"
ON_TITLE = "Quantum-safe addresses are on"
MOVE_FIRST_TEXT = "Your coins are still on older addresses. Move them to a quantum-safe address."
MOVE_MORE_TITLE = "Some coins are on older addresses"
MOVE_MORE_TEXT = "HTN arrived on an older address, perhaps a mining payout. Move it to a quantum-safe address."

TURN_ON_TITLE = "Turn on quantum-safe addresses"
INTRO = (
    "Lets this wallet make quantum-safe (ML-DSA) addresses, using your seed phrase. Your seed phrase stays "
    "the same, so you don't need a new backup, and your balance doesn't change."
)
WHAT_HAPPENS = (
    "First a copy of your wallet file is saved beside it, in case you ever need to go back. Then htnwallet "
    "stops, the new keys are made, and htnwallet starts again. A few seconds, longer on a big wallet while "
    "htnwallet syncs."
)
OUTSIDE = (
    "htnwallet was started outside this app, for example from a .bat file, so the app can't restart it. "
    "Stop it, press Start in this app, then come back here."
)
DONE_TEXT = "This wallet can now make ML-DSA addresses, which are built to resist quantum computers."
DONE_COINS_TEXT = " Your coins haven't moved: they're still on your older addresses."
DONE_COMPOUND_TEXT = " Auto-compound is still stopped; start it again from the Wallet page if you want it."
LARGE_STOPPED = " Auto-compound stays stopped."


def large_wallet_text(error: LargeWalletError) -> str:
    """What turning on costs a wallet that htnwallet found too large for its default run, in plain figures."""
    used = round(error.used, -2)
    hashes = round(error.added, -3)
    megabytes = max(round(error.size_bytes / 1_000_000), 1)
    return (
        f"This wallet is unusually large. It has used about {used:,} addresses, so turning this on adds about "
        f"{hashes:,} key hashes and makes the wallet file about {megabytes} MB. That can take a minute or more, "
        "and starting htnwallet afterwards takes a few seconds longer. Your coins and seed phrase aren't "
        "affected, and a copy of the wallet file is kept. Type your password again and press Turn on to go ahead."
    )


BACKUP_TEXT = (
    "A copy of your wallet file from before was saved as {name}, in the same folder. It holds your encrypted "
    "seed phrase. Keep it until you've checked that everything works, then delete it or store it somewhere safe."
)
KEEP_OPEN = "Keep the app open until this finishes."

# Each step: its key, then what it says before, during and after.
COMPOUNDS, STOP, KEYS, START, SYNC = "compounds", "stop", "keys", "start", "sync"
_STEP_TEXT = {
    COMPOUNDS: ("Stop auto-compound", "Stopping auto-compound…", "Auto-compound stopped"),
    STOP: ("Stop htnwallet", "Stopping htnwallet…", "htnwallet stopped"),
    KEYS: ("Make quantum-safe keys", "Making quantum-safe keys…", "Quantum-safe keys made"),
    START: ("Starting htnwallet", "Starting htnwallet…", "htnwallet started"),
    SYNC: ("Syncing the wallet", "Syncing the wallet…", "Wallet synced"),
}
NEW_ADDRESS, MOVING, CHECKING = "new address", "moving", "checking"
_STEP_TEXT.update({
    NEW_ADDRESS: ("Make a quantum-safe address", "Making a quantum-safe address…", "Quantum-safe address made"),
    MOVING: ("Move the coins", "Moving the coins…", "Coins moved"),
    CHECKING: ("Check the wallet", "Checking the wallet…", "Wallet checked"),
})
TODO, NOW, DONE = 0, 1, 2


class ShieldIcon(QWidget):
    """A green shield with a tick. Painted, so it follows light and dark mode."""

    def __init__(self, size: int = 34) -> None:
        super().__init__()
        self.setFixedSize(size, size)

    def paintEvent(self, _event) -> None:
        s = self.width()
        green = QColor(theme.colour(theme.GREEN))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.moveTo(s * 0.5, s * 0.06)
        path.lineTo(s * 0.88, s * 0.2)
        path.cubicTo(s * 0.88, s * 0.58, s * 0.72, s * 0.82, s * 0.5, s * 0.95)
        path.cubicTo(s * 0.28, s * 0.82, s * 0.12, s * 0.58, s * 0.12, s * 0.2)
        path.closeSubpath()
        fill = QColor(green)
        fill.setAlpha(40)
        painter.setPen(QPen(green, 2.2))
        painter.setBrush(fill)
        painter.drawPath(path)
        painter.setPen(QPen(green, 2.6, c=Qt.PenCapStyle.RoundCap, j=Qt.PenJoinStyle.RoundJoin))
        painter.drawPolyline([QPointF(s * 0.33, s * 0.5), QPointF(s * 0.46, s * 0.63), QPointF(s * 0.68, s * 0.38)])
        painter.end()


SHIELD_MARK_SIZE = 16  # The small shield before a quantum-safe address.
QUANTUM_SAFE = "QUANTUM-SAFE"


def _paint_small_shield(painter: QPainter, size: float) -> None:
    green = QColor(theme.colour(theme.GREEN))
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.moveTo(size * 0.5, size * 0.06)
    path.lineTo(size * 0.9, size * 0.2)
    path.cubicTo(size * 0.9, size * 0.58, size * 0.72, size * 0.84, size * 0.5, size * 0.96)
    path.cubicTo(size * 0.28, size * 0.84, size * 0.1, size * 0.58, size * 0.1, size * 0.2)
    path.closeSubpath()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(green)
    painter.drawPath(path)
    painter.setPen(QPen(QColor("#0B1120"), size * 0.11, c=Qt.PenCapStyle.RoundCap, j=Qt.PenJoinStyle.RoundJoin))
    painter.drawPolyline(
        [QPointF(size * 0.32, size * 0.5), QPointF(size * 0.46, size * 0.64), QPointF(size * 0.69, size * 0.38)]
    )


class ShieldMark(QWidget):
    """The small green shield before a quantum-safe address: QUANTUM-SAFE on hover."""

    def __init__(self, size: int = SHIELD_MARK_SIZE) -> None:
        super().__init__()
        self.setFixedSize(size, size)
        self.setToolTip(QUANTUM_SAFE)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        _paint_small_shield(painter, self.width())
        painter.end()


def shield_icon(size: int = SHIELD_MARK_SIZE) -> QIcon:
    """The same shield as an icon, for lists of addresses in a drop-down."""
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    _paint_small_shield(painter, size)
    painter.end()
    return QIcon(pixmap)


def blank_mark(size: int = SHIELD_MARK_SIZE) -> QWidget:
    """Takes a shield's room, so every address in a list lines up."""
    spacer = QWidget()
    spacer.setFixedSize(size, size)
    return spacer


class StepMark(QWidget):
    """A green tick when done, circling arrows while under way, a grey ring before."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(20, 20)
        self.state = TODO

    def set_state(self, state: int) -> None:
        self.state = state
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.state == NOW:
            cycle_icon(theme.AMBER).paint(painter, QRect(1, 1, 18, 18))
        elif self.state == DONE:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.colour(theme.GREEN)))
            painter.drawEllipse(2, 2, 16, 16)
            painter.setPen(QPen(QColor("#0B1120"), 2.2, c=Qt.PenCapStyle.RoundCap, j=Qt.PenJoinStyle.RoundJoin))
            painter.drawPolyline([QPointF(6, 10.5), QPointF(9, 13.5), QPointF(14.5, 7)])
        else:
            painter.setPen(QPen(QColor(theme.colour("#4F5A73")), 1.8))
            painter.drawEllipse(QPointF(10, 10), 7, 7)
        painter.end()


class QuantumBanner(QWidget):
    """Between the Wallet page's figures and its addresses: the offer to turn quantum-safe addresses on,
    or, once they are on, the offer to move coins that are still on older addresses. It stays as long as
    there's something to do. Beside it, the amber note that htnwallet is too old for this app."""

    turn_on_clicked = Signal()
    move_clicked = Signal()
    updates_clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 12)  # The gap above the address table goes with it.
        frame = QFrame()
        frame.setObjectName("quantumNote")
        row = QHBoxLayout(frame)
        row.setContentsMargins(14, 11, 14, 11)
        row.setSpacing(12)
        row.addWidget(ShieldIcon(), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label("", "quantumTitle")
        self.text = label("")
        self.text.setWordWrap(True)
        words.addWidget(self.title)
        words.addWidget(self.text)
        row.addLayout(words, stretch=1)
        self.turn_on_button = QPushButton("Turn on")
        self.turn_on_button.setObjectName("primary")
        self.turn_on_button.clicked.connect(self.turn_on_clicked)
        self.move_button = QPushButton("Move coins")
        self.move_button.setObjectName("primary")
        self.move_button.clicked.connect(self.move_clicked)
        fixed_width(BANNER_BUTTON_WIDTH, self.turn_on_button, self.move_button)
        for button in (self.turn_on_button, self.move_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAutoDefault(False)
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.note = frame
        holder.addWidget(frame)

        # htnwallet older than the app needs: amber, like the app's other warnings.
        self.old = QFrame()
        self.old.setObjectName("notice")
        old_row = QHBoxLayout(self.old)
        old_row.setContentsMargins(14, 11, 12, 11)
        old_row.setSpacing(14)
        old_words = QVBoxLayout()
        old_words.setSpacing(3)
        self.old_title = label(UPDATE_TITLE, "noticeTitle")
        self.old_text = label("")
        self.old_text.setWordWrap(True)
        old_words.addWidget(self.old_title)
        old_words.addWidget(self.old_text)
        old_row.addLayout(old_words, 1)
        self.updates_button = QPushButton("Show updates")
        self.updates_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.updates_button.setAutoDefault(False)
        self.updates_button.clicked.connect(self.updates_clicked)
        fixed_width(BANNER_BUTTON_WIDTH, self.updates_button)
        old_row.addWidget(self.updates_button, 0, Qt.AlignmentFlag.AlignVCenter)
        holder.addWidget(self.old)

        self.banner: Banner | None = None
        self.too_old = False
        self.hide()

    def show_banner(self, banner: Banner | None, version: str | None = None) -> None:
        self.too_old = False
        self.banner = banner
        if banner is None:
            self.hide()
            return
        if banner is Banner.OFFER:
            self.title.setText(OFFER_TITLE)
            self.text.setText(OFFER_TEXT)
        elif banner is Banner.MOVE_FIRST:
            self.title.setText(ON_TITLE)
            self.text.setText(MOVE_FIRST_TEXT)
        else:
            self.title.setText(MOVE_MORE_TITLE)
            self.text.setText(MOVE_MORE_TEXT)
        self.turn_on_button.setVisible(banner is Banner.OFFER)
        self.move_button.setVisible(banner is not Banner.OFFER)
        self.note.show()
        self.old.hide()
        self.show()

    def show_too_old(self, version: str | None) -> None:
        """htnwallet is older than this app needs, so nothing else shows."""
        self.too_old = True
        self.banner = None
        shown = plain_version(version) or version or "unknown"
        self.old_text.setText(
            f"This version of the app needs htnwallet {MIN_HTNWALLET_TEXT} or newer, for quantum-safe addresses. "
            f"Yours is {shown}. Download the latest HTND, put it in your HTND folder, then press Start."
        )
        self.note.hide()
        self.old.show()
        self.show()


class _Step(QWidget):
    def __init__(self, key: str, count: int = 0) -> None:
        super().__init__()
        self.key = key
        self.texts = _STEP_TEXT[key]
        if count:
            self.texts = (*self.texts[:2], f"{self.texts[2]} ({count})")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.mark = StepMark()
        self.words = label("", "dialogValue")
        self.time = label("", "muted")
        row.addWidget(self.mark)
        row.addWidget(self.words, stretch=1)
        row.addWidget(self.time)
        self.set_state(TODO)

    def set_state(self, state: int) -> None:
        self.mark.set_state(state)
        self.words.setText(self.texts[state])
        theme.set_style(self.words, "color: #667089;" if state == TODO else "")
        if state != NOW:
            self.time.setText("")


class _QuantumDialog(_FramedDialog):
    """The shared sizing of this module's windows: fixed width, exactly as tall as their contents."""

    def __init__(self, parent: QWidget, title: str) -> None:
        super().__init__(parent, title)
        self.setFixedWidth(DIALOG_WIDTH)
        self._refitting = False
        self.title_label = self.layout_.itemAt(0).widget()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._set_height()  # Now that the style sheet and fonts apply: sizes asked before were guesses.
        QTimer.singleShot(0, self._refit)

    def _button_row(self) -> QHBoxLayout:
        return self.layout_.itemAt(self.layout_.count() - 1).layout()

    def _fit(self) -> None:
        """Wrapped text makes Qt guess the height too generously, leaving a gap: measure it at the real width."""
        self._set_height()
        if not self._refitting:  # Text that has just changed is measured again once it's laid out.
            self._refitting = True
            QTimer.singleShot(0, self._refit)

    def _refit(self) -> None:
        self._set_height()
        self._refitting = False

    def _set_height(self) -> None:
        layout = self.layout()
        layout.activate()
        height = layout.totalHeightForWidth(DIALOG_WIDTH)
        if height < 0:  # Qt has no measurement for this width (seen on Linux): use its usual size.
            height = layout.totalSizeHint().height()
        self.setFixedSize(DIALOG_WIDTH, height)
        self._grow_for_wrapped_text()

    def _grow_for_wrapped_text(self) -> None:
        """Wrapped text inside a box beside a button can need more lines than Qt allowed for, especially in the
        wider fonts Linux uses, which squeezes what's below it. Once laid out, give any such text its room."""
        if not self.isVisible():
            return
        for _ in range(4):
            self.layout().activate()
            extra = 0
            for text in self.findChildren(QLabel):
                if text.isVisibleTo(self) and text.wordWrap() and text.width() > 0:
                    needed = text.heightForWidth(text.width())
                    if needed > text.height() + 1:
                        extra += needed - text.height()
            if extra <= 0:
                return
            self.setFixedSize(DIALOG_WIDTH, self.height() + extra)


class TurnOnDialog(_QuantumDialog):
    """Asks for the password, then shows each step while the main window does them, then the result.

    The main window drives it: start_work, step, finish, and back_with_error or failed_after_keys."""

    turn_on_requested = Signal(str)  # The password.

    def __init__(self, parent: QWidget, compounds: int, outside: bool, has_coins: bool = True) -> None:
        super().__init__(parent, TURN_ON_TITLE)
        self.compounds = compounds
        self.has_coins = has_coins  # With none, there is nothing to say about coins staying put.

        # Asking.
        self.ask = QWidget()
        ask = QVBoxLayout(self.ask)
        ask.setContentsMargins(0, 0, 0, 0)
        ask.setSpacing(12)
        intro = label(INTRO, "subtitle")
        intro.setWordWrap(True)
        ask.addWidget(intro)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        _add_detail(grid, 0, "What happens", _selectable(WHAT_HAPPENS, "dialogValue", wrap=True))
        if compounds:
            running = "1 is running. It's stopped first" if compounds == 1 else (
                f"{compounds} are running. They're all stopped first"
            )
            _add_detail(grid, 1, "Auto-compound", _selectable(
                f"{running}, and stay{'s' if compounds == 1 else ''} stopped: start "
                f"{'it' if compounds == 1 else 'them'} again from the Wallet page afterwards.",
                "dialogValue", wrap=True))
        grid.setColumnStretch(1, 1)
        ask.addLayout(grid)
        if outside:
            ask.addWidget(warn_box(OUTSIDE, CONTENT_WIDTH))
        self.ask_layout = ask
        self.password_label = label("Wallet password", "subtitle")
        ask.addWidget(self.password_label)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setEnabled(not outside)
        ask.addWidget(self.password)
        self.layout_.addWidget(self.ask)
        self.large_count: int | None = None  # Set once htnwallet has refused the default run as too big.
        self.large_notice: QLabel | None = None

        # Working, and done.
        self.work = QWidget()
        work = QVBoxLayout(self.work)
        work.setContentsMargins(0, 0, 0, 0)
        work.setSpacing(12)
        self.done_text = label("", "dialogValue")
        self.done_text.setWordWrap(True)
        self.done_text.hide()
        work.addWidget(self.done_text)
        self.backup_note = label("", "dialogValue")
        self.backup_note.setWordWrap(True)
        self.backup_note.hide()
        work.addWidget(self.backup_note)
        box = QFrame()
        box.setObjectName("card")
        rows = QVBoxLayout(box)
        rows.setContentsMargins(16, 12, 16, 12)
        rows.setSpacing(9)
        keys = ([COMPOUNDS] if compounds else []) + [STOP, KEYS, START, SYNC]
        self.steps = {key: _Step(key, compounds if key == COMPOUNDS else 0) for key in keys}
        for step in self.steps.values():
            rows.addWidget(step)
        work.addWidget(box)
        self.keep_open = label(KEEP_OPEN, "muted")
        work.addWidget(self.keep_open)
        self.work.hide()
        self.layout_.addWidget(self.work)

        self.cancel_button, self.turn_on_button = self._buttons("Cancel", "Turn on")
        self.turn_on_button.setEnabled(False)
        self.password.textChanged.connect(self._enable)
        self.turn_on_button.clicked.connect(self._turn_on_clicked)
        self.done_button = QPushButton("Done")
        self.done_button.setObjectName("primary")
        self.done_button.setAutoDefault(False)
        fixed_width(BUTTON_WIDTH, self.done_button)
        self.done_button.clicked.connect(self.accept)
        self.done_button.hide()
        self._button_row().addWidget(self.done_button)  # In the same row, shown in place of the other two.

        self.current: str | None = None
        self.step_started = 0.0
        self.clock = QTimer(self, interval=1000)
        self.clock.timeout.connect(self._tick)
        self.password.setFocus()
        self._fit()

    def _enable(self) -> None:
        self.turn_on_button.setEnabled(bool(self.password.text()) and self.password.isEnabled() and not self.busy)

    def _turn_on_clicked(self) -> None:
        if self.password.text():
            self.turn_on_requested.emit(self.password.text())

    # ----- Driven by the main window -----

    def start_work(self) -> None:
        self.busy = True
        self.password.clear()  # It has been taken: it isn't left in the window.
        self.error.hide()
        self.ask.hide()
        self.work.show()
        for step in self.steps.values():
            step.set_state(TODO)
        self.cancel_button.setEnabled(False)
        self.turn_on_button.setEnabled(False)
        self.turn_on_button.setText("Working…")
        self._fit()

    def step(self, key: str) -> None:
        """Mark every step before this one done, and this one under way."""
        if key not in self.steps:
            return
        reached = False
        for step_key, step in self.steps.items():
            if step_key == key:
                reached = True
                step.set_state(NOW)
            elif not reached:
                step.set_state(DONE)
        self.current = key
        self.step_started = time.monotonic()
        self._tick()
        self.clock.start()

    def _tick(self) -> None:
        if self.current is None:
            return
        seconds = int(time.monotonic() - self.step_started)
        self.steps[self.current].time.setText(f"{seconds // 60}:{seconds % 60:02d}")

    def finish(self, backup: Path | None = None) -> None:
        """`backup` is the copy of the old wallet file that was kept, which is said where it is."""
        self.clock.stop()
        self.current = None
        for step in self.steps.values():
            step.set_state(DONE)
        self.busy = False
        self.title_label.setText(ON_TITLE)
        self.done_text.setText(
            DONE_TEXT + (DONE_COINS_TEXT if self.has_coins else "") + (DONE_COMPOUND_TEXT if self.compounds else "")
        )
        self.done_text.show()
        if backup is not None:
            self.backup_note.setText(BACKUP_TEXT.format(name=backup.name))
            self.backup_note.show()
        self.keep_open.hide()
        self.cancel_button.hide()
        self.turn_on_button.hide()
        self.done_button.show()
        self._fit()

    def _back_to_ask(self) -> None:
        self.clock.stop()
        self.current = None
        self.busy = False
        self.work.hide()
        self.ask.show()
        self.password.clear()
        self.cancel_button.setEnabled(True)
        self.turn_on_button.setText("Turn on")
        self._enable()
        self.password.setFocus()

    def back_with_error(self, message: str) -> None:
        """Nothing was added: back to the password, with why."""
        self._back_to_ask()
        self.error.setText(message)
        self.error.show()
        self._fit()

    def ask_again_large(self, error: LargeWalletError) -> None:
        """htnwallet refused the default run because the wallet is big. Nothing was changed: say what going
        ahead costs, and the next Turn on asks htnwallet for exactly that."""
        self.large_count = error.count
        self._back_to_ask()
        self.error.hide()
        if self.large_notice is not None:  # Asked and refused again: replace it, never stack a second one.
            self.ask_layout.removeWidget(self.large_notice)
            self.large_notice.setParent(None)
            self.large_notice.deleteLater()
        text = large_wallet_text(error) + (LARGE_STOPPED if self.compounds else "")
        self.large_notice = warn_box(text, CONTENT_WIDTH)
        self.ask_layout.insertWidget(self.ask_layout.indexOf(self.password_label), self.large_notice)
        self._fit()

    def failed_after_keys(self, message: str) -> None:
        """The keys were added, but what came after failed, such as starting htnwallet again."""
        self.clock.stop()
        if self.current is not None:
            self.steps[self.current].set_state(TODO)
        self.current = None
        self.busy = False
        self.keep_open.hide()
        self.error.setText(message)
        self.error.show()
        self.cancel_button.hide()
        self.turn_on_button.hide()
        self.done_button.setText("Close")
        self.done_button.show()
        self._fit()

    def show_error(self, message: str) -> None:
        self.back_with_error(message)


# ----- Move coins -----

MOVE_TITLE = "Move coins to a quantum-safe address"
MOVE_INTRO_NEW = (
    "Sends every coin on your older addresses to a new quantum-safe address in this wallet. Your balance "
    "stays the same, less a small fee."
)
MOVE_INTRO_CHOICE = (
    "Sends every coin on your older addresses to one of your quantum-safe addresses. Your balance stays "
    "the same, less a small fee."
)
NEW_TARGET_TEXT = "A new quantum-safe address"
MOVE_HOW_LONG = "About a minute for most wallets. Moved coins can be spent again about 3 minutes later."
STOP_FIRST_TITLE = "Stop auto-compound first"


def compound_running_text(count: int) -> str:
    """Which addresses an auto-compound is moving coins on, as a sentence. 0 when that isn't known."""
    if count == 1:
        return "It's running on one of your addresses and keeps moving its coins."
    if count > 1:
        return f"It's running on {count} of your addresses and keeps moving their coins."
    return "It's running and keeps moving your coins."


STOP_FIRST_TEXT = "{sentence} Coins can't be moved while it runs."
DONE_TITLE = "Your coins are quantum-safe"
DONE_LEFTOVER_TITLE = "Most of your coins are quantum-safe"
PART_WAY_TITLE = "Some coins may not have moved"
UNCHECKED_TITLE = "Your coins were sent"


def unchecked_text(sends: int) -> str:
    """Every send went through, but the wallet couldn't be read afterwards."""
    went = "The send went through" if sends == 1 else f"All {sends} sends went through"
    return f"{went}, but the app couldn't check the result. Look at the Wallet page in a few minutes."

MOVE_DONE_NOTE = "Moved coins can be spent again in about 3 minutes."
MOVE_DONE_COMPOUND_NOTE = " Auto-compound is still stopped: start it again from the Wallet page if you want it."
PAYOUT_REMINDER = (
    "If you mine to this wallet, change your pool's payout address to a quantum-safe one, or new rewards "
    "keep arriving on an older address."
)
FEE_PER_COIN = Decimal("0.0001")


def _htn(amount: Decimal) -> str:
    return f"{format_htn_exact(amount)} HTN"


class MoveDialog(_QuantumDialog):
    """Moves the coins on older addresses to a quantum-safe address.

    It asks which address and for the password, with a Stop auto-compound button while one is running
    (nothing moves until every auto-compound is stopped), then shows the steps the main window does."""

    move_requested = Signal(str, object)  # The password, and the address to move to: None makes a new one.
    stop_compounds_requested = Signal()

    def __init__(
        self,
        parent: QWidget,
        plan: MovePlan,
        targets: list[str],
        labels: dict[str, str],
        compounds: int,
        compounding_addresses: int = 0,
    ) -> None:
        super().__init__(parent, MOVE_TITLE)
        self.plan = plan
        self.compounds = compounds
        self.compounds_running = compounds > 0
        self.stopped_here = False
        self.made_address: str | None = None  # A new address made for this move, kept for a retry.

        self.ask = QWidget()
        ask = QVBoxLayout(self.ask)
        ask.setContentsMargins(0, 0, 0, 0)
        ask.setSpacing(12)
        intro = label(MOVE_INTRO_CHOICE if targets else MOVE_INTRO_NEW, "subtitle")
        intro.setWordWrap(True)
        ask.addWidget(intro)

        self.stop_box = QFrame()
        self.stop_box.setObjectName("notice")
        row = QHBoxLayout(self.stop_box)
        row.setContentsMargins(14, 11, 12, 11)
        row.setSpacing(14)
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(label(STOP_FIRST_TITLE, "noticeTitle"))
        stop_text = label(STOP_FIRST_TEXT.format(sentence=compound_running_text(compounding_addresses)))
        stop_text.setWordWrap(True)
        words.addWidget(stop_text)
        row.addLayout(words, 1)
        self.stop_button = QPushButton("Stop auto-compound")
        self.stop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_button.setAutoDefault(False)
        fixed_width(150, self.stop_button)
        self.stop_button.clicked.connect(self._stop_clicked)
        row.addWidget(self.stop_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.stop_box.setVisible(self.compounds_running)
        ask.addWidget(self.stop_box)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        self.from_value = _selectable(self._from_text(), "dialogValue", wrap=True)
        _add_detail(grid, 0, "From", self.from_value)
        self.target = QComboBox()
        if targets:
            for address in targets:
                self.target.addItem(address_text(address, labels), address)
                self.target.setItemData(self.target.count() - 1, address, Qt.ItemDataRole.ToolTipRole)
                self.target.setItemIcon(self.target.count() - 1, shield_icon())
            self.target.addItem(NEW_TARGET_TEXT, None)
            grid.addWidget(label("To", "subtitle"), 1, 0)
            grid.addWidget(self.target, 1, 1)
        else:
            self.target.addItem(NEW_TARGET_TEXT, None)
            _add_detail(grid, 1, "To", _selectable(f"{NEW_TARGET_TEXT} in this wallet", "dialogValue", wrap=True))
        fee = (f"About {_htn(FEE_PER_COIN * plan.coins)} ({_htn(FEE_PER_COIN)} for each coin)"
               if plan.coins else f"{_htn(FEE_PER_COIN)} for each coin")
        _add_detail(grid, 2, "Fee", _selectable(fee, "dialogValue", wrap=True))
        value = _selectable("Stopped. Start it again from the Wallet page afterwards.", "dialogValue", wrap=True)
        _add_detail(grid, 3, "Auto-compound", value)
        self.compound_row = (grid.itemAtPosition(3, 0).widget(), value)  # Its name and its value.
        value.hide()
        self.compound_row[0].hide()
        _add_detail(grid, 4, "How long", _selectable(MOVE_HOW_LONG, "dialogValue", wrap=True))
        grid.setColumnStretch(1, 1)
        self.grid = grid
        ask.addLayout(grid)
        ask.addWidget(label("Wallet password", "subtitle"))
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        ask.addWidget(self.password)
        self.layout_.addWidget(self.ask)

        # Working, and done.
        self.work = QWidget()
        work = QVBoxLayout(self.work)
        work.setContentsMargins(0, 0, 0, 0)
        work.setSpacing(12)
        self.result_grid = QGridLayout()
        self.result_grid.setHorizontalSpacing(16)
        self.result_grid.setVerticalSpacing(8)
        self.result_box = QWidget()
        self.result_box.setLayout(self.result_grid)
        self.result_box.hide()
        work.addWidget(self.result_box)
        self.steps_box = QFrame()
        self.steps_box.setObjectName("card")
        self.steps_rows = QVBoxLayout(self.steps_box)
        self.steps_rows.setContentsMargins(16, 12, 16, 12)
        self.steps_rows.setSpacing(9)
        work.addWidget(self.steps_box)
        self.keep_open = label(KEEP_OPEN, "muted")
        work.addWidget(self.keep_open)
        self.finish_notes = QWidget()
        notes = QVBoxLayout(self.finish_notes)
        notes.setContentsMargins(0, 0, 0, 0)
        notes.setSpacing(12)
        self.done_note = label(MOVE_DONE_NOTE, "muted")
        self.done_note.setWordWrap(True)
        notes.addWidget(self.done_note)
        notes.addWidget(warn_box(PAYOUT_REMINDER, CONTENT_WIDTH))
        self.finish_notes.hide()
        work.addWidget(self.finish_notes)
        self.work.hide()
        self.layout_.addWidget(self.work)

        self.cancel_button, self.move_button = self._buttons("Cancel", "Move coins")
        self.password.textChanged.connect(self._enable)
        self.move_button.clicked.connect(self._move_clicked)
        self.done_button = QPushButton("Done")
        self.done_button.setObjectName("primary")
        self.done_button.setAutoDefault(False)
        fixed_width(BUTTON_WIDTH, self.done_button)
        self.done_button.clicked.connect(self.accept)
        self.done_button.hide()
        self._button_row().addWidget(self.done_button)  # In the same row, shown in place of the other two.

        self.steps: dict[str, _Step] = {}
        self.current: str | None = None
        self.step_started = 0.0
        self.clock = QTimer(self, interval=1000)
        self.clock.timeout.connect(self._tick)
        self._enable()
        self.password.setFocus()
        self._fit()

    def _from_text(self) -> str:
        plan = self.plan
        if not plan.can_move:
            if plan.pending > 0:
                return (f"Nothing on older addresses can be moved yet: {_htn(plan.pending)} is still pending. "
                        "Try again in a few minutes.")
            return "There's nothing on older addresses to move."
        count = len(plan.addresses)
        text = f"{count} older address{'es' if count != 1 else ''}: {_htn(plan.spendable)}"
        if plan.coins:
            text += f" in {plan.coins} coin{'s' if plan.coins != 1 else ''}"
        if plan.pending > 0:
            text += f". {_htn(plan.pending)} more is still pending: the Wallet page offers to move it later."
        return text

    def set_plan(self, plan: MovePlan) -> None:
        """What the wallet holds now, when it has changed since the window opened."""
        self.plan = plan
        self.from_value.setText(self._from_text())
        self._enable()
        self._fit()

    def _enable(self) -> None:
        ready = self.plan.can_move and not self.compounds_running and not self.busy
        self.move_button.setEnabled(ready and bool(self.password.text()))
        self.password.setEnabled(not self.compounds_running and not self.busy)

    def _move_clicked(self) -> None:
        if self.password.text() and self.move_button.isEnabled():
            self.move_requested.emit(self.password.text(), self.target.currentData())

    # ----- Stopping auto-compound -----

    def _stop_clicked(self) -> None:
        self.stop_button.setEnabled(False)
        self.stop_button.setText("Stopping…")
        self.stop_compounds_requested.emit()

    def compounds_stopped(self) -> None:
        self.compounds_running = False
        self.stopped_here = True
        self.stop_box.hide()
        self.compound_row[0].show()
        self.compound_row[1].show()
        self._enable()
        self.password.setFocus()
        self._fit()

    def stop_failed(self, message: str) -> None:
        self.stop_button.setEnabled(True)
        self.stop_button.setText("Stop auto-compound")
        self.error.setText(message)
        self.error.show()
        self._fit()

    def compounds_found(self, count: int) -> None:
        """A fresh look found an auto-compound running that the window didn't know about."""
        self.compounds_running = True
        self.stop_button.setEnabled(True)
        self.stop_button.setText("Stop auto-compound")
        self.stop_box.show()
        self.compound_row[0].hide()
        self.compound_row[1].hide()
        self._enable()
        self._fit()

    # ----- Driven by the main window -----

    def start_work(self, new_address: bool) -> None:
        self.busy = True
        self.password.clear()  # It has been taken: it isn't left in the window.
        self.error.hide()
        self.ask.hide()
        while self.steps_rows.count():
            item = self.steps_rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        keys = ([NEW_ADDRESS] if new_address else []) + [MOVING, CHECKING]
        self.steps = {key: _Step(key) for key in keys}
        for step in self.steps.values():
            self.steps_rows.addWidget(step)
        self.work.show()
        self.cancel_button.setEnabled(False)
        self.move_button.setEnabled(False)
        self.move_button.setText("Working…")
        self._fit()

    def step(self, key: str, detail: str = "") -> None:
        """Mark every step before this one done, and this one under way. `detail` follows the words."""
        if key not in self.steps:
            return
        reached = False
        for step_key, step in self.steps.items():
            if step_key == key:
                reached = True
                step.set_state(NOW)
                if detail:
                    step.words.setText(f"{step.texts[NOW][:-1]} {detail}…")
            elif not reached:
                step.set_state(DONE)
        if self.current != key:
            self.step_started = time.monotonic()
        self.current = key
        self._tick()
        self.clock.start()

    def _tick(self) -> None:
        if self.current is None or self.current not in self.steps:
            return
        seconds = int(time.monotonic() - self.step_started)
        self.steps[self.current].time.setText(f"{seconds // 60}:{seconds % 60:02d}")

    def _show_result(self, rows: list[tuple[str, QWidget]]) -> None:
        for index, (name, value) in enumerate(rows):
            _add_detail(self.result_grid, index, name, value)
        self.result_grid.setColumnStretch(1, 1)
        self.result_box.show()

    def finish(self, target: str, transactions: int, left_pending: Decimal) -> None:
        self.clock.stop()
        self.current = None
        self.busy = False
        self.title_label.setText(DONE_LEFTOVER_TITLE if left_pending > 0 else DONE_TITLE)
        rows = [
            ("Moved", _selectable(f"{_htn(self.plan.spendable)}, less the fee, in {transactions} "
                                  f"transaction{'s' if transactions != 1 else ''}", "dialogValue", wrap=True)),
            # An address has no spaces to wrap at, and Linux's wider monospace font cuts a whole one off:
            # split in two for display.
            ("To", _selectable("\n".join([target[:34], target[34:]]), "fullAddress")),
        ]
        if left_pending > 0:
            rows.append(("Waiting", _selectable(
                f"{_htn(left_pending)} arrived in the last few minutes and can't be spent yet. The Wallet page "
                "offers to move it once it can.", "dialogValue", wrap=True)))
        self._show_result(rows)
        self.steps_box.hide()
        self.keep_open.hide()
        # Only when this move stopped an auto-compound is there one to start again.
        self.done_note.setText(MOVE_DONE_NOTE + (MOVE_DONE_COMPOUND_NOTE if self.stopped_here else ""))
        self.finish_notes.show()
        self.cancel_button.hide()
        self.move_button.hide()
        self.done_button.show()
        self._fit()

    def back_with_error(self, message: str) -> None:
        """Nothing was sent: back to the password, with why."""
        self.clock.stop()
        self.current = None
        self.busy = False
        self.work.hide()
        self.ask.show()
        self.password.clear()
        self.cancel_button.setEnabled(True)
        self.move_button.setText("Move coins")
        self._enable()
        self.error.setText(message)
        self.error.show()
        self.password.setFocus()
        self._fit()

    def stopped_part_way(self, message: str, moved: int, total: int) -> None:
        """Coins were or may have been sent, and the usual finish can't be shown: nothing is hidden.

        `moved` of `total` sends went through. When that is all of them, only the check afterwards failed."""
        self.clock.stop()
        self.current = None
        self.busy = False
        self.steps_box.hide()
        self.keep_open.hide()
        self.title_label.setText(UNCHECKED_TITLE if moved == total else PART_WAY_TITLE)
        self.error.setText(message)
        self.error.show()
        self.cancel_button.hide()
        self.move_button.hide()
        self.done_button.setText("Close")
        self.done_button.show()
        self._fit()

    def show_error(self, message: str) -> None:
        self.back_with_error(message)


# ----- Making an address before the wallet is quantum-safe -----

NOT_YET_TITLE = "This wallet isn't quantum-safe yet"
NOT_YET_TEXT = (
    "A new address would be an ordinary one, like the addresses you have now. Ordinary addresses aren't "
    "built to resist quantum computers."
)
NOT_YET_MORE = (
    "Turn on quantum-safe addresses first, and every new address will be quantum-safe. Your seed phrase "
    "stays the same."
)
SURE_TITLE = "Make an ordinary address?"
SURE_TEXT = (
    "Are you sure you want an ordinary address instead? Coins sent to it won't be quantum-safe until you "
    "move them."
)
TURN_ON_CHOICE, CONTINUE_CHOICE = "turn on", "continue"


class _ChoiceDialog(_QuantumDialog):
    """A question with two answers. `choice` is what was picked, or None if the window was closed."""

    def __init__(self, parent: QWidget, title: str, other_text: str, turn_on_text: str = "Turn on") -> None:
        super().__init__(parent, title)
        self.choice: str | None = None
        self._other_text, self._turn_on_text = other_text, turn_on_text

    def _finish_layout(self) -> None:
        other, turn_on = self._buttons(self._other_text, self._turn_on_text)
        other.clicked.disconnect()
        other.clicked.connect(lambda: self._pick(CONTINUE_CHOICE))
        turn_on.clicked.connect(lambda: self._pick(TURN_ON_CHOICE))
        self._fit()

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.accept()


class NotYetQuantumDialog(_ChoiceDialog):
    """The first notice, when an address is asked for in a wallet that hasn't turned quantum-safe addresses on."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, NOT_YET_TITLE, "Continue")
        text = label(NOT_YET_TEXT, "dialogValue")
        text.setWordWrap(True)
        self.layout_.addWidget(text)
        more = label(NOT_YET_MORE, "subtitle")
        more.setWordWrap(True)
        self.layout_.addWidget(more)
        self._finish_layout()


class SureOrdinaryDialog(_ChoiceDialog):
    """The second prompt, before an ordinary address is made."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, SURE_TITLE, "Make ordinary")
        note = QFrame()
        note.setObjectName("quantumNote")
        row = QHBoxLayout(note)
        row.setContentsMargins(14, 11, 14, 11)
        row.setSpacing(12)
        row.addWidget(ShieldIcon(), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(label(OFFER_TITLE, "quantumTitle"))
        body = label("Hoosat now supports ML-DSA addresses, built to resist quantum computers.")
        body.setWordWrap(True)
        words.addWidget(body)
        row.addLayout(words, stretch=1)
        self.layout_.addWidget(note)
        text = label(SURE_TEXT, "dialogValue")
        text.setWordWrap(True)
        self.layout_.addWidget(text)
        self._finish_layout()
