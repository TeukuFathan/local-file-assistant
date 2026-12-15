"""Read-only diagnostic window. It receives a store, never execution services."""

import json

from PySide6.QtCore import Qt

from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)


def diagnostic_summary(record, *, include_raw=False):
    elapsed = "In progress" if record.elapsed_seconds is None else f"{record.elapsed_seconds:.3f} seconds"
    lines = [
        f"Conversation request: {record.request_id}", f"Model: {record.model}",
        f"Captured revision: {record.revision} | Scan: {record.scan_id or 'Not available'}",
        f"Elapsed request (including preparation/planning): {elapsed}",
        f"User request:\n{record.request}",
        f"Validation/network/application errors:\n{record.error or 'None recorded'}",
        "Diagnostic data may belong to a cancelled or superseded request. It is not approval or an executable plan.",
    ]
    if record.memory_summary:
        lines.append("Before loading the local model: " + record.memory_summary)
    if record.retry_reason:
        lines.append("Automatic JSON retry: 1 of 1\nFirst response rejected: " + record.retry_reason)
    chat_attempt = 0
    for item in record.exchanges:
        if item.path == "/api/chat":
            chat_attempt += 1
        label = "Exact JSON request sent" if item.request_sent else "Attempted JSON request (send not confirmed)"
        lines.extend([
            f"\nPOST {item.path}" + (f" (attempt {chat_attempt})" if item.path == "/api/chat" else "")
            + f" | HTTP status: {item.status if item.status is not None else 'Not received'}",
            (f"Socket I/O timeout: {item.timeout_seconds:g} seconds"
             if item.timeout_seconds is not None else "Socket I/O timeout: not captured"),
        ])
        lines.append("Attempt result: " + item.result)
        duration = f"{item.elapsed_seconds:.3f} seconds" if item.elapsed_seconds is not None else "Not available / in progress"
        lines.append("HTTP request duration: " + duration)
        if item.path == "/api/chat":
            lines.append("Inference parameters and context sizes (bytes; num_ctx is the token window):\n"
                         + (item.request_details or "Not captured"))
            lines.append("Token usage and completion metadata (null = not reported; durations in ns):\n"
                         + (item.response_details or "Not captured"))
        if item.raw_content is not None:
            lines.append("Raw assistant content before validation:\n" + item.raw_content)
        if item.validation_condition:
            lines.append(("Rejected validation condition / origin:\n" if item.error else "Last validation check:\n")
                         + item.validation_condition)
        if item.error:
            lines.append("Exception type and message:\n" + item.error)
            lines.append("Exception traceback:\n" + (item.traceback_text or "Unavailable"))
        if include_raw:
            lines.extend([
                f"{label}:\n{item.request_json}",
                ("Raw HTTP response (incomplete received prefix; UTF-8; invalid bytes escaped):\n"
                 if item.response_incomplete else "Raw HTTP response (UTF-8; invalid bytes escaped):\n")
                + (item.response_text if item.response_text is not None else
                   "No body captured: response unavailable or body capture failed."),
            ])
        elif item.path == "/api/show" and item.status == 200 and not item.response_incomplete:
            try:
                value = json.loads(item.response_text or "")
                brief = {key: value[key] for key in ("details", "capabilities", "thinking", "remote_host", "remote_model") if key in value}
                if isinstance(value.get("model_info"), dict):
                    brief["architecture"] = value["model_info"].get("general.architecture")
                lines.append("Model metadata (summary; full payload available):\n" + json.dumps(brief, ensure_ascii=False))
            except (ValueError, TypeError, AttributeError):
                lines.append("Metadata summary unavailable; enable full HTTP payloads for captured bytes.")
        elif item.status != 200 or item.response_incomplete:
            lines.append(("Rejected HTTP response (incomplete received prefix):\n" if item.response_incomplete
                          else "Rejected HTTP response:\n") + (item.response_text or "No response body captured."))
        if item.response_error:
            lines.append("Rejected response body capture error (original rejection preserved):\n" + item.response_error)
    if not record.exchanges:
        lines.append("No HTTP request captured. HTTP is how this app communicates with local Ollama; "
                     "preparation or scan failures can stop a request before that step.")
    proposal_detail = record.proposal_json or "Not available"
    if not include_raw and record.proposal_json:
        try:
            count = len(json.loads(record.proposal_json)["moves"])
            proposal_detail = f"{count} parsed move candidates; not approved. Enable full HTTP payloads for exact parsed JSON."
        except (ValueError, KeyError, TypeError):
            pass
    if not any(item.raw_content is not None for item in record.exchanges):
        lines.append("Raw assistant content:\n" + (record.raw_content or "Not available; see raw HTTP response for incomplete/malformed bodies."))
    if record.traceback_text and not record.exchanges:
        lines.append("Exception traceback:\n" + record.traceback_text)
    lines.extend([
        (("\nParsed model candidates (structure/IDs only; destination assessment may reject entries; not an approved plan):\n"
          if record.reply_kind == "candidate_proposal" else "\nValidated proposal (Ollama validation only; not a T6 plan):\n")
         + proposal_detail),
    ])
    if record.reply_kind == "clarification":
        lines.append("Validated clarification; no executable proposal.")
    if record.truncated_fields:
        lines.append("\nTRUNCATED diagnostic fields: " + ", ".join(record.truncated_fields))
    return "\n\n".join(lines)


