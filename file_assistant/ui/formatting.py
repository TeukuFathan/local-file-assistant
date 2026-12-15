"""Inert text summaries of Python-owned plans, results and recovery evidence."""

from pathlib import PureWindowsPath

from ..ollama_client import CompletionLimitError, DestinationProposalError, JSONRetryError, ModelMemoryError
from ..workspace import DestinationConflictError
from ..scanning import IncompleteScanError


PROPOSAL_STATUS = "Suggested moves — no files have been moved by this proposal."


def attribute_destination_conflict(error, snapshot, proposal):
    """Match a typed validator conflict to known, already-validated candidates only."""
    if not isinstance(error, DestinationConflictError):
        return error
    target = error.relative_destination.casefold()
    names = {file.file_id: file.filename for file in snapshot.files}
    affected = tuple((move["file_id"], names[move["file_id"]]) for move in proposal["moves"]
                     if (move["destination_folder"].casefold() == target
                         or move["destination_folder"].casefold().startswith(target + "/")
                         or f"{move['destination_folder']}/{names[move['file_id']]}".casefold() == target))
    if not affected:
        return error
    return DestinationProposalError(
        affected, error.relative_destination, error.reason,
        "Ask for another folder, then Inspect / rescan and review a fresh proposal. Existing files are kept.",
    )


def request_feedback(error):
    """Never infer candidate attribution from an exception's free-form text."""
    if isinstance(error, IncompleteScanError):
        return (f"Folder scan could not finish safely.\n{error}\n"
                "Ollama was not contacted. No files were moved by this request.\n"
                "Next action: Choose a smaller folder to organize, or resolve the listed scan issues "
                "and use Settings > Rescan folder. Do not remove protected or system entries just to pass the scan.")
    if isinstance(error, ModelMemoryError):
        return ("There wasn't enough memory to run the local model. No files were moved.\n"
                "Close other apps and try again. If you're using 9B, open Settings > Local model "
                "and choose Lightweight (qwen3.5:4b) if installed. "
                "No model was switched and nothing was sent to the cloud.")
    if isinstance(error, CompletionLimitError):
        return (f"{error}\nNo files were moved by this request.\n"
                "Try a shorter conversation using Reset chat and restate your preferences, "
                "or choose a smaller folder. See Developer details for the reported limits.")
    if isinstance(error, JSONRetryError):
        return f"{error}\nNo files were moved by this request. See Developer details for both attempts."
    if isinstance(error, DestinationProposalError):
        return str(error)
    return (f"Request blocked (global; no individual destination identified): {error}\n"
            "No files were moved by this request.\n"
            "Next action: Inspect / rescan, then restate your request using at most three destination folder components. "
            "If Ollama is unavailable, check the local service and installed model first.")



def scan_notice(snapshot):
    """Explain metadata-identified exclusions without exposing them to the model."""
    skipped = snapshot.result.skipped_links
    if not skipped:
        return ""
    names = ", ".join(repr(name) for name in skipped[:10])
    if len(skipped) > 10:
        names += f" (+{len(skipped) - 10} more)"
    return (f"Skipped {len(skipped)} linked entries: {names}.\n"
            "These links were not followed or changed. Only ordinary files directly inside the selected "
            "folder are eligible. To organize a linked location, select the actual folder separately.")


def rejection_summary(rejected):
    """Python assessment evidence only; rejected paths are inert display strings."""
    if not rejected:
        return ""
    lines = [f"Rejected moves: {len(rejected)} - excluded from this plan; these files stay unchanged."]
    for move in rejected:
        lines.extend([f"File: {move.filename!r} (file ID: {move.file_id})",
                      f"Rejected destination: {move.destination_folder!r}",
                      f"Python reason: {move.reason}"])
    lines.append("Next action: review the remaining moves, or revise the request and generate a fresh proposal.")
    return "\n".join(lines)


