"""Bounded, process-local observations. Nothing here authorizes an operation."""

import json
import time
import traceback
from dataclasses import dataclass, replace
from threading import Lock


MAX_RECORDS = 4
MAX_REQUEST_TEXT_BYTES = 512 * 1024
MAX_RESPONSE_TEXT_BYTES = 256 * 1024
MAX_DETAIL_BYTES = 512 * 1024
MAX_ERROR_BYTES = 4 * 1024


def emit(observer, event, **fields):
    """Diagnostic errors must never alter transport, validation or UI behavior."""
    if observer is not None:
        try:
            observer(event, **fields)
        except Exception:
            pass


def emit_json(observer, event, value, **fields):
    if observer is not None:
        try:
            # Observers only see immutable text, never a live validated object.
            emit(observer, event, text=json.dumps(value, ensure_ascii=True, indent=2), **fields)
        except Exception:
            pass


def report_error(observer, error, *, event="error", **fields):
    if observer is not None:
        try:
            original = error
            trace = "".join(traceback.format_exception(type(error), error, error.__traceback__))
            frames = traceback.extract_tb(error.__traceback__)
            origin = (f"{frames[-1].filename}:{frames[-1].lineno} in {frames[-1].name}: {frames[-1].line}"
                      if frames else "No Python traceback available")
            parts = []
            seen = set()
            while error is not None and id(error) not in seen and len(parts) < 4:
                seen.add(id(error))
                parts.append(f"{type(error).__name__}: {error}")
                error = error.__cause__
            emit(observer, event, text="\nCaused by: ".join(parts),
                 exception_type=type(original).__name__, exception_message=str(original),
                 traceback_text=trace, rejection_origin=origin, **fields)
        except Exception:
            pass


def _clip(value, limit):
    if isinstance(value, bytes):
        text = value[:limit].decode("utf-8", errors="backslashreplace")
    else:
        text = value[:limit]
    encoded = text.encode("utf-8", errors="backslashreplace")
    truncated = len(value) > limit or len(encoded) > limit
    return encoded[:limit].decode("utf-8", errors="ignore"), truncated


def _request_details(text):
    try:
        value = json.loads(text)
        options = value.get("options", {})
        messages = value.get("messages", [])
        user = next((item.get("content", "") for item in messages if item.get("role") == "user"), "")
        try:
            context = json.loads(user)
        except (ValueError, TypeError):
            context = {}
        return json.dumps({
            "model": value.get("model"), "options": options,
            "generation_limit": options.get("num_predict", "not specified; model/server default"),
            "thinking_configuration": value.get("think", "not specified; model default"),
            "context_window": options.get("num_ctx", "not specified; model/server default"),
            "request_bytes": len(text.encode("utf-8")),
            "messages_content_bytes": sum(len(item.get("content", "").encode("utf-8")) for item in messages),
            "context_bytes": len(json.dumps({key: context[key] for key in ("request", "history", "current_proposal") if key in context}, ensure_ascii=True).encode("utf-8")),
            "manifest_bytes": len(json.dumps(context.get("manifest", {}), ensure_ascii=True).encode("utf-8")),
            "stream": value.get("stream"),
        }, ensure_ascii=True)
    except (ValueError, TypeError, AttributeError, RecursionError):
        return "Settings unavailable; see exact captured request (possibly truncated)."


def _response_details(text):
    """Best-effort telemetry only; never validates or accepts a model response."""
    try:
        value = json.loads(text)
        content = value.get("message", {}).get("content")
        details = {key: value.get(key) for key in (
            "model", "done", "done_reason", "prompt_eval_count", "prompt_eval_cached_count",
            "eval_count", "total_duration", "load_duration", "prompt_eval_duration", "eval_duration")}
        return json.dumps(details, ensure_ascii=True), content if isinstance(content, str) else None
    except (ValueError, TypeError, AttributeError, RecursionError):
        return "Telemetry unavailable; raw HTTP body retained (possibly malformed/truncated).", None