class DeveloperDetails(QDialog):
    def __init__(self, store, parent=None):
        super().__init__(parent)
        if parent is not None:
            self.setFont(parent.font())
        self.store = store
        self._version = None
        self._records = ()
        self.setWindowTitle("Developer details")
        self.resize(820, 620)
        self.setMinimumSize(580, 360)
        layout = QVBoxLayout(self)
        guidance = QLabel("Read only · Latest four requests, bounded in memory only. Copy is manual; Clear does not change chat or approval.")
        guidance.setWordWrap(True)
        layout.addWidget(guidance)
        self.review_states = QLabel()
        self.review_states.setTextFormat(Qt.TextFormat.PlainText)
        self.review_states.setWordWrap(True)
        layout.addWidget(self.review_states)
        self.requests = QComboBox()
        self.requests.setAccessibleName("Captured conversation request")
        self.requests.currentIndexChanged.connect(self._select)
        layout.addWidget(self.requests)
        self.full_payloads = QCheckBox("Show full HTTP payloads (includes model licence and generation details)")
        self.full_payloads.toggled.connect(lambda _: self._select())
        layout.addWidget(self.full_payloads)
        self.text = QPlainTextEdit()
        self.text.setFont(self.font())
        self.text.setReadOnly(True)
        self.text.setAcceptDrops(False)
        self.text.setAccessibleName("Developer diagnostic details")
        layout.addWidget(self.text, 1)
        controls = QHBoxLayout()
        controls.addStretch()
        self.copy_button = QPushButton("Copy")
        self.clear_button = QPushButton("Clear")
        close_button = QPushButton("Close")
        for button in (self.copy_button, self.clear_button, close_button):
            button.setAutoDefault(False)
            button.setDefault(False)
            controls.addWidget(button)
        self.copy_button.clicked.connect(self._copy)
        self.clear_button.clicked.connect(self._clear)
        close_button.clicked.connect(self.close)
        layout.addLayout(controls)
        self.refresh(force=True)

    def refresh(self, *, force=False):
        try:
            version = self.store.version
            if version == self._version and not force:
                return
            selected = self.requests.currentData()
            self._records = self.store.snapshot()
            self._version = version
            self.requests.blockSignals(True)
            try:
                self.requests.clear()
                for record in self._records:
                    self.requests.addItem(f"{record.request_id} · {record.model} · {record.request[:60]}", record.request_id)
                index = self.requests.findData(selected)
                self.requests.setCurrentIndex(index if index >= 0 else len(self._records) - 1)
            finally:
                self.requests.blockSignals(False)
            self._select()
        except Exception:
            self._records = ()
            self.text.setPlainText("Developer details unavailable.")
            self.copy_button.setEnabled(False)

    def _select(self, index=None):
        try:
            selected = self.requests.currentData()
            record = next((item for item in self._records if item.request_id == selected), None)
            self.text.setPlainText(diagnostic_summary(record, include_raw=self.full_payloads.isChecked()) if record else "")
            self.copy_button.setEnabled(record is not None)
            self.clear_button.setEnabled(bool(self._records))
        except Exception:
            self.text.setPlainText("Developer details unavailable.")
            self.copy_button.setEnabled(False)

    def _copy(self):
        try:
            QApplication.clipboard().setText(self.text.toPlainText())
        except Exception:
            pass

    def _clear(self):
        try:
            self.store.clear()
            self.refresh(force=True)
        except Exception:
            pass

    def hideEvent(self, event):
        try:
            self._records = ()
            self._version = None
            self.requests.clear()
            self.text.clear()
            self.copy_button.setEnabled(False)
        except Exception:
            pass
        super().hideEvent(event)
