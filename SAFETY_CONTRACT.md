# Safety contract: filename-only local AI organizer

Updated 2026-12-04 for the revised filename-only MVP. These are required behaviors, not claims that all features exist. This replaces earlier AI-later sequencing and permits reviewed batches of file moves. Completed validation and configuration protections remain in force.

## Implemented presentation and safety boundaries

The current implementation supports bounded destinations with one to three folder components. T14 grouping/explanations, T15 review feedback, T16 nested destinations and T17 visible candidate exclusions are implemented. Malformed proposals and uncertain shared safety conditions still block the whole request. None relaxes source validation or grants model authority.

- T14 groups related filenames across extensions and allows uncertain files to remain untouched. Its prompt cannot guarantee correct semantic grouping. It cannot infer contents, expand the selected root or require every file to move. Last-result explanations retain only bounded read-only text, never reusable approval or a live executable plan; explaining a result performs no model or file operation.
- T15 labels every proposal as unexecuted. Only Python execution results establish completed actions; model claims never establish success. Candidate-specific rejection details are inert user-visible text.
- T16 accepts destination_folder as a canonical root-relative folder path of at most three components. Sources remain top-level regular files. Every component and existing ancestor must satisfy the current Windows-name, containment, reserved-root-Trash, app-state, redirect, identity and storage checks. Explicitly planned missing ancestors are created parent-first only within the approved bounded plan, with journaled identities and revalidation before dependent work. No automatic directory cleanup or rollback.
- T17 excludes independently invalid destination choices before final planning, visibly recording which moves were rejected and why. A malformed or untrustworthy envelope, unknown/duplicate source IDs, stale/incomplete scan, unsafe root or unresolvable shared dependency rejects the entire response. All collision participants and dependent moves must be excluded together or the whole proposal rejected; never silently select a winner.
- The remaining candidate set must pass complete T6 validation and receive a new exact-plan review and explicit approval. Rejected files remain unchanged; unused folder creations are removed from the plan. Old approval never transfers to a reduced proposal. Execution-time failures still stop the batch; this does not authorize continuing past failed moves.

T16 supersedes the former one-component restriction. T17 adds a read-only assessment before the strict planner: syntax errors, known destination collisions and typed occupied-target conflicts may exclude candidates visibly. Redirects, permission failures, changed sources/ancestors and unclassified failures remain global. The strict planner still rejects any invalid retained candidate, including when deselected. Execution always stops on unexpected failure or cancellation. No content access, new mutation type or recursive source scan is authorized by this revision.

## 1. User-selected boundary

- One existing folder is explicitly selected by the user and validated by Python. Configuration changes are trusted UI actions, never AI proposals.
- Keep app configuration and journals outside managed content. Refuse overlapping managed roots and app-state directories.
- Never move, rename, delete, or replace the root. Never expand scope automatically after an invalid selection or configuration error.
- MVP scans only regular files directly in that folder. Moves preserve filenames and stay within the same root and volume, targeting root-relative folders of at most three components. Existing subfolders are not recursively reorganized.
- Refuse absolute/rooted/drive-relative paths, traversal, invalid Windows names, alternate data streams and reserved names. Symlinks, junctions and unsupported reparse points remain forbidden in selected roots/ancestors and all operation paths. Validate root ancestors and resolved containment using path components.
- Scan policy revision (2026-12-05): a known symbolic link or junction encountered as a child entry is an explicit exclusion, not an incomplete scan. Identify it using no-follow filesystem metadata (symlink mode or Windows symlink/mount-point reparse tag), never by filename or exception text. Do not resolve, traverse, read contents from or modify the link/target. Report skipped relative names locally; omit them from eligible entries, observations and model manifests. The UI explains exclusions after successful automatic scans and manual rescans. Skipped entries still count toward the scan-entry limit. Unknown reparse objects, metadata access failures, disappearing entries, unsupported objects and later validation failures still block the scan. Normal folders named My Music/My Pictures/My Videos are not specially excluded. This supersedes whole-scan rejection solely for known child links; it does not permit partial scans after errors or weaken execution validation.
- Keep top-level Trash reserved and excluded. Do not adopt existing user directories as app state.
- Reject whole-drive roots (including non-system drives). Resolve actual Windows, Program Files (native/x86), ProgramData and current-user Local/Roaming/LocalLow AppData locations using Windows Known Folder APIs. Reject a selected root equal to, inside, or containing these locations. Mandatory protection has no UI/AI override; discovery failure blocks organization. This implementation requires 64-bit Windows/Python.
- Persist user-protected folders separately from the selected root. Their entire subtrees are excluded as sources and destinations, including absent paths later recreated. A root containing a user exclusion remains usable; a root inside an exclusion does not. Validate canonical paths and compare Windows path components case-insensitively.
- Skip Windows hidden/system entries during scans; refuse hidden/system roots, ancestors, sources and destination parents during validation/execution. A dot-prefixed name alone is not a Windows hidden attribute. Do not loosen redirect/reparse checks.
- The settings UI alone changes user exclusions. Saving invalidates the scan, model conversation context, pending plan and confirmation, and requires folder reselection. Bind scans/approvals to the settings revision; changing exclusions back does not revive an old approval. Recheck saved policy before inference and each executable step, including after durable intent recording.
- Malformed/unreadable existing protection configuration blocks application services. A missing configuration is treated as first launch. Do not silently drop exclusions when a saved root becomes invalid. App-owned configuration and journals remain readable even though AppData cannot be organized.
- Do not descend into excluded folders or include their names in generated manifests. Parent-entry metadata may be examined to enforce exclusions and detect external changes; this is not a promise of zero metadata access. Recovery records remain intact; protected historical paths produce uncertainty without live subtree inspection. User-entered chat text and previously displayed diagnostics are not retroactively erased.

