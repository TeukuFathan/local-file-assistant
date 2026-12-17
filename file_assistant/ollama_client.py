"""Local Ollama proposals only: no file access, tools, approval or execution.

Pass scan_files(root).manifest() and an explicitly chosen installed GGUF model
to request_proposal. The result is untrusted review data, never authorization.
Failures raise ProposalError; only an explicit {"moves": []} is a valid no-op.

Limits: 1,000 files/folders combined, 256 KiB manifest/response, 512 KiB full
request, and a socket I/O timeout of up to 300 seconds (default 120, per exchange).
Assistant JSON parsing permits one fresh-generation retry; transport errors never retry.
There are no redirects, proxies, downloads or fallback endpoints.
Packaged builds use 4,096 context tokens, source builds 16,384. Initial proposals
request think=False. Structured edits with current_proposal also use think=False;
Python preserves unmentioned moves. Legacy history-only conversations retain the
model default (think=None): fast full-replacement mode lost tested exclusions. Large manifests or
history can still exceed available context; every proposal requires review.
Generation starts at 2,048 tokens (4,096 with history), scales at 256 tokens per
file, and retains the existing 8,192 ceiling. This is a budget, not a JSON-
completeness guarantee: truncated/length-limited replies still fail closed.

request_conversation adds caller-owned in-memory request/reply history. Limits:
2,000 characters per user request, 4,000 per assistant message, eight exchanges
including the current request, and 16 KiB of ASCII-escaped JSON for the current
request plus history (including prior moves) and any current selected proposal.
Oversize context is rejected,
never truncated. Manifest, full-request and response bounds still apply.

Each reply is inert text plus a complete replacement proposal, not incremental
commands. Pass {"moves": reply["moves"]} to T6 only for kind="proposal". T11
must bind history and responses to the current scan/root/request, reject stale
replies, invalidate old reviews and collect separate explicit approval. File
IDs can recur across scans; this client cannot prove history belongs to a scan.
Never render prose as active markup or interpret typed yes/apply as approval.

API verified against official documentation on 2026-11-21:
https://docs.ollama.com/api/chat
https://docs.ollama.com/capabilities/structured-outputs
https://docs.ollama.com/api-reference/show-model-details
Remote metadata: https://github.com/ollama/ollama/blob/main/api/types.go

Trust the local server: /api/show is checked before sending filenames, but a
client cannot sandbox the server or prevent a model being replaced afterward.
Run Ollama with cloud disabled (OLLAMA_NO_CLOUD=1) for server-side enforcement:
https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features
"""

import ipaddress
import json
import sys
import re
from http.client import HTTPConnection, HTTPException, IncompleteRead
from pathlib import PureWindowsPath
from urllib.parse import urlsplit

from . import memory
from .diagnostics import emit, emit_json, report_error
from .prompts import (
    CONVERSATION_SYSTEM as _CONVERSATION_SYSTEM,
    REFINEMENT_SYSTEM,
    FOLDER_IDEAS_SYSTEM,
    compact_prompts,
    PROPOSAL_SYSTEM as _SYSTEM,
)
from .workspace import _validate_windows_component, destination_components


DEFAULT_REQUEST_TIMEOUT = 120.0
INFERENCE_CONTEXT_TOKENS = 16_384
NO_FILES_MESSAGE = "No files available to organize."

MAX_FILES = 1_000
MAX_MANIFEST_BYTES = 256 * 1024
MAX_REQUEST_BYTES = 512 * 1024
MAX_RESPONSE_BYTES = 256 * 1024
MAX_USER_MESSAGE_CHARS = 2_000
MAX_ASSISTANT_MESSAGE_CHARS = 4_000
MAX_CONVERSATION_EXCHANGES = 8
MAX_CONTEXT_BYTES = 16 * 1024


class ProposalError(ValueError):
    """Invalid input/proposal or a failed local inference request."""


class ModelMemoryError(ProposalError):
    """The local server reported an allocation failure, never an accepted response."""


class CompletionLimitError(ProposalError):
    """The model stopped at a context/output limit; never accept or retry it."""


class MalformedJSONError(ProposalError):
    """Strict JSON parsing failed; never use partial data from this response."""