def bounded_text(text, limit=8192):
    """Bound retained UTF-8 text explicitly, without splitting a code point."""
    raw = str(text).encode("utf-8", errors="replace")
    if len(raw) <= limit:
        return raw.decode("utf-8")
    marker = "\n[Summary truncated; see the earlier exact review/result.]"
    return raw[:limit - len(marker.encode("utf-8"))].decode("utf-8", errors="ignore") + marker


def _group_lines(requests, prefix):
    groups = {}
    for request in requests:
        folder = str(PureWindowsPath(request.destination).parent)
        groups.setdefault(folder, []).append(request.source)
    return [f"{prefix} {folder}: {', '.join(names)}" for folder, names in groups.items()]


def proposal_explanation(plan, snapshot, rationale):
    """Group membership/omissions are plan facts; rationale stays model suggestion."""
    moves = [op.request for op in plan.operations if op.request.action == "move"]
    selected = {move.source for move in moves}
    unchanged = [file.filename for file in snapshot.files if file.filename not in selected]
    lines = _group_lines(moves, "Proposed group")
    lines.append(f"Unchanged files: {len(unchanged)}")
    lines.append("Unchanged by this selection: " + (", ".join(unchanged) or "None"))
    lines.extend(["Proposal explanation (model suggestion; filenames only):", rationale])
    return "\n".join(lines)


def proposal_intro(plan):
    """Friendly counts from validated move operations, never model prose."""
    moves = [op.request for op in plan.operations if op.request.action == "move"]
    folders = {PureWindowsPath(move.destination).parent.as_posix().casefold() for move in moves}
    return (f"I suggest organizing {len(moves)} file{'s' if len(moves) != 1 else ''} "
            f"into {len(folders)} folder{'s' if len(folders) != 1 else ''}. "
            "Review the suggestion below before applying it.")


def plan_summary(plan):
    """Exact app-owned paths, shared by the review and confirmation displays."""
    folders = [op.request.destination for op in plan.operations if op.request.action == "mkdir"]
    moves = [op.request for op in plan.operations if op.request.action == "move"]
    lines = [f"Folder: {plan.root}", f"Selected moves: {len(moves)}",
             "New folders: " + (", ".join(folders) if folders else "None")]
    lines.extend(f"{move.source}  ->  {move.destination}" for move in moves)
    return "\n".join(lines)


def format_report(report, plan):
    by_id = {op.plan_id: op.request for op in plan.operations}

    def label(identifier):
        op = by_id.get(identifier)
        if op is None:
            return "Unknown operation"
        return (f"Create folder {op.destination}" if op.action == "mkdir"
                else f"{op.source} -> {op.destination}")

    lines = [f"{report.status}: {report.message}"]
    moved = [by_id[result.plan_id] for result in report.completed
             if result.status == "success" and result.plan_id in by_id
             and by_id[result.plan_id].action == "move"]
    lines.extend(_group_lines(moved, "Moved into") or ["Confirmed moved files: None"])
    if report.stopped:
        lines.append(f"Stopped: {label(report.stopped.plan_id)} ({report.stopped.status}): {report.stopped.message}")
    lines.extend(f"Not started: {label(identifier)}" for identifier in report.not_started)
    lines.append("Created folders: " + (", ".join(report.created_folders) or "None"))
    if report.recovery_required:
        lines.append("Recovery inspection required. Records are retained; use Inspect / rescan.")
    return "\n".join(lines)


def recovery_summary(review):
    journals, findings = review
    lines = ["Acknowledge current evidence only. This does not retry, resume or undo any operation."]
    for journal in journals:
        lines.append(f"Historical folder: {journal.plan.root}")
        by_id = {op.plan_id: op.request for op in journal.plan.operations}
        for finding in findings:
            if finding.batch_id != journal.plan.plan_id:
                continue
            op = by_id[finding.operation_id]
            lines.append(f"{op.action}: {op.source or ''} -> {op.destination}\n"
                         f"{finding.conclusion}: {finding.detail}\n"
                         f"Observed evidence: {finding.observations!r}")
    return "\n".join(lines)