- Target local fixed NTFS storage on Windows 11 with 64-bit Python 3.12+. Reject detected unsupported locations; do not claim that path syntax alone proves storage suitability.

## 2. No user-file content reads

- Scan directory entries for filenames/extensions only. Never read user-file bytes, compute hashes, extract metadata from file contents, render previews, or index contents.
- Filesystem metadata such as type, identity, size, timestamps, link count, and volume may be inspected for safety, not sent to AI for classification.
- Reading/writing app-owned configuration and execution journals is allowed. Tests may create/read disposable fixture files to verify preservation.
- Never launch user files, use associated applications, or execute a file suggested by the model.

## 3. AI proposes only

- Send only opaque file IDs, filenames/extensions, necessary destination folder names and bounded user organization requests/follow-up context to a local Ollama model. Never automatically include absolute roots, safety metadata, configuration, journals or execution logs in chat context.
- AI has no filesystem tools, shell, arbitrary Python execution, configuration editing, approval ability, or execution API.
- Conversational replies may contain strictly validated, bounded inert explanation or clarification text. Clarifications contain no moves. The only actionable proposal is a bounded structured list of file IDs and canonical root-relative destination folders of one to three components separated by `/`. Each component is bounded to 255 UTF-16 code units and the constructed destination path to 32,760; reject malformed separators before path normalization. Python supplies the root, sources, plan identity, observations, and creation steps.
- Reject unknown fields/actions, malformed types/JSON, duplicate or unknown IDs and oversized responses globally. Unsafe destination names are excluded from executable candidates and shown with their rejection reasons; they never reach the executor. Never execute generated code or interpret filenames as instructions.
- Use a loopback endpoint without remote redirects/proxy forwarding or cloud fallback. No automatic model downloads or app-launched shell setup commands.
- Inference and assessment never change managed files. Model failure or globally invalid output provides no actionable plan; independently rejected moves remain untouched even if the user later approves the valid remainder.

## 4. Review and authorization

- Scanning and requesting a proposal do not change managed files or create destination folders.
- Show every source, destination, and new folder before approval. User approval is explicit; cancel, empty response, or closing the review executes nothing.
- Every AI organization request uses a fresh complete scan and recovery check. Preserve follow-up history only while its filename mapping and observations remain unchanged; otherwise discard old context before inference. No new scan can inherit approval from an earlier plan.
- Changing to a different validated folder or choosing Reset chat deletes the conversation, draft, reviews, history, transient chat archive and diagnostic captures. Reset chat retains the current folder/model; it retires confirmation and invalidates late worker replies. No previous chat is archived. Reset is unavailable during execution/closing and never clears recovery blockers or durable recovery journals.
- Chat messages such as yes/apply and model-generated text never constitute approval. Only an application-controlled confirmation of the current exact plan authorizes execution. Follow-ups and superseded cards cannot retain approval.
- Folder creation for organization is part of the approved plan; it is not performed immediately on AI suggestion.
- User can reject/deselect moves. Checkbox edits are local drafts with no approval authority and immediately retire prior confirmation. A changed subset must pass strict planning when Review and apply is chosen, before the exact new plan is displayed for separate confirmation. The executable plan must exactly match the reviewed subset; unneeded folder creations are removed. Empty, invalid, stale or unvalidated selections cannot execute.
- Root changes, rescans, plan edits, or new proposals invalidate approval. AI cannot set the approval flag. Do not replay an already executed plan.
- Revalidate the whole batch before starting and every relevant ancestor/path/identity before each operation, including after durable intent recording. Stale source or destination conditions require a new review.