class JSONRetryError(ProposalError):
    """Both assistant generations failed strict JSON parsing."""


class DestinationProposalError(ProposalError):
    """Display-only context from validated IDs; the entire proposal is rejected."""

    def __init__(self, files, destination, reason, next_action):
        self.files = tuple(files)
        self.destination, self.reason, self.next_action = destination, reason, next_action
        sources = "\n".join(f"File: {filename!r} (file ID: {identifier})" for identifier, filename in self.files)
        super().__init__(
            f"Destination rejected\n{sources}\nRejected destination: {destination!r}\n"
            f"Python reason: {reason}\nNext action: {next_action}\n"
            "The entire proposal was rejected. No files were moved by this request."
        )


def _proposal_destination(folder, file_id, filename):
    """Validate the bounded path; attribute failure only after batch shape/IDs pass."""
    try:
        destination_components(folder)
    except (ValueError, UnicodeError) as exc:
        raise DestinationProposalError(
            ((file_id, filename),), folder, str(exc),
            "Ask for a root-relative destination with at most three folder components, separated by '/', "
            "using valid, nonreserved Windows names.",
        ) from None


def _exact_keys(value, keys) -> None:
    if type(value) is not dict or set(value) != set(keys):
        raise ProposalError("Unexpected object fields or type.")


def _component(value) -> None:
    if (not isinstance(value, str) or value in {"", ".", ".."}
            or "/" in value or "\\" in value or value.casefold() == "trash"):
        raise ProposalError("Unsafe Windows name.")
    try:
        if len(value.encode("utf-16-le")) > 510:
            raise ValueError("Component too long.")
        path = PureWindowsPath(value)
        if path.drive or path.root:
            raise ValueError("Rooted component.")
        _validate_windows_component(value)
    except (ValueError, UnicodeError) as exc:
        raise ProposalError("Unsafe Windows name.") from exc


def _encode(value) -> bytes:
    return json.dumps(value, ensure_ascii=True, allow_nan=False).encode("utf-8")


