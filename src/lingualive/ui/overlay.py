"""Always-on-top full-width subtitle overlay with top/bottom placement."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

PLACEMENTS = ("bottom", "top")


class OverlayWindow(QWidget):
    def __init__(self, config_overlay: dict, locale: str = "en"):
        super().__init__()
        self.locale = locale
        self.mode = str(config_overlay.get("mode", "target"))
        self.placement = str(config_overlay.get("placement", "bottom"))
        if self.placement not in PLACEMENTS:
            self.placement = "bottom"
        self.monitor = int(config_overlay.get("monitor", 0))
        self._source = ""
        self._target = ""
        self._stale = False
        self.hide_after_seconds = int(config_overlay.get("hide_after_seconds", 6))
        self._min_height = int(config_overlay.get("height", 130))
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
        self.label = QLabel("", self)
        self.label.setWordWrap(True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._apply_font()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.addWidget(self.label)
        self._clear_timer = QTimer(self)
        self._clear_timer.setSingleShot(True)
        self._clear_timer.timeout.connect(self.clear_text)
        self._apply_style()
        self.resize(self._screen_geometry().width(), self._min_height)
        self._reposition()

    def _screen_geometry(self):
        screens = QGuiApplication.screens()
        if not screens:
            return self.geometry()
        index = self.monitor if 0 <= self.monitor < len(screens) else 0
        return screens[index].availableGeometry()

    def _reposition(self) -> None:
        geo = self._screen_geometry()
        self.resize(geo.width(), self.height())
        y = geo.y() if self.placement == "top" else geo.y() + geo.height() - self.height()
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

    def _apply_font(self) -> None:
        self.label.setStyleSheet(
            f"color: white; font-size: {self._font_size}px; font-weight: 600;"
            "background: transparent; padding: 8px;"
        )

    def apply_display_config(self, config_overlay: dict) -> None:
        self.set_mode(str(config_overlay.get("mode", "target")))
        self.opacity = float(config_overlay.get("opacity", self.opacity))
        self.hide_after_seconds = int(
            config_overlay.get("hide_after_seconds", self.hide_after_seconds)
        )
        self._min_height = int(config_overlay.get("height", self._min_height))
        self._font_size = int(config_overlay.get("font_size", self._font_size))
        self.monitor = int(config_overlay.get("monitor", self.monitor))
        placement = str(config_overlay.get("placement", self.placement))
        if placement in PLACEMENTS:
            self.placement = placement
        self._apply_font()
        self._render()

    def _fit_height(self) -> None:
        margins = self.layout().contentsMargins()
        chrome = margins.top() + margins.bottom() + 20
        if not self.label.text():
            needed = self._min_height
        else:
            avail = max(50, self.width() - margins.left() - margins.right() - 16)
            needed = max(self._min_height, self.label.heightForWidth(avail) + chrome)
        if self.height() != needed:
            self.resize(self.width(), needed)
        self._reposition()

    def set_mode(self, mode: str) -> None:
        if mode not in {"target", "original", "bilingual"}:
            raise ValueError("overlay mode must be target/original/bilingual")
        self.mode = mode
        self._render()

    def cycle_mode(self) -> str:
        order = ["target", "original", "bilingual"]
        self.set_mode(order[(order.index(self.mode) + 1) % len(order)])
        return self.mode

    def cycle_placement(self) -> str:
        self.placement = "top" if self.placement == "bottom" else "bottom"
        self._reposition()
        return self.placement

    def show_phrase(self, *, source: str | None, target: str | None, stale: bool = False) -> None:
        self._source = (source or "").strip()
        self._target = (target or "").strip()
        self._stale = stale
        self._render()
        if not self.isVisible():
            self.show()
        self._clear_timer.start(max(1, self.hide_after_seconds) * 1000)

    def clear_text(self) -> None:
        self._source = ""
        self._target = ""
        self.label.clear()

    def _render(self) -> None:
        if self.mode == "target":
            text = self._target
        elif self.mode == "original":
            text = self._source
        else:
            parts = []
            if self._target:
                parts.append(self._target)
            if self._source:
                if self._target:
                    parts.append("")
                parts.append(self._source)
            text = "\n".join(parts)
        if self._stale and text:
            text = f"⌛ {text}"
        self.label.setText(text)
        self._fit_height()