## 5. File preservation

- Never overwrite, including conflicts appearing after review. No collision suffixes, fallback replacement, copy/delete fallback, or filename changes.
- Reject duplicate sources/destinations, case-insensitive collisions, file/folder conflicts, multiply-hard-linked source files, and unsupported objects.
- Only approved folder creation and same-volume moves are executable in the MVP. No deletion, Trash/restore operation, purge, folder moves, or automatic cleanup of user files.
- Preserve existing models and reserved Trash checks; unsupported action values must still be rejected by the MVP executor even if a general model type can represent them.
- Handle locks, missing files, permission failures, disk failures, and cancellation accurately. A batch is sequential, not all-or-nothing. Stop on the first unexpected failure and report completed and untouched items.

## 6. Minimal execution record

- Before a move, persist intent in app-local state; afterward persist its outcome. If intent cannot be saved, do not execute. If outcome recording fails, stop and report recovery required.
- Record original/destination relative paths, root identity, all relevant ancestor identities, observed file identity, and status. Missing planned ancestors carry absence rather than invented identities; create them parent-first and persist each resulting identity before dependent work. Account only for proved directory-entry changes and directly touched directory metadata changes from this executor. No file contents in records; filenames are private data, kept local with no telemetry.
- After interruption, inspect incomplete operations and report actual or uncertain outcomes. Never delete, overwrite, or blindly repeat a move to repair ambiguity.
- One-level journals retain version 1; nested plans use version 2 with bounded complete ancestry evidence (at most six observations per move). Existing records are read without destructive migration; unknown versions or inconsistent ancestry/order fail explicitly. Keep the 8 MiB journal-byte, 2,000-operation and 1,000-journal bounds. Reject plans exceeding the operation-count bound before approval; byte/persistence failures stop safely without truncation.
- A simple app-wide mutation lock prevents concurrent app instances executing batches. It does not lock out unrelated software.
- Retain original records. The live executor may close operations it knows were never submitted while preserving their evidence. Uncertain attempts remain blocking until explicit trusted acknowledgement of unchanged records and fresh inspectable findings; that acknowledgement preserves historical uncertainty and permits only a fresh reviewed plan, never repair/retry/resume. Chat text cannot acknowledge recovery. There is no automatic rollback or general undo; completed moves and any empty newly created folders may remain and must be shown to the user.

## 7. Verification and limits

Tests precede implementation, use only disposable fixtures, and remain grouped/commented by behavior. Preserve T0/T1/T2/T4 code and tests. Add focused integration coverage for config-to-validator use, no content reads, hostile filenames/proposals, approval, collisions, cancellation, interrupted moves, and journal failures. Real Windows nested-junction validation and replacement tests pass in the T16 session. Three real-symlink tests (including the nested directory case) skip because Windows denies creation permission; these still require a suitable environment before deployment. Mocked behavior is not equivalent.

The utility prevents unauthorized operations through its own interface. It does not sandbox the operating system or guarantee protection against malicious concurrent path substitution, compromised external processes, or hardware loss. Python validation must be called at the operation boundary; model instructions alone never enforce safety.

See [ARCHITECTURE.md](./ARCHITECTURE.md) for the minimal design and [TASKS.md](./TASKS.md) for remaining work.


## Bounded malformed-JSON retry (2026-12-06)

Only assistant JSON parsing failures may cause at most one automatic fresh
local generation using the same captured filename manifest and user context.
Never repair malformed JSON, accept a valid prefix, execute model content or
transfer approval. All retried proposals still pass strict structure/ID validation,
destination assessment, full planning and explicit exact-plan confirmation.
Transport failures and safety/schema validation failures are not retried. Stale
scan/source/context checks remain authoritative after either generation. This
permits inference recovery only, never automatic retry/resume of file operations.