def _manifest(value) -> dict:
    _exact_keys(value, ("files", "destination_folders"))
    files, folders = value["files"], value["destination_folders"]
    if type(files) is not list or type(folders) is not list:
        raise ProposalError("Manifest files and folders must be lists.")
    if len(files) + len(folders) > MAX_FILES:
        raise ProposalError("Manifest entry limit exceeded.")
    ids, names = set(), set()
    copied_files, copied_folders = [], []
    for item in files:
        _exact_keys(item, ("file_id", "filename", "extension"))
        file_id, filename, extension = item["file_id"], item["filename"], item["extension"]
        if not isinstance(file_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", file_id):
            raise ProposalError("Invalid opaque file ID.")
        _component(filename)
        if not isinstance(extension, str) or extension != PureWindowsPath(filename).suffix:
            raise ProposalError("Extension does not match the filename.")
        if file_id in ids or filename.casefold() in names:
            raise ProposalError("Duplicate manifest file ID or name.")
        ids.add(file_id)
        names.add(filename.casefold())
        copied_files.append({"file_id": file_id, "filename": filename, "extension": extension})
    for folder in folders:
        _component(folder)
        if folder.casefold() in names:
            raise ProposalError("Manifest file/folder collision.")
        names.add(folder.casefold())
        copied_folders.append(folder)
    result = {"files": copied_files, "destination_folders": copied_folders}
    if len(_encode(result)) > MAX_MANIFEST_BYTES:
        raise ProposalError("Manifest byte limit exceeded.")
    return result


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProposalError("Duplicate JSON key.")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ProposalError("Nonfinite JSON numbers are not allowed.")


def _load_json(text):
    try:
        return json.loads(text, object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
    except (ValueError, RecursionError) as exc:
        detail = (f" {exc.msg} at line {exc.lineno}, column {exc.colno}."
                  if isinstance(exc, json.JSONDecodeError) else f" {exc}")
        raise MalformedJSONError("Invalid or ambiguous JSON." + detail) from exc


def parse_candidate_proposal(text: str, manifest: dict) -> dict:
    """Validate bounded JSON structure/IDs only; destination eligibility remains unchecked."""
    checked = _manifest(manifest)
    if not isinstance(text, str):
        raise ProposalError("Proposal content must be text.")
    try:
        if len(text.encode("utf-8")) > MAX_RESPONSE_BYTES:
            raise ProposalError("Proposal byte limit exceeded.")
    except UnicodeError as exc:
        raise ProposalError("Invalid proposal encoding.") from exc
    proposal = _load_json(text)
    _exact_keys(proposal, ("moves",))
    moves = proposal["moves"]
    if type(moves) is not list or len(moves) > len(checked["files"]):
        raise ProposalError("Invalid moves list.")
    known = {item["file_id"]: item["filename"] for item in checked["files"]}
    seen, result = set(), []
    # Establish the whole envelope and source identities before attributing a
    # destination failure. A later unknown/duplicate ID is a global rejection.
    for move in moves:
        _exact_keys(move, ("file_id", "destination_folder"))
        file_id, folder = move["file_id"], move["destination_folder"]
        if not isinstance(file_id, str) or file_id not in known or file_id in seen:
            raise ProposalError("Unknown or duplicate proposal file ID.")
        if not isinstance(folder, str):
            raise ProposalError("Destination folder must be text.")
        seen.add(file_id)
        result.append({"file_id": file_id, "destination_folder": folder})
    return {"moves": result}


def parse_proposal(text: str, manifest: dict) -> dict:
    """Strict proposal parsing for existing callers and the executable-plan builder."""
    proposal = parse_candidate_proposal(text, manifest)
    known = {item["file_id"]: item["filename"] for item in manifest["files"]}
    for move in proposal["moves"]:
        _proposal_destination(move["destination_folder"], move["file_id"], known[move["file_id"]])
    return proposal


def _endpoint(value: str) -> tuple[str, int]:
    try:
        if not isinstance(value, str) or any(ord(char) <= 32 for char in value):
            raise ValueError("Invalid endpoint text.")
        parts = urlsplit(value)
        if (parts.scheme != "http" or parts.username is not None or parts.password is not None
                or parts.path not in {"", "/"} or "?" in value or "#" in value
                or parts.netloc.endswith(":")):
            raise ValueError("Unsupported endpoint.")
        host = parts.hostname
        if host == "localhost":
            host = "127.0.0.1"  # Never trust environment/DNS resolution of localhost.
        if not host or "%" in host or not ipaddress.ip_address(host).is_loopback:
            raise ValueError("Endpoint must be loopback.")
        port = parts.port if parts.port is not None else 11434
        if not 1 <= port <= 65535:
            raise ValueError("Invalid endpoint port.")
        return host, port
    except ValueError as exc:
        raise ProposalError("Use an HTTP loopback endpoint without credentials or paths.") from exc


def _capture_rejected_body(response, path, diagnostic):
    """Read once for diagnostics and bounded error classification, never as a proposal."""
    if diagnostic is None and response.status != 500:
        return
    try:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    except IncompleteRead as exc:
        emit(diagnostic, "response", path=path, body=exc.partial, incomplete=True)
        report_error(diagnostic, exc, event="response_error", path=path)
    except Exception as exc:
        report_error(diagnostic, exc, event="response_error", path=path)
    else:
        emit(diagnostic, "response", path=path, body=body)
        if response.status == 500 and len(body) <= MAX_RESPONSE_BYTES:
            return body


def _memory_failure(body):
    if not body:
        return False
    try:
        value = _load_json(body.decode("utf-8"))
    except (UnicodeError, ProposalError):
        return False
    error = value.get("error") if isinstance(value, dict) else None
    if not isinstance(error, str):
        return False
    message = error.lower().replace("out-of-memory", "out of memory")
    return any(marker in message for marker in (
        "out of memory", "failed to allocate cpu buffer", "failed to allocate buffer of size",
        "requires more system memory", "insufficient memory", "not enough memory",
        "cuda_error_out_of_memory", "failed to allocate cuda", "failed to allocate rocm",
    ))


def _post_json(host: str, port: int, path: str, payload: bytes, timeout: float, *, diagnostic=None) -> dict:
    if len(payload) > MAX_REQUEST_BYTES:
        raise ProposalError("Request byte limit exceeded.")
    connection = None
    emit(diagnostic, "request", path=path, payload=payload, timeout=timeout)
    phase = "sending request"
    try:
        # HTTPConnection connects directly; it has no proxy/redirect machinery.
        connection = HTTPConnection(host, port, timeout=timeout)
        connection.request("POST", path, body=payload,
                           headers={"Content-Type": "application/json", "Accept": "application/json"})
        emit(diagnostic, "sent", path=path)
        phase = "waiting for response headers"
        response = connection.getresponse()
        emit(diagnostic, "status", path=path, status=response.status)
        emit(diagnostic, "check", path=path, text="HTTP status must equal 200")
        if response.status != 200:
            body = _capture_rejected_body(response, path, diagnostic)
            if _memory_failure(body):
                raise ModelMemoryError("Local Ollama returned HTTP 500: insufficient memory. No proposal accepted.")
            raise ProposalError(f"Local Ollama returned HTTP {response.status}; no proposal accepted.")
        emit(diagnostic, "check", path=path, text="Content-Encoding must be absent or identity")
        if response.getheader("Content-Encoding") not in (None, "identity"):
            _capture_rejected_body(response, path, diagnostic)
            raise ProposalError("Compressed responses are unsupported.")
        emit(diagnostic, "check", path=path, text="Content-Type must be application/json")
        if response.getheader("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            _capture_rejected_body(response, path, diagnostic)
            raise ProposalError("Expected a JSON response.")
        phase = "reading response body"
        body = response.read(MAX_RESPONSE_BYTES + 1)
        emit(diagnostic, "response", path=path, body=body)
        emit(diagnostic, "check", path=path, text=f"HTTP response bytes must not exceed {MAX_RESPONSE_BYTES}")
        if len(body) > MAX_RESPONSE_BYTES:
            raise ProposalError("Response byte limit exceeded.")
        emit(diagnostic, "check", path=path, text="HTTP body must decode as strict UTF-8 and unambiguous JSON")
        value = _load_json(body.decode("utf-8"))
        emit(diagnostic, "check", path=path, text="HTTP JSON envelope must be an object without an error field")
        if type(value) is not dict or "error" in value:
            raise ProposalError("Local Ollama returned an error or invalid response.")
        return value
    except TimeoutError as exc:
        raise ProposalError(
            f"Local Ollama POST {path} timed out while {phase} "
            f"(socket I/O timeout: {timeout:g} seconds); no proposal accepted. No automatic retry."
        ) from exc
    except (OSError, HTTPException, UnicodeError) as exc:
        if isinstance(exc, IncompleteRead):
            emit(diagnostic, "response", path=path, body=exc.partial, incomplete=True)
        raise ProposalError("Local Ollama request failed; no proposal accepted.") from exc
    finally:
        emit(diagnostic, "http_finished", path=path)
        if connection is not None:
            connection.close()


def _local_model(value: dict) -> None:
    if value.get("remote_host", "") != "" or value.get("remote_model", "") != "":
        raise ProposalError("Remote models are prohibited.")
    details, info = value.get("details"), value.get("model_info")
    if (type(details) is not dict or details.get("format") != "gguf"
            or type(info) is not dict or not info):
        raise ProposalError("Could not verify an installed local GGUF model.")


def _settings(model, endpoint, timeout) -> tuple[str, int]:
    host, port = _endpoint(endpoint)
    if (not isinstance(model, str) or len(model) > 128
            or not re.fullmatch(
                r"(?:[A-Za-z0-9][A-Za-z0-9_.-]*/)?[A-Za-z0-9][A-Za-z0-9_.-]*"
                r"(?::[A-Za-z0-9][A-Za-z0-9_.-]*)?", model)
            or model.lower().endswith((":cloud", "-cloud"))):
        raise ProposalError("Choose an explicitly installed local model name.")
    if type(timeout) not in (int, float) or not 0 < timeout <= 300:
        raise ProposalError("Timeout must be greater than zero and at most 300 seconds.")
    return host, port


def _proposal_schema(checked) -> dict:
    return {
        "type": "object", "additionalProperties": False, "required": ["moves"],
        "properties": {"moves": {"type": "array", "maxItems": len(checked["files"]),
            "items": {"type": "object", "additionalProperties": False,
                "required": ["file_id", "destination_folder"], "properties": {
                    "file_id": {"type": "string", "enum": [item["file_id"] for item in checked["files"]]},
                    "destination_folder": {"type": "string", "minLength": 1, "maxLength": 767},
                }}}},
    }


def _completion(host, port, model, timeout, system, data, schema, *,
                diagnostic=None, retry=False, context_tokens=None) -> str:
    # Legacy history-only conversations retain default thinking. Structured
    # draft edits use fast mode: Python, not the model, preserves unrelated moves.
    # num_ctx covers input and output; num_predict remains only an output ceiling.
    has_history = bool(data.get("history"))
    think = None if has_history and "current_proposal" not in data else False
    num_predict = min(8192, max(4096 if has_history else 2048,
                               256 * schema["properties"]["moves"]["maxItems"]))
    # Never repair or accept JSON stopped by this ceiling (done_reason below).
    if retry:
        system += (" The previous generation was rejected as malformed JSON. Generate a fresh complete "
                   "JSON object only, without markdown, trailing text or duplicate keys. "
                   "Preserve the user's current and earlier nonconflicting preferences. "
                   "Required JSON schema: " + _encode(schema).decode("utf-8"))
    # Both PyInstaller builds target smaller PCs. Keep the source baseline for comparisons.
    if context_tokens is None:
        context_tokens = 4096 if getattr(sys, "frozen", False) else INFERENCE_CONTEXT_TOKENS
    payload = _encode({
        "model": model, "messages": [{"role": "system", "content": system},
                                      {"role": "user", "content": _encode(data).decode("utf-8")}],
        "stream": False, "think": think, "format": schema,
        "options": {"temperature": 0, "num_predict": num_predict,
                    "num_ctx": context_tokens},
    })
    # Check the full chat request before even making the metadata request.
    if len(payload) > MAX_REQUEST_BYTES:
        raise ProposalError("Request byte limit exceeded.")
    options = {"diagnostic": diagnostic} if diagnostic is not None else {}
    metadata = _post_json(host, port, "/api/show", _encode({"model": model}), timeout, **options)
    emit(diagnostic, "check", path="/api/show", text="Model must be local GGUF with nonempty model_info and no remote_host/remote_model")
    _local_model(metadata)
    emit(diagnostic, "metadata_validated", path="/api/show")
    if not retry:
        emit(diagnostic, "memory", text=memory.available_memory().summary())
    envelope = _post_json(host, port, "/api/chat", payload, timeout, **options)
    raw_message = envelope.get("message")
    if type(raw_message) is dict and isinstance(raw_message.get("content"), str):
        emit(diagnostic, "content", text=raw_message["content"])
    emit(diagnostic, "check", path="/api/chat", text="done must be true; done_reason must equal stop; remote_host and remote_model must be empty")
    if (envelope.get("done") is not True
            or envelope.get("remote_host", "") != "" or envelope.get("remote_model", "") != ""):
        raise ProposalError("Incomplete or remote completion rejected.")
    emit(diagnostic, "check", path="/api/chat", text="done_reason must equal stop (length means context or output limit)")
    if envelope.get("done_reason") == "length":
        raise CompletionLimitError(
            "The model ran out of space before finishing its answer (context or output limit). "
            "No proposal was accepted.")
    if envelope.get("done_reason") != "stop":
        raise ProposalError("Incomplete or remote completion rejected.")
    message = envelope.get("message")
    emit(diagnostic, "check", path="/api/chat", text="message must be an assistant object with string content, no tools/unknown fields, and optional string thinking")
    if (type(message) is not dict or not {"role", "content"} <= set(message)
            or set(message) - {"role", "content", "thinking"}
            or message["role"] != "assistant" or not isinstance(message["content"], str)
            or ("thinking" in message and not isinstance(message["thinking"], str))):
        raise ProposalError("Unexpected assistant message or tool call.")
    return message["content"]


def _json_completion(*args, diagnostic=None, context_tokens=None):
    """One fresh generation retry for assistant JSON parsing only, never HTTP errors."""
    for attempt in range(2):
        # Transport/envelope failures are deliberately outside the retry catch.
        try:
            content = _completion(*args, diagnostic=diagnostic, retry=bool(attempt),
                                  context_tokens=context_tokens)
        except Exception as exc:
            report_error(diagnostic, exc, event="attempt_error", path="current")
            raise
        try:
            emit(diagnostic, "check", path="/api/chat", text="Assistant JSON must be a single complete value, with unique keys, finite numbers and no trailing data")
            _load_json(content)
            return content
        except MalformedJSONError as exc:
            report_error(diagnostic, exc, event="attempt_error", path="/api/chat")
            if attempt:
                raise JSONRetryError(
                    "Ollama returned invalid JSON after one automatic retry. "
                    "No proposal was accepted. Try again or choose another local model.") from exc
            emit(diagnostic, "retry", text=str(exc))
    raise AssertionError("Unreachable retry state")


def request_proposal(
    manifest: dict, *, model: str, endpoint: str = "http://127.0.0.1:11434",
    timeout: float = DEFAULT_REQUEST_TIMEOUT,
) -> dict:
    """Request review data using only the T5 inference manifest and a local model.

    Model selection and endpoint configuration are trusted caller inputs. The
    supplied manifest is validated and copied before networking. No filenames
    are sent until /api/show verifies local model metadata. Socket timeouts are
    finite I/O timeouts, not a hard wall-clock deadline for inference.
    """
    host, port = _settings(model, endpoint, timeout)
    checked = _manifest(manifest)
    if not checked["files"]:
        return {"moves": []}
    content = _json_completion(host, port, model, timeout, _SYSTEM, checked, _proposal_schema(checked))
    return parse_proposal(content, checked)


def _conversation_text(value, limit) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(char) < 32 and char not in "\n\r\t" for char in value)):
        raise ProposalError("Invalid conversation message or character limit exceeded.")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise ProposalError("Invalid conversation text encoding.") from exc
    return value


def _conversation_reply(value, checked, *, candidate_review=False) -> dict:
    _exact_keys(value, ("kind", "message", "moves"))
    if value["kind"] not in ("clarification", "proposal"):
        raise ProposalError("Invalid conversation kind.")
    message = _conversation_text(value["message"], MAX_ASSISTANT_MESSAGE_CHARS)
    if value["kind"] == "clarification" and (type(value["moves"]) is not list or value["moves"]):
        raise ProposalError("Clarification must have no moves.")
    try:
        proposal = _encode({"moves": value["moves"]}).decode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise ProposalError("Invalid conversation proposal data.") from exc
    parser = parse_candidate_proposal if candidate_review else parse_proposal
    moves = parser(proposal, checked)["moves"]
    return {"kind": value["kind"], "message": message, "moves": moves}


def request_conversation(
    manifest: dict, organization_request: str, *, model: str, history: tuple | list = (),
    endpoint: str = "http://127.0.0.1:11434", timeout: float = DEFAULT_REQUEST_TIMEOUT, diagnostic=None,
    candidate_review: bool = False, current_proposal: dict | None = None,
    context_tokens: int | None = None,
    prompt_mode: str = "standard",
) -> dict:
    """Return a validated clarification or normalized complete proposal.

    current_proposal, when supplied, is the caller's accepted/selected same-scan
    draft (never approval). It is strictly parsed and counted in the context byte
    limit. Refinements use explicit modify/replace/reset plus excluded_file_ids;
    Python preserves unmentioned moves in modify mode. Historical replies alone
    are not the current draft. All returned proposals still require fresh planning.

    candidate_review=True is an explicit trusted UI mode: validate structure,
    IDs and bounds, but retain invalid destination strings for read-only T17
    assessment. Those candidates cannot go directly to execution. The default
    remains strict. History in candidate mode retains original untrusted replies;
    it is not the selected, accepted or executed plan. Refinement replies in
    history are normalized complete proposals; their exact wire edits stay only
    in the bounded diagnostic capture.

    History is a list/tuple of complete {"request": user_text, "reply": envelope}
    pairs from this same scan, oldest first. Arbitrary role messages and extra
    fields are rejected. All prior replies are revalidated against the current
    manifest and copied; input/history is never mutated, retained or truncated.
    Seven prior pairs plus the current request fit the eight-exchange limit.
    Context bytes count _encode({"request": organization_request, "history":
    history, "current_proposal": current_proposal}) when a draft is supplied,
    including JSON escaping and all prior moves, excluding manifest.
    See module limits for text, manifest, request and response bounds.

    For T6 use {"moves": reply["moves"]} only when kind == "proposal", with
    the original trusted snapshot and captured proposal_scan_id. T11 owns
    same-scan history, stale-response rejection, superseding reviews and separate
    approval. Requests/history and all returned prose are untrusted inert data;
    neither prose nor typed yes/apply authorizes anything. No state is persisted.
    A validated empty manifest returns an application-owned no-op message without
    HTTP. Input/configuration/history checks still apply; callers must obtain a
    complete successful scan rather than substituting an empty list on failure.
    Model/endpoint/timeout are separate trusted caller configuration. Timeouts
    are finite socket I/O timeouts, not a total inference deadline. Only malformed
    assistant JSON permits one retry; all other validation/transport failures block.
    A trusted caller may supply a positive context_tokens override for num_ctx.
    When omitted, the source or packaged default applies.

    An optional diagnostic observer receives bounded-transport observations as
    immutable bytes/text. Observer failures are ignored. It has no approval or
    validation authority; errors and return values retain their usual meaning.
    """
    try:
        if type(candidate_review) is not bool:
            raise ProposalError("Candidate review mode must be a trusted boolean.")
        if prompt_mode not in ("standard", "folder_ideas", "filename_tidy"):
            raise ProposalError("Unknown conversation prompt mode.")
        if prompt_mode == "folder_ideas" and (history or current_proposal is not None):
            raise ProposalError("Folder ideas require a fresh conversation.")
        if context_tokens is not None and (type(context_tokens) is not int or context_tokens <= 0):
            raise ProposalError("Context tokens must be a positive integer.")
        reply = _request_conversation(manifest, organization_request, model=model, history=history,
                                      endpoint=endpoint, timeout=timeout, diagnostic=diagnostic,
                                      candidate_review=candidate_review, current_proposal=current_proposal,
                                      context_tokens=context_tokens, prompt_mode=prompt_mode)
        kind = "candidate_proposal" if candidate_review and reply["kind"] == "proposal" else reply["kind"]
        emit_json(diagnostic, "validated", {"moves": reply["moves"]}, kind=kind)
        return reply
    except Exception as exc:
        report_error(diagnostic, exc)
        raise
    finally:
        emit(diagnostic, "finished")


def _request_conversation(manifest, organization_request, *, model, history, endpoint, timeout, diagnostic,
                          candidate_review=False, current_proposal=None, context_tokens=None, prompt_mode="standard"):
    host, port = _settings(model, endpoint, timeout)
    checked = _manifest(manifest)
    request = _conversation_text(organization_request, MAX_USER_MESSAGE_CHARS)
    if type(history) not in (tuple, list) or len(history) >= MAX_CONVERSATION_EXCHANGES:
        raise ProposalError("Invalid history or conversation exchange limit exceeded.")
    copied_history = []
    for pair in history:
        _exact_keys(pair, ("request", "reply"))
        copied_history.append({
            "request": _conversation_text(pair["request"], MAX_USER_MESSAGE_CHARS),
            "reply": _conversation_reply(pair["reply"], checked, candidate_review=candidate_review),
        })
    context = {"request": request, "history": copied_history}
    baseline = None
    if current_proposal is not None:
        # Even in candidate-review mode, the existing draft must be strictly valid.
        baseline = parse_proposal(_encode(current_proposal).decode("utf-8"), checked)
        context = {"history": copied_history, "current_proposal": baseline, "request": request}
    if len(_encode(context)) > MAX_CONTEXT_BYTES:
        raise ProposalError("Conversation context byte limit exceeded.")
    if not checked["files"]:
        return {"kind": "clarification" if prompt_mode == "folder_ideas" else "proposal",
                "message": NO_FILES_MESSAGE, "moves": []}
    schema = _proposal_schema(checked)
    schema["required"] = ["kind", "message", "moves"]
    schema["properties"].update({
        "kind": {"type": "string", "enum": ["clarification", "proposal"]},
        "message": {"type": "string", "minLength": 1, "maxLength": MAX_ASSISTANT_MESSAGE_CHARS},
    })
    system = _CONVERSATION_SYSTEM
    if baseline is not None:
        schema["required"] += ["mode", "excluded_file_ids"]
        schema["properties"].update({
            "mode": {"type": "string", "enum": ["modify", "replace", "reset"]},
            "excluded_file_ids": {"type": "array", "maxItems": len(checked["files"]),
                "uniqueItems": True, "items": {"type": "string", "enum": [f["file_id"] for f in checked["files"]]}},
        })
        # Structured decoding follows property order: decide edit scope and
        # cancellations before emitting destinations, not after a full move list.
        fields = ("kind", "mode", "excluded_file_ids", "moves", "message")
        schema["properties"] = {key: schema["properties"][key] for key in fields}
        schema["required"] = list(fields)
        system = REFINEMENT_SYSTEM
    if prompt_mode == "folder_ideas":
        schema["properties"]["kind"]["enum"] = ["clarification"]
        schema["properties"]["moves"]["maxItems"] = 0
        system = FOLDER_IDEAS_SYSTEM
    elif prompt_mode == "filename_tidy":
        initial, refine = compact_prompts()
        system = initial if baseline is None else refine
    content = _json_completion(host, port, model, timeout, system,
                              {"manifest": checked, **context}, schema, diagnostic=diagnostic,
                              context_tokens=context_tokens)
    emit(diagnostic, "check", path="/api/chat", text="Reply must satisfy conversation/refinement keys, kind, mode, unique current IDs, disjoint moves/exclusions, bounds and destination validation")
    value = _load_json(content)
    if baseline is not None:
        return _refined_reply(value, baseline, checked, candidate_review=candidate_review)
    reply = _conversation_reply(value, checked, candidate_review=candidate_review)
    if prompt_mode == "folder_ideas" and reply["kind"] != "clarification":
        raise ProposalError("The opening folder question cannot propose moves.")
    return reply


def _refined_reply(value, baseline, checked, *, candidate_review=False):
    """Normalize an untrusted amendment into the existing complete proposal shape."""
    _exact_keys(value, ("kind", "message", "moves", "mode", "excluded_file_ids"))
    mode, excluded = value["mode"], value["excluded_file_ids"]
    known = {item["file_id"] for item in checked["files"]}
    if (mode not in ("modify", "replace", "reset") or type(excluded) is not list
            or len(excluded) > len(known)
            or any(type(identifier) is not str or identifier not in known for identifier in excluded)
            or len(set(excluded)) != len(excluded)):
        raise ProposalError("Invalid refinement mode or excluded file IDs.")
    reply = _conversation_reply({key: value[key] for key in ("kind", "message", "moves")},
                                checked, candidate_review=candidate_review)
    if set(excluded) & {move["file_id"] for move in reply["moves"]}:
        raise ProposalError("A refinement cannot both move and exclude the same file.")
    if reply["kind"] == "clarification":
        if mode != "modify" or excluded:
            raise ProposalError("A clarification cannot change the draft.")
        return reply
    if mode == "reset" and (excluded or reply["moves"]):
        raise ProposalError("Reset must contain no moves or exclusions.")
    # In replace mode, consistent exclusions simply restate that those files
    # are absent from the complete new plan. Disjoint/known IDs were checked above.
    if mode == "modify":
        merged = {move["file_id"]: move for move in baseline["moves"] if move["file_id"] not in excluded}
        merged.update((move["file_id"], move) for move in reply["moves"])
        reply["moves"] = list(merged.values())
    # Normalized candidates still go through T17 assessment and strict T6 planning.
    return _conversation_reply(reply, checked, candidate_review=candidate_review)