@dataclass(frozen=True)
class HttpExchange:
    path: str
    request_json: str
    request_sent: bool = False
    status: int | None = None
    response_text: str | None = None
    response_incomplete: bool = False
    timeout_seconds: float | None = None
    response_error: str | None = None
    raw_content: str | None = None
    request_details: str | None = None
    response_details: str | None = None
    elapsed_seconds: float | None = None
    validation_condition: str | None = None
    error: str | None = None
    traceback_text: str | None = None
    result: str = "Pending"


@dataclass(frozen=True)
class DiagnosticRecord:
    request_id: str
    model: str
    request: str
    revision: int | None
    scan_id: str | None
    exchanges: tuple[HttpExchange, ...] = ()
    raw_content: str | None = None
    proposal_json: str | None = None
    reply_kind: str | None = None
    error: str | None = None
    elapsed_seconds: float | None = None
    truncated_fields: tuple[str, ...] = ()
    retry_reason: str | None = None
    memory_summary: str | None = None
    traceback_text: str | None = None


class DiagnosticStore:
    """Latest four requests; all fields and up to four HTTP exchanges are bounded (one JSON retry).

    Clear/eviction removes the record permanently, even if its worker is still
    running. Snapshots are immutable and contain no controller/backend objects.
    """

    def __init__(self):
        self._lock = Lock()
        self._records = ()
        self._counter = self._version = 0

    @property
    def version(self):
        with self._lock:
            return self._version

    def begin(self, request, model, *, revision=None, scan_id=None):
        request, request_cut = _clip(request, 8 * 1024)
        model, model_cut = _clip(model, 128)
        scan_id, scan_cut = _clip(scan_id, 128) if scan_id is not None else (None, False)
        with self._lock:
            self._counter += 1
            request_id = f"request-{self._counter}"
            record = DiagnosticRecord(request_id, model, request, revision, scan_id,
                                      truncated_fields=tuple(name for name, cut in (
                                          ("user request", request_cut), ("model", model_cut),
                                          ("scan identity", scan_cut)) if cut))
            self._records = (*self._records, record)[-MAX_RECORDS:]
            self._version += 1
        return _Capture(self, request_id)

    def snapshot(self):
        with self._lock:
            return self._records

    def clear(self):
        with self._lock:
            self._records = ()
            self._version += 1

    def _event(self, request_id, event, fields):
        with self._lock:
            index = next((i for i, record in enumerate(self._records) if record.request_id == request_id), None)
            if index is None:
                return
            record = self._records[index]
            truncated = list(record.truncated_fields)

            def clip(value, limit, label):
                text, cut = _clip(value, limit)
                if cut and label not in truncated:
                    truncated.append(label)
                return text

            def rejection_condition(item):
                # The same exception is reported by the attempt, API and worker.
                # Replace its origin instead of appending one at every layer.
                check = (item.validation_condition or "").split("\nRejection origin:", 1)[0]
                origin = fields.get("rejection_origin", "Unavailable")
                return clip(check + "\nRejection origin: " + origin, MAX_ERROR_BYTES, "validation condition")

            if event in {"request", "sent", "status", "response", "response_error", "http_finished", "check", "metadata_validated", "attempt_error"}:
                path = fields["path"]
                if path == "current" and event == "attempt_error" and record.exchanges:
                    path = record.exchanges[-1].path
                if path not in ("/api/show", "/api/chat"):
                    return
                exchanges = list(record.exchanges)
                position = next((i for i in range(len(exchanges) - 1, -1, -1) if exchanges[i].path == path), None)
                if event == "request":
                    item = HttpExchange(path, clip(fields["payload"], MAX_REQUEST_TEXT_BYTES, path + " request"),
                                        timeout_seconds=fields.get("timeout"))
                    if len(exchanges) >= 4:
                        return  # The client permits at most two show/chat pairs.
                    item = replace(item, request_details=clip(_request_details(item.request_json), MAX_ERROR_BYTES, path + " settings"))
                    exchanges.append(item)
                elif position is not None:
                    item = exchanges[position]
                    if event == "sent":
                        item = replace(item, request_sent=True)
                    elif event == "status":
                        item = replace(item, status=fields["status"])
                    elif event == "http_finished":
                        item = replace(item, elapsed_seconds=fields["elapsed_seconds"])
                    elif event == "check":
                        item = replace(item, validation_condition=clip(fields["text"], MAX_ERROR_BYTES, path + " check"))
                    elif event == "metadata_validated":
                        item = replace(item, result="Local model verified")
                    elif event == "attempt_error":
                        item = replace(item, result="Rejected", error=clip(fields["text"], MAX_ERROR_BYTES, path + " rejection"),
                            traceback_text=clip(fields.get("traceback_text", "Unavailable"), MAX_ERROR_BYTES, path + " traceback"),
                            validation_condition=rejection_condition(item))
                    elif event == "response_error":
                        item = replace(item, response_error=clip(fields["text"], MAX_ERROR_BYTES, path + " response error"))
                    else:
                        item = replace(item, response_text=clip(fields["body"], MAX_RESPONSE_TEXT_BYTES, path + " response"),
                                       response_incomplete=fields.get("incomplete", False), result="HTTP body received; validation pending")
                        details, content = _response_details(item.response_text)
                        item = replace(item, response_details=clip(details, MAX_ERROR_BYTES, path + " telemetry"),
                                       raw_content=clip(content, MAX_RESPONSE_TEXT_BYTES, path + " assistant content") if content is not None else None)
                        if path == "/api/chat" and item.raw_content is not None:
                            record = replace(record, raw_content=item.raw_content)
                    exchanges[position] = item
                record = replace(record, exchanges=tuple(exchanges))
            elif event == "memory":
                record = replace(record, memory_summary=clip(fields["text"], 512, "memory"))
            elif event == "retry":
                record = replace(record, retry_reason=clip(fields["text"], MAX_ERROR_BYTES, "retry reason"))
            elif event == "content":
                content = clip(fields["text"], MAX_RESPONSE_TEXT_BYTES, "assistant content")
                record = replace(record, raw_content=content)
                if record.exchanges and record.exchanges[-1].path == "/api/chat":
                    record = replace(record, exchanges=(*record.exchanges[:-1], replace(record.exchanges[-1], raw_content=content)))
            elif event == "binding":
                record = replace(record, scan_id=clip(fields["scan_id"], 128, "scan identity"))
            elif event == "validated":
                record = replace(record, reply_kind=fields["kind"],
                                 proposal_json=(clip(fields["text"], MAX_DETAIL_BYTES, "validated proposal")
                                                if fields["kind"] in ("proposal", "candidate_proposal") else None))
                if record.exchanges and record.exchanges[-1].path == "/api/chat":
                    label = "Validated candidates (not approved)" if fields["kind"] == "candidate_proposal" else "Validated " + fields["kind"]
                    item = replace(record.exchanges[-1], result=label)
                    record = replace(record, exchanges=(*record.exchanges[:-1], item))
            elif event == "error":
                trace = clip(fields.get("traceback_text", "Unavailable"), MAX_ERROR_BYTES, "exception traceback")
                record = replace(record, error=clip(fields["text"], MAX_ERROR_BYTES, "error"), traceback_text=trace)
                if record.exchanges:
                    item = record.exchanges[-1]
                    item = replace(item, result="Rejected", error=record.error, traceback_text=trace,
                                   validation_condition=rejection_condition(item))
                    record = replace(record, exchanges=(*record.exchanges[:-1], item))
            elif event == "finished":
                record = replace(record, elapsed_seconds=fields["elapsed_seconds"])
            else:
                return
            record = replace(record, truncated_fields=tuple(truncated))
            self._records = (*self._records[:index], record, *self._records[index + 1:])
            self._version += 1


class _Capture:
    def __init__(self, store, request_id):
        self._store = store
        self.request_id = request_id
        self._started = time.perf_counter()
        self._http_started = {}

    def __call__(self, event, **fields):
        if event == "request":
            self._http_started[fields["path"]] = time.monotonic()
        elif event == "http_finished":
            started = self._http_started.pop(fields["path"], None)
            fields = {**fields, "elapsed_seconds": max(0.0, time.monotonic() - started) if started is not None else 0.0}
        if event == "finished":
            fields = {"elapsed_seconds": max(0.0, time.perf_counter() - self._started)}
        self._store._event(self.request_id, event, fields)
