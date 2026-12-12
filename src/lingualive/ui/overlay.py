"""Always-on-top scrolling subtitle feed occupying half the screen."""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

PLACEMENTS = ("bottom", "top")
COLUMN_SPACING = 24
ROW_SPACING = 6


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
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(ROW_SPACING)
        layout.addStretch(1)
        self._apply_style()
        self._fit_to_screen()

    def _screen_geometry(self):
        screens = QGuiApplication.screens()
        if not screens:
            return self.geometry()
        index = self.monitor if 0 <= self.monitor < len(screens) else 0
        return screens[index].availableGeometry()

    def _fit_to_screen(self) -> None:
        geo = self._screen_geometry()
        height = max(1, geo.height() // 2)
        self.resize(geo.width(), height)
        y = geo.y() if self.placement == "top" else geo.y() + geo.height() - height
        self.move(geo.x(), y)

    def _apply_style(self) -> None:
        alpha = max(0.25, min(1.0, self.opacity))
        color = QColor(0, 0, 0, int(220 * alpha))
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, color)
        self.setAutoFillBackground(
            not self.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        )
        self.setPalette(palette)

    def _make_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        label.setStyleSheet(
            f"color: white; font-size: {self._font_size}px; font-weight: 600;"
            "background: transparent; padding: 2px;"
        )
        return label

    def _inner_width(self) -> int:
        margins = self.layout().contentsMargins()
        return max(50, self.width() - margins.left() - margins.right())

    def _inner_height(self) -> int:
        margins = self.layout().contentsMargins()
        return max(50, self.height() - margins.top() - margins.bottom())

    def _column_width(self) -> int:
        return max(50, (self._inner_width() - COLUMN_SPACING) // 2)

    def _row_height(self, phrase: dict) -> int:
        target = self._display_target(phrase)
        source = (phrase.get("source") or "").strip()
        if self.mode == "bilingual":
            probe = self._make_label("x")
            width = self._column_width() - 4
            height = 0
            if target:
                probe.setText(target)
                height = max(height, probe.heightForWidth(width))
            if source:
                probe.setText(source)
                height = max(height, probe.heightForWidth(width))
            probe.deleteLater()
            return height + 4
        probe = self._make_label("x")
        text = target if self.mode == "target" else source
        probe.setText(text or "x")
        height = probe.heightForWidth(self._inner_width() - 4) + 4
        probe.deleteLater()
        return height

    def _display_target(self, phrase: dict) -> str:
        target = (phrase.get("target") or "").strip()
        if phrase.get("stale") and target:
            return f"⌛ {target}"
        return target

    def _build_row(self, phrase: dict) -> QWidget:
        target = self._display_target(phrase)
        source = (phrase.get("source") or "").strip()
        row = QWidget()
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

    def _rebuild_rows(self) -> None:
        while self._row_widgets:
            widget = self._row_widgets.popleft()
            self.layout().removeWidget(widget)
            widget.deleteLater()
        for phrase in self._phrases:
            self._append_row_widget(phrase)
        self._trim_overflow()

    def _append_row_widget(self, phrase: dict) -> None:
        row = self._build_row(phrase)
        layout = self.layout()
        layout.insertWidget(layout.count() - 1, row)
        self._row_widgets.append(row)

    def _trim_overflow(self) -> None:
        if not self._row_widgets:
            return
        capacity = self._inner_height()
        heights = [self._row_height(p) for p in self._phrases]
        total = sum(heights) + ROW_SPACING * max(0, len(heights) - 1)
        while self._row_widgets and total > capacity and len(self._row_widgets) > 1:
            self._phrases.popleft()
            widget = self._row_widgets.popleft()
            self.layout().removeWidget(widget)
            widget.deleteLater()
            total -= heights.pop(0) + ROW_SPACING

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
        self._trim_overflow()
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
