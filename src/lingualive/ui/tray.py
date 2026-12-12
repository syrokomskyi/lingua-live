"""System tray surface."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from lingualive.localization import tr


def make_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(QColor("transparent"))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(28, 113, 216))
    painter.setPen(QColor(255, 255, 255))
    painter.drawRoundedRect(4, 4, 56, 56, 14, 14)
    painter.setPen(QColor(255, 255, 255))
    painter.drawText(pixmap.rect(), 0x84, "LL")  # AlignCenter | TextSingleLine
    painter.end()
    return QIcon(pixmap)


class TrayController:
    def __init__(self, locale: str, callbacks: dict[str, Callable[[], None]], parent=None):
        self.locale = locale
        self.tray = QSystemTrayIcon(make_icon(), parent)
        self.menu = QMenu()
        self.actions: dict[str, object] = {}
        entries = [
            ("pause", "tray.pause"),
            ("resume", "tray.resume"),
            ("show", "tray.show"),
            ("mode", "tray.mode"),
            ("editposition", "tray.editposition"),
            ("settings", "tray.settings"),
            ("history", "tray.history"),
            ("new", "tray.new"),
            ("folder", "tray.folder"),
            ("stopcloud", "tray.stopcloud"),
            ("exit", "tray.exit"),
        ]
        for key, label_key in entries:
            action = self.menu.addAction(tr(locale, label_key))
            if key in callbacks:
                action.triggered.connect(callbacks[key])
            self.actions[key] = action
        self.tray.setContextMenu(self.menu)
        self.tray.setToolTip("LinguaLive")
        self.tray.show()

    def set_status(self, capture: str, cloud: str, archive: str) -> None:
        labels = (
            tr(self.locale, "status.capture"),
            tr(self.locale, "status.cloud"),
            tr(self.locale, "status.archive"),
        )
        self.tray.setToolTip(
            f"LinguaLive — {labels[0]}: {capture} · {labels[1]}: {cloud} · {labels[2]}: {archive}"
        )

    def show_message(self, title: str, message: str) -> None:
        self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 5000)
