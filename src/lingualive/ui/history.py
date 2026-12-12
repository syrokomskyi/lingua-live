"""Session history, retry, and manual export UI."""

from __future__ import annotations

import shutil

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from lingualive.contracts import SegmentState
from lingualive.export import export_session
from lingualive.localization import tr
from lingualive.storage import Storage

RETRYABLE = {SegmentState.RETRY_WAIT, SegmentState.MT_FAILED, SegmentState.NEEDS_LANGUAGE}


class HistoryDialog(QDialog):
    def __init__(self, storage: Storage, locale: str, parent=None):
        super().__init__(parent)
        self.storage = storage
        self.locale = locale
        self.setWindowTitle(tr(locale, "history.title"))
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr(locale, "history.search"))
        self.search.textChanged.connect(self.reload)
        self.list = QListWidget()
        self.counts_label = QLabel("")
        self.rename_button = QPushButton(tr(locale, "history.rename"))
        self.delete_button = QPushButton(tr(locale, "history.delete"))
        self.retry_button = QPushButton(tr(locale, "history.retry"))
        self.export_button = QPushButton(tr(locale, "history.export"))
        self.close_button = QPushButton(tr(locale, "history.close"))
        self.format_combo = QComboBox()
        self.format_combo.addItems(["txt", "md", "srt", "json"])
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["target", "source", "bilingual"])
        layout = QVBoxLayout(self)
        layout.addWidget(self.search)
        layout.addWidget(self.list, stretch=1)
        layout.addWidget(self.counts_label)
        row = QHBoxLayout()
        for button in [self.rename_button, self.delete_button, self.retry_button]:
            row.addWidget(button)
        row.addWidget(QLabel("export"))
        row.addWidget(self.format_combo)
        row.addWidget(self.mode_combo)
        row.addWidget(self.export_button)
        row.addWidget(self.close_button)
        layout.addLayout(row)
        self.rename_button.clicked.connect(self.rename_selected)
        self.delete_button.clicked.connect(self.delete_selected)
        self.retry_button.clicked.connect(self.retry_selected)
        self.export_button.clicked.connect(self.export_selected)
        self.close_button.clicked.connect(self.accept)
        self.list.currentRowChanged.connect(self._update_counts)
        self.resize(900, 540)
        self.reload()

    def reload(self) -> None:
        self.list.clear()
        for session in self.storage.list_sessions(search=self.search.text().strip() or None):
            counts = self.storage.session_counts(session.id)
            text = (
                f"{session.created_at} — {session.title} — {session.state.value} — "
                f"complete {counts['COMPLETE']} pending {counts['pending']} failed {counts['failed']} gaps {counts['known_gaps']}"
            )
            item = QListWidgetItem(text)
            item.setData(256, session.id)
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def selected_session_id(self) -> str | None:
        item = self.list.currentItem()
        return item.data(256) if item else None

    def _update_counts(self) -> None:
        session_id = self.selected_session_id()
        if not session_id:
            self.counts_label.clear()
            return
        counts = self.storage.session_counts(session_id)
        self.counts_label.setText(
            f"pending {counts['pending']} · failed {counts['failed']} · no speech {counts['NO_SPEECH']} · gaps {counts['known_gaps']}"
        )

    def rename_selected(self) -> None:
        session_id = self.selected_session_id()
        if not session_id:
            return
        title, ok = QInputDialog.getText(self, tr(self.locale, "history.rename"), "title")
        if ok and title.strip():
            self.storage.rename_session(session_id, title)
            self.reload()

    def delete_selected(self) -> None:
        session_id = self.selected_session_id()
        if not session_id:
            return
        answer = QMessageBox.question(
            self, tr(self.locale, "history.delete"), tr(self.locale, "history.delete.confirm")
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        filesystem_error = False
        if self.storage.delete_session(session_id):
            try:
                shutil.rmtree(self.storage.data_dir / "sessions" / session_id, ignore_errors=False)
            except OSError:
                filesystem_error = True
            if filesystem_error:
                QMessageBox.warning(
                    self,
                    tr(self.locale, "dialog.error"),
                    "database removed; derived filesystem cleanup failed",
                )
            self.reload()

    def retry_selected(self) -> None:
        session_id = self.selected_session_id()
        if not session_id:
            return
        count = 0
        language_choice = None
        for segment in self.storage.session_segments(session_id):
            if segment.state == SegmentState.NEEDS_LANGUAGE:
                if language_choice is None:
                    language_choice, ok = QInputDialog.getItem(
                        self,
                        tr(self.locale, "history.retry"),
                        "source language",
                        ["ru", "uk", "en", "de"],
                        0,
                        False,
                    )
                    if not ok:
                        break
                if self.storage.set_segment_language_and_retry(segment.id, language_choice):
                    count += 1
            elif segment.state in {
                SegmentState.MT_FAILED,
                SegmentState.RETRY_WAIT,
            } and self.storage.retry_segment_now(segment.id):
                count += 1
        QMessageBox.information(self, tr(self.locale, "dialog.info"), f"retry queued: {count}")
        self.reload()

    def export_selected(self) -> None:
        session_id = self.selected_session_id()
        if not session_id:
            return
        try:
            path = export_session(
                self.storage,
                session_id=session_id,
                destination=self.storage.data_dir / "exports",
                fmt=self.format_combo.currentText(),
                mode=self.mode_combo.currentText(),
            )
        except Exception as exc:
            QMessageBox.warning(self, tr(self.locale, "dialog.error"), type(exc).__name__)
            return
        QMessageBox.information(self, tr(self.locale, "dialog.info"), str(path))
