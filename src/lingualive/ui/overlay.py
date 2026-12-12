"""Always-on-top scrolling subtitle feed occupying half the screen."""

from __future__ import annotations

import sys
from collections import deque

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget


def _win32_click_through(hwnd: int) -> bool:
    """Make the window transparent to mouse input at the OS level.

    Qt's WA_TransparentForMouseEvents is unreliable for cross-application
    click-through on Windows; the reliable mechanism is the layered+transparent
    extended style pair, which makes hit-testing return HTTRANSPARENT so input
    falls through to whatever window is beneath.
    """
    try:
        import ctypes

        user32 = ctypes.windll.user32
        style = user32.GetWindowLongW(hwnd, -20)
        wanted = style | 0x00080000 | 0x00000020
        if wanted != style:
            user32.SetWindowLongW(hwnd, -20, wanted)
        return bool(user32.GetWindowLongW(hwnd, -20) & 0x00000020)
    except Exception:
        return False


PLACEMENTS = ("bottom", "top")
COLUMN_SPACING = 24
ROW_SPACING = 6
MARGIN_X = 16
MARGIN_Y = 10
MARGIN_BOTTOM_EXTRA = 18


class OverlayWindow(QWidget):
    def __init__(self, config_overlay: dict, locale: str = "en"):
        super().__init__()
        self.locale = locale
        self.mode = str(config_overlay.get("mode", "target"))
        self.placement = str(config_overlay.get("placement", "bottom"))
        if self.placement not in PLACEMENTS:
            self.placement = "bottom"
        self.monitor = int(config_overlay.get("monitor", 0))
        self.hide_after_seconds = int(config_overlay.get("hide_after_seconds", 6))
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.opacity = float(config_overlay.get("opacity", 0.82))
        self._font_size = int(config_overlay.get("font_size", 28))
        self._phrases: deque[dict] = deque()
        self._row_widgets: deque[QWidget] = deque()
        self._probe = QLabel(self)
        self._probe.hide()
        self._apply_probe_font()
        self._probe.ensurePolished()
        self._apply_style()
        self._fit_to_screen()

    def _screen_geometry(self):
        screens = QGuiApplication.screens()
        if not screens:
            return self.geometry()
        index = self.monitor if 0 <= self.monitor < len(screens) else 0
        return screens[index].availableGeometry()

    def _five_row_height(self) -> int:
        probe_width = max(50, self._inner_width() - 4)
        self._probe.setText("Xg")
        line = self._probe.heightForWidth(probe_width) + 12
        rows = 5 * line + 4 * ROW_SPACING
        return rows + 2 * MARGIN_Y + MARGIN_BOTTOM_EXTRA

    def _fit_to_screen(self) -> None:
        geo = self._screen_geometry()
        half = max(1, geo.height() // 2)
        width = geo.width()
        self.resize(width, half)
        height = min(geo.height(), max(half, self._five_row_height()))
        self.resize(width, height)
        y = geo.y() if self.placement == "top" else geo.y() + geo.height() - height
        self.move(geo.x(), y)
        self._relayout_rows()

    def _apply_style(self) -> None:
        self.update()

    def paintEvent(self, event) -> None:
        alpha = max(0.0, min(1.0, self.opacity))
        if alpha > 0.0:
            painter = QPainter(self)
            painter.fillRect(self.rect(), QColor(0, 0, 0, int(220 * alpha)))
            painter.end()
        super().paintEvent(event)

    def _font_stylesheet(self) -> str:
        return (
            f"color: white; font-size: {self._font_size}px; font-weight: 600;"
            "background: transparent; padding: 2px 2px 8px 2px;"
        )

    def _apply_probe_font(self) -> None:
        self._probe.setStyleSheet(self._font_stylesheet())
        self._probe.setWordWrap(True)

    def _make_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        label.setStyleSheet(self._font_stylesheet())
        return label

    def _inner_width(self) -> int:
        return max(50, self.width() - 2 * MARGIN_X)

    def _inner_height(self) -> int:
        return max(50, self.height() - 2 * MARGIN_Y - MARGIN_BOTTOM_EXTRA)

    def _display_target(self, phrase: dict) -> str:
        target = (phrase.get("target") or "").strip()
        if phrase.get("stale") and target:
            return f"⌛ {target}"
        return target

    def _measure(self, text: str, width: int) -> int:
        if not text:
            return 0
        self._probe.setText(text)
        return self._probe.heightForWidth(width) + 12

    def _row_height(self, phrase: dict) -> int:
        target = self._display_target(phrase)
        source = (phrase.get("source") or "").strip()
        if self.mode == "bilingual":
            width = max(50, (self._inner_width() - COLUMN_SPACING) // 2) - 4
            height = max(self._measure(target, width), self._measure(source, width))
        else:
            text = target if self.mode == "target" else source
            height = self._measure(text, self._inner_width() - 4)
        return max(height, 8)

    def _build_row(self, phrase: dict) -> QWidget:
        target = self._display_target(phrase)
        source = (phrase.get("source") or "").strip()
        row = QWidget(self)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        if self.mode == "bilingual":
            row_layout.setSpacing(COLUMN_SPACING)
            row_layout.addWidget(self._make_label(target), 1)
            row_layout.addWidget(self._make_label(source), 1)
        else:
            row_layout.setSpacing(0)
            text = target if self.mode == "target" else source
            row_layout.addWidget(self._make_label(text), 1)
        return row

    def _relayout_rows(self) -> None:
        heights = [self._row_height(p) for p in self._phrases]
        capacity = self._inner_height()
        total = 0
        keep = 0
        for height in reversed(heights):
            cost = height + (ROW_SPACING if total else 0)
            if total + cost > capacity and keep > 0:
                break
            total += cost
            keep += 1
        while len(self._row_widgets) > max(1, keep) and len(self._row_widgets) > 1:
            self._phrases.popleft()
            widget = self._row_widgets.popleft()
            widget.hide()
            widget.deleteLater()
        y = self.height() - MARGIN_Y - MARGIN_BOTTOM_EXTRA
        pairs = zip(reversed(self._row_widgets), reversed(self._phrases), strict=False)
        for widget, phrase in pairs:
            height = self._row_height(phrase)
            y -= height
            widget.setGeometry(MARGIN_X, y, self._inner_width(), height)
            y -= ROW_SPACING

    def _rebuild_rows(self) -> None:
        while self._row_widgets:
            widget = self._row_widgets.popleft()
            widget.hide()
            widget.deleteLater()
        for phrase in self._phrases:
            self._append_row_widget(phrase)
        self._relayout_rows()

    def _append_row_widget(self, phrase: dict) -> None:
        row = self._build_row(phrase)
        row.show()
        self._row_widgets.append(row)

    def apply_display_config(self, config_overlay: dict) -> None:
        self.mode = str(config_overlay.get("mode", self.mode))
        if self.mode not in {"target", "original", "bilingual"}:
            self.mode = "target"
        self.opacity = float(config_overlay.get("opacity", self.opacity))
        self.hide_after_seconds = int(
            config_overlay.get("hide_after_seconds", self.hide_after_seconds)
        )
        self._font_size = int(config_overlay.get("font_size", self._font_size))
        self.monitor = int(config_overlay.get("monitor", self.monitor))
        placement = str(config_overlay.get("placement", self.placement))
        if placement in PLACEMENTS:
            self.placement = placement
        self._apply_probe_font()
        self._probe.ensurePolished()
        self._apply_style()
        self._fit_to_screen()
        self._rebuild_rows()

    def set_mode(self, mode: str) -> None:
        if mode not in {"target", "original", "bilingual"}:
            raise ValueError("overlay mode must be target/original/bilingual")
        self.mode = mode
        self._rebuild_rows()

    def cycle_mode(self) -> str:
        order = ["target", "original", "bilingual"]
        self.set_mode(order[(order.index(self.mode) + 1) % len(order)])
        return self.mode

    def cycle_placement(self) -> str:
        self.placement = "top" if self.placement == "bottom" else "bottom"
        self._fit_to_screen()
        return self.placement

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if sys.platform == "win32":
            _win32_click_through(int(self.winId()))

    def show_phrase(self, *, source: str | None, target: str | None, stale: bool = False) -> None:
        phrase = {
            "source": (source or "").strip(),
            "target": (target or "").strip(),
            "stale": stale,
        }
        if not phrase["source"] and not phrase["target"]:
            return
        self._phrases.append(phrase)
        self._append_row_widget(phrase)
        self._relayout_rows()
        if not self.isVisible():
            self.show()

    def clear_text(self) -> None:
        self._phrases.clear()
        self._rebuild_rows()

    def rows_text(self) -> list[str]:
        return [
            " | ".join(label.text() for label in row.findChildren(QLabel))
            for row in self._row_widgets
        ]
