# Local File Assistant: simplified MVP

Updated 2026-12-04. This scope replaces the earlier enterprise-style roadmap and the AI-later sequencing. T16 extends consolidated main `0ebe987` (T15 plus cleanup `f82ac22`), retaining T14, T11 and inference/diagnostic fixes. T17 candidate assessment is implemented on T16 commit `20dc1a4`; T18 adds shared protected-location policy and user exclusions; T12 deployment qualification remains; see TASKS.md for current status. See [SAFETY_CONTRACT.md](./SAFETY_CONTRACT.md), [UX.md](./UX.md) and [TASKS.md](./TASKS.md).

## Goal and workflow

A lightweight conversational Windows application organizes a user-selected folder using local Ollama AI. Chat is primary; folder selection and Ollama status are secondary. [UX.md](./UX.md) defines conversation states, refinement, inline review cards and application-controlled confirmation:

**Select folder -> Describe request -> Scan filenames -> Discuss/refine proposal -> Review move cards -> Explicitly confirm -> Python executes approved operations.**

Only filenames and extensions inform organization. Never read user-file contents: no text extraction, hashing, thumbnails, document parsing, embeddings, or content indexing. Filesystem metadata may be inspected solely for validation and change detection. Reading the application's own configuration and move records is permitted.

The implemented scope scans regular files directly inside the selected folder, preserves each filename and moves them into root-relative destinations with one to three folder components, such as `Projects/Samurai/Sources`. T16 implements validation, planning, execution, recovery and preview for these bounded chains. Sources remain top-level: recursive scanning/reorganization and folder moves are out of scope. Existing safe destination folders may be reused; new folders are derived from and created only for explicitly approved moves.

No delete/trash/restore UI, file launching, standalone rename, copy, cross-volume move, background watching, general-purpose agent, or cloud inference in the MVP. Preserve existing Trash exclusions and model types for compatibility; their presence does not enable those actions.

## Preserve completed work

- **T0:** safety/design decisions; this revision intentionally changes product sequencing and reduces scope.
- **T1:** Python >=3.12 metadata, Windows baseline, and strict qualification runner. The earlier manual baseline passed 15 tests without skips.
- **T2:** existing-root/path validation, Windows names, ancestor link/junction checks, canonical containment, and tests.
- **T3:** destination validation for existing parents, the original single planned root child, and T16 explicitly planned nested ancestors, without creating folders.
- **T4:** immutable data classes and atomic configuration persistence, now integrated with T2 and rejecting overlap with app state. Request parsing rejects rooted paths and malformed fields.
- **T5:** bounded read-only scans, listing, nonrecursive filename search, and inference manifests with local metadata snapshots.
- **T13:** local Ollama HTTP client with strict proposal parsing, local-model checks, loopback-only requests, payload bounds and fake-transport tests. Live-model verification is recorded in [TASKS.md](./TASKS.md).
- **T6:** immutable review planning bound to the trusted root and scan, strict proposal validation, metadata revalidation, collision checks and subset selection. Derives required folders without creating them; carries no approval or execution capability.
- **T8:** strict app-local JSON journals, a Windows process execution lock and metadata-only inspection of unfinished records. Reuses T6 plans and observations; performs no managed filesystem operations.

Keep the package layout, Python files, public validation functions, and existing tests. Do not redesign completed foundations. Configuration can store the user's chosen root; the model cannot choose or replace it. The sample sandbox constant is not the active authorization policy.

T9 and journal completion are implemented in `99b27ee` and reviewed on 2026-11-22: 246 tests ran, 244 passed, two real-symlink tests skipped due to session privileges. Real Windows moves and cancellation/recovery tests passed. T13 conversation support is implemented and reviewed in `01e3753`; its synthetic two-turn local-model smoke passed. T11's Tkinter checkpoint is `e3d3492`; the user subsequently requested PySide6 (Qt) for clearer UI code. The current Qt workflow and stylesheet replace that renderer without changing the controller or backend. Automated and scripted native GUI checks are recorded in UX.md. T14 adds a recorded live-model disposable Qt workflow and read-only explanations in docs/testing.md. Native manual UX and end-to-end release qualification remain pending.

## Minimal components

| Component | Responsibility |
| --- | --- |
| [protection.py](./file_assistant/protection.py) | Resolve mandatory Windows locations and represent immutable user exclusions/settings revision; shared path and attribute protection. No execution or configuration writes. |
| [workspace.py](./file_assistant/workspace.py) | Shared validation for root, existing files, and future destinations. |
| [config.py](./file_assistant/config.py) | Persist trusted selection and protected folders atomically; strict service loading blocks corrupt policy. Keep app state separate from managed files. |
| [models.py](./file_assistant/models.py) | Existing entries, requests, observations, plans and results; `OrganizationPlan` binds an immutable batch of operation plans to its root and scan. |
| [scanning.py](./file_assistant/scanning.py) | Metadata-only listing, filename search and bounded scan snapshots/manifests. No content reads, inference, approval or execution. |
| [operation_messages.py](./file_assistant/operation_messages.py) | Human-readable scan/planning/execution messages and templates. No policy, protocol keys, statuses or executable behavior. |
| [planning.py](./file_assistant/planning.py) | Read-only T17 candidate assessment and T6 immutable review planning. Retains private in-process plan provenance; never issues approval or executes operations. |
| [operations.py](./file_assistant/operations.py) | T9 app-owned approval, fixed-NTFS preflight and journaled no-replace execution. Re-exports existing planning and scan APIs for compatibility. |
| [ollama_client.py](./file_assistant/ollama_client.py) | Implemented: send a bounded filename manifest to local Ollama; parse and validate the proposal format. No filesystem execution. |
| [prompts.py](./file_assistant/prompts.py) | Application-owned proposal and conversation instructions. Imported as static strings; guide suggestions without granting safety or execution authority. |
| [diagnostics.py](./file_assistant/diagnostics.py) | Bounded, thread-safe in-memory observations with immutable snapshots and failure-isolated capture hooks. No filesystem or execution access. |
| [ui/](./file_assistant/ui/) | Implemented T11 chat, request/refinement context, inline T6 review cards, app-controlled confirmation, actual results and recovery review; secondary folder/model controls. |
| [recovery.py](./file_assistant/recovery.py) | Implemented: strict JSON batch journals, Windows app-wide execution lock and metadata-only interrupted-run inspection. No executor or automatic repair. |
| [recovery_messages.py](./file_assistant/recovery_messages.py) | Human-readable journal, locking and inspection messages/templates; no schema values or state-transition logic. |
| [__main__.py](./file_assistant/__main__.py) | Wire the components and start the UI. |

The UI calls Python operations. Operations enforce safety independently of the UI and AI. The Ollama client receives an in-memory manifest; it never receives filesystem capabilities. A single background worker handles scan/inference/planning/execution/recovery I/O; a Qt timer polls completion results and updates widgets on the GUI thread.

Use PySide6 Qt Widgets for the UI, the standard library for the existing backend/worker, and the existing unittest setup. The user-authorized UI migration replaces the original Tkinter choice. `PySide6-Essentials>=6.12,<7` supplies QtCore, QtGui and QtWidgets (plus its matching Shiboken binding runtime); the full PySide6 meta-package and its unused add-ons are unnecessary. See [Qt's package details](https://doc.qt.io/qtforpython-6/package_details.html). A small local HTTP client remains sufficient for Ollama; no agent framework, MCP tools, plugin system, ORM or dependency-injection framework. Preserve the existing dataclasses and safety boundaries.

## Backend boundaries: a concrete organization request

The planning extraction (2026-12-05) keeps `operations.build_organization_plan`
and `operations.assess_organization_proposal` as direct exports of the same
functions in `planning.py`. No wrapper, second validator or duplicate registry
is introduced. The planner owns the weakly retained built-plan provenance and
its lock. Approval/execution in `operations.py` share that lock and registry,
while keeping issued-plan and one-use approval registries private to execution.
A remembered plan is still review data: explicit confirmation of the original,
unchanged object remains mandatory. The dependency is operations -> planning;
planning never imports operations or grants an execution capability.

This extraction preserves existing parsers, journal bounds, models, errors and
filesystem checks. Separating the Ollama-independent proposal parser and recovery
storage is deferred; neither is needed for this refactor. Existing behavioral
tests stay in place, with focused import/approval tests in `tests/test_planning.py`.

The read-only extraction preserves existing callers: `operations.scan_files` and
`scanning.scan_files` are the same function, and snapshot classes/constants are
also re-exported. New scan-specific code and tests belong to `scanning.py` and
`tests/test_scanning.py`. The scanner depends on the existing workspace validators,
models and message text; it does not import the planner, journal, UI or Ollama.
Its pure `_observe` metadata conversion is reused by planning/execution so that
identity comparisons retain the same meaning.

For a request to put `budget.xlsx` in `Finance`, responsibilities are:

| Owner | Concrete work |
| --- | --- |
| `scanning.py` | Observe the top-level filename, assign an opaque ID and retain local safety metadata. Never open the spreadsheet. |
| `ollama_client.py` | Send the bounded filename manifest and validate the model response format. It can suggest `Finance` but cannot create it. |
| `planning.py` | Map that ID to the trusted snapshot, validate the destination and build a review containing the required folder creation and move. |
| UI controller | Display the exact plan and obtain application-controlled confirmation of its current selection. |
| `operations.py` approval/execution functions | Enforce the one-use approval, revalidate filesystem evidence and execute the approved no-replace operations. |
| `recovery.py` | Persist intent/outcome and retain evidence when execution is interrupted or uncertain. |
| `operation_messages.py` | Supply unchanged diagnostic wording; changing a message cannot change a validation condition. |

A small flat package remains sufficient. Keep protocol strings such as `move`,
`mkdir`, `file_id` and `recovery_required` with their owning code; they are data
contracts rather than display copy. Avoid a generic `utils.py`, service framework
or separate module for every function.

A possible later extraction is planning versus execution, but the current builder,
approval issuer and executor share one registry of app-owned plans and consumed
approvals. Preserve that single authority and existing tests before separating
those responsibilities. Likewise, extracting pure proposal validation from the
Ollama transport can remove the planner's client dependency in a separate task.
Neither follow-up is implemented by this read-only extraction. Recovery remains
intact because its persistence and state-transition rules are tightly connected.
Only its human-readable wording is extracted to `recovery_messages.py`. The two
Ollama system prompts live in `prompts.py`; the client retains its existing prompt
aliases and sends the exact same text. These are plain Python constants, without
runtime file loading, template engines or new dependencies. Docstrings, path
syntax literals and short model validation messages remain beside their code.

## UI package boundaries

The user-requested refactor replaces the single `ui.py` with a package grouped by purpose. Existing imports from `file_assistant.ui` and the `python -m file_assistant` launch command remain valid.

| Module | Responsibility |
| --- | --- |
| [ui/__init__.py](./file_assistant/ui/__init__.py) | Public UI imports, `QApplication` composition and `main()` launch. |
| [ui/controller.py](./file_assistant/ui/controller.py) | Public controller facade, UI-session state, revision invalidation, worker dispatch and cancellation/close lifecycle. No widget rendering. |
| [ui/controllers/](./file_assistant/ui/controllers/) | Conversation/explanation routing, context/recovery and review/confirmation functions; small state records and a synchronized app-owned activity tracker. No new service or execution authority. |
| [ui/desktop.py](./file_assistant/ui/desktop.py) | Qt Widgets layout, inert plain text, review/confirmation controls, GUI-thread polling with `QTimer`, and safe close events. |
| [ui/developer_details.py](./file_assistant/ui/developer_details.py) | Nonmodal read-only request diagnostics with inert text, manual clipboard Copy and in-memory Clear. Receives only a store, not execution services. |
| [ui/services.py](./file_assistant/ui/services.py) | Thin adapters over existing configuration, validation, scanning, Ollama, planner, approval, executor and recovery APIs. Called on the worker for I/O; approval issuance is an in-memory UI action. |
| [ui/worker.py](./file_assistant/ui/worker.py) | One background worker with queued results; callbacks run only when polled by the UI thread. |
| [ui/formatting.py](./file_assistant/ui/formatting.py) | Inert text summaries from Python-owned plans, execution reports and recovery evidence. |
| [ui/session_log.py](./file_assistant/ui/session_log.py) | Legacy bounded archive helper retained for compatibility; active chat reset/folder switching clears it instead of capturing conversations. |
| [ui/session_log_dialog.py](./file_assistant/ui/session_log_dialog.py) | Legacy viewer helper; no longer exposed by the desktop after chat-deletion revision. |
| [ui/chat_widgets.py](./file_assistant/ui/chat_widgets.py) | Welcome prompts that fill drafts and the optional model-settings dialog; no backend execution authority. |
| [ui/theme.py](./file_assistant/ui/theme.py) | Installed-font selection, packaged stylesheet and optional native Windows caption colors. No backend authority or custom painting. |
| [ui/theme.qss](./file_assistant/ui/theme.qss) | Qt stylesheet for colors, fonts, rounded borders, focus and disabled controls. Included as package data in `pyproject.toml`. |

The controller uses services and text formatting without constructing widgets. The desktop renders controller-owned state. Qt draws rounded surfaces from stylesheet rules; there is no manual raster/canvas rounding code. Model content is always plain text, never rich text, links or generated authorization controls. Backend validation and execution boundaries remain unchanged. See UX.md for the visual design, exact controls and verification limits.

## Observational developer diagnostics

Each service instance owns a diagnostic store. A conversation worker starts a capture with the submitted request/model and trusted captured revision; it binds the scan identity before inference. The existing client accepts an optional `diagnostic` observer on `request_conversation`. Request bytes, send completion, response status, already-read body bytes and assistant content are observed before the applicable validation checks. The observer sees immutable bytes/text, never a live parsed reply or approval object. Validation results are copied to JSON for display; parser, transport and planner checks remain authoritative.

The UI retains four requests with explicit per-field limits, snapshots under a short in-memory lock, and GUI-thread rendering. Late events cannot recreate cleared/evicted entries. The main Qt timer only refreshes an open panel when store data changes; it makes no new HTTP requests. The panel does not evaluate JSON or expose approval/execution APIs. Initialization/capture/rendering/clipboard errors are caught within the diagnostic path. For a rejected status/header response, the client can make one bounded best-effort body read for an attached observer; it never parses, decompresses, rereads or accepts that body. A capture-read failure is separate from the original rejection. The inspector itself makes no disk writes, user-file reads or requests. The client permits one fresh assistant-JSON retry as described below. See [Developer details](./UX.md#developer-details) for exact bounds and unavailable/partial-body behavior.

## AI boundary and proposal format

The implemented T13 extension accepts bounded organization messages/follow-ups and a strict conversational reply envelope as specified in UX.md. Clarifications carry no moves; model prose is inert. T11 extracts the existing move proposal for T6, retains trusted request/scan identities, and invalidates stale cards and approval. No agent framework or planner rewrite is needed.

The application creates a scan ID and assigns each eligible file an opaque ID. Send only that ID, filename, extension and needed destination folder names, plus bounded organization conversation context through the T13 conversation interface. Do not send absolute paths, user-file bytes, configuration, journal data, or security metadata. Treat filenames as untrusted data, including names that look like instructions.

The initial proposal format is deliberately narrow:

```json
{
  "moves": [
    {"file_id": "f1", "destination_folder": "Documents"}
  ]
}
```

Destination folders are canonical root-relative paths of one to three validated Windows components, separated by `/`. Empty/dot/traversal components, backslashes, drive/rooted/UNC paths, alternate streams, invalid/reserved names and the top-level Trash subtree are rejected. Components are limited to 255 UTF-16 code units; the constructed destination is bounded to 32,760 UTF-16 code units. Arbitrary paths remain forbidden. Omitted files remain unchanged. An empty move list is a valid no-op. Python derives missing folders from approved moves; there is no separate AI command to create arbitrary directory trees.

Reject malformed JSON, unknown keys, wrong types, unknown/duplicate file IDs, excessive output, unsafe folder names, reserved names, and any extra action such as shell, delete, root selection, or approval. Use a strict parser and explicit checks, never eval or generated Python. Structured-output support improves reliability but is not authorization; validate every response regardless of model claims.

Use only a loopback Ollama endpoint and a user-authorized local model. The desktop uses the user's requested `qwen3.5:9b` default immediately; Change model permits an optional explicit override without adding a required selection step. The existing local-model verification remains in force before filenames are sent. Do not follow redirects or system proxies to a remote service. No cloud fallback, automatic model download, or shell invocation from the app. Apply finite request timeouts, response-size limits, and a documented manifest/file-count limit; an oversized folder must produce a clear message rather than a silently incomplete plan. Verify exact Ollama API/model compatibility during implementation.

AI proposals never contain an authoritative root, plan ID, observation record, or confirmation flag. Python maps file IDs back to the captured scan and builds existing OperationRequest/OperationPlan objects. The small OrganizationPlan aggregate contains those plans rather than duplicating them. The UI displays exact relative source/destination paths and required new folders from the plan. Deselecting moves removes their unneeded folder creations. Checkbox edits update a local draft and revoke confirmation immediately; Review and apply regenerates a changed selection before exact confirmation.

Implemented planning boundary: `build_organization_plan(workspace, snapshot, proposal, *, proposal_scan_id, selected_file_ids=None)` returns a fresh immutable `OrganizationPlan`. The caller retains the scan ID at inference dispatch and supplies it with the current scan/root; model output cannot supply this context. Both JSON and dictionary proposals undergo T13 parsing. Planning requires complete successful scan evidence, revalidates root/source/existing-parent identity and metadata, validates the whole proposed batch before selection, preserves basenames and uses `validate_destination(..., planned_folders=...)` for explicit absent ancestors. The original `planned_folder` option retains its single-root-child behavior. Every move includes root/source, each destination ancestor and destination observations in the existing model tuples. Missing ancestors have no object identity; their parent identity is also absent until that parent exists. Case variants share canonical folder spelling, creations are deduplicated and sorted parent-first, and selection removes entire unused chains. File/folder conflicts across all proposed destinations and ancestors reject the complete proposal before selection. Plans exceeding the unchanged 2,000-operation journal limit fail before approval, without truncation. These checks perform no managed writes and cannot replace T9 execution-time revalidation or T11's approval lifecycle.

## Execution and essential recovery

On explicit approval, Python freezes the selected plan, binds it to the chosen root and scan, prevalidates the whole batch, then performs one operation at a time. Revalidate source identity/metadata, every relevant destination ancestor, destination absence and root before each operation, including after intent persistence. Changing the selected folder, rescanning, or receiving another proposal invalidates prior approval. Do not reuse approvals or replay completed plans.

No overwrite, including a destination created after preview. Use a verified same-volume no-replace move primitive; never silently fall back to copy/delete or choose a new name. Preserve basenames; refuse multi-hard-linked sources, redirects, and unsupported objects. Check collisions across the entire proposed batch, including case-insensitive names and file/folder conflicts.

A batch is not an atomic filesystem transaction. Stop on failure or cancellation between moves; show completed, failed, and not-started operations. Do not promise rollback. Completed moves remain in place and must be recorded.

Use a small app-local JSON journal initially, rather than the previously proposed SQLite subsystem. Record intent durably before each move and outcome afterward using atomic journal replacement. If recording intent fails, do not move. If recording the outcome fails after a move, report uncertainty and block further execution. Record root identity, original and destination relative paths, observed identity, and status. On restart, inspect unfinished records without reading contents. Show identifiable outcomes; ambiguous/missing state requires user resolution and must never trigger automatic deletion, overwrite, or retry. Empty created folders may remain after failure; report them rather than automatically removing them.

Allow only one executing app instance through a simple OS-released lock. A global app mutation lock is sufficient for this MVP; no multi-user coordination service. Persist journals outside managed roots and do not remove unfinished records automatically. There is no automatic undo feature in this release; the move record supports user recovery.

Implemented T8 boundary: `ExecutionLock(workspace, state_directory=None)` uses a nonblocking Windows byte-range lock in the existing app-state directory. All instances must use the same trusted directory. The lock file remains after release; its presence alone never implies ownership. T9 must hold the lock across journal/recovery checks, `begin_batch`, `record_intent`, execution and `record_outcome`. Every dependent mkdir or move must carry ancestor identities recorded by preceding successful mkdir outcomes. Only a proved mkdir supplies identity to its direct children. The executor verifies directory identities/attributes and exact immediate-entry deltas; only directly touched directory size/mtime and permitted mkdir link-count changes are refreshed. Changed child-directory signatures are reflected in their containing entry views without adopting unrelated ancestor metadata changes. Replacement or redirects between operations sharing an ancestor stop the batch. Persistence failure stops the current session; failed outcome publication preserves the last durable intent. Corrupt/unresolved journals block new batches, retained batch IDs prevent replay, and a new lock session cannot automatically resume an interrupted batch. `inspect_recovery` reports source-only, destination-only, ambiguous or unsafe states from recorded identities and live metadata; it never changes files or resolves the record automatically.

Journal updates flush/fsync a same-directory temporary file, close it and atomically replace the batch JSON. This prevents partially published JSON during ordinary process interruption, but does not guarantee directory-metadata persistence on Windows or immunity to hardware caching/power loss. Completed and unresolved journals are retained; bounds are 8 MiB per file, 2,000 operations per batch and 1,000 journals. Limits fail explicitly; cleanup, automatic resolution and rollback are not provided. One-level batches retain version-1 records; nested batches use version 2 with at most six observations per move (root, source, up to three ancestors and destination). Both are strictly validated without rewriting old files; unknown versions and inconsistent ancestry/order/evidence fail explicitly. The operation, byte and journal-count limits have not increased. A byte-limit/persistence failure stops execution and retains existing evidence and effects. Storage preflight, approval enforcement and actual no-overwrite operations remain T9 responsibilities.

Implemented T9 completion: known unsubmitted operations can be retained as `not_executed`; uncertain attempts remain blocking. Explicit `resolve_recovery` acknowledgement compares the exact journal and fresh metadata findings, preserves the original evidence and permits a new plan. It never resumes, repairs or retries the old batch. T11 must collect this acknowledgement separately from move approval; model text cannot supply either.

## Implemented T14-T17

T14 grouping/explanations, T15 truthful review feedback, T16 bounded nested destinations and T17 visible candidate exclusions are implemented. Keep existing interfaces wherever possible; the strict planner/executor remain the authorization boundary.

The client and UI explicitly handle a complete empty scan without inference. After execution, the UI retains at most 16 KiB of read-only proposal/outcome summary text, separate from scan IDs, plans and approval handles. Explanation requests and the explicit Explain last result button use this local summary without HTTP, scanning or execution. Unsupported/mixed result follow-ups ask for clarification. Root reselection clears the summary; a rescan may retain it as historical text only. Exact earlier cards/results remain visible if the summary is truncated. The model's rationale is separate from application-confirmed outcome facts.

The public ConversationController delegates workflows to ui/controllers/ modules. Processing labels come from a fixed application-owned vocabulary and are observed through a small synchronized tracker; Qt updates remain on the GUI thread. This is the existing controller split by responsibility, not an additional workflow engine.

T14 asks the local model to consider the entire supplied filename set, recognize relationships and possible projects, choose meaningful groups, then return one structured proposal. Extensions are a fallback. Exact base-name pairs can be strong evidence; generic names such as walkSprite.xcf require surrounding context or user clarification. Uncertain files can remain unchanged. Do not introduce multiple analysis calls, persistent semantic memory, embeddings, content reads or game-specific rules. Improve the conversational prompt actually used by the UI and measure behavior on varied synthetic everyday cases.

T15 makes the application responsible for truthful status and useful errors: proposed moves are explicitly unexecuted; only executor reports establish results. Rejection messages identify a candidate destination and reason when safely attributable. Model prose remains untrusted even when it claims completion.

T16 extends the existing destination_folder field to a bounded relative path. Source discovery and models are unchanged. Strict parsing, both Ollama prompts/schema, full destination/folder previews and exact-plan confirmation cover nesting. Directory existence labels come from plan observations, including nested existing folders. Typed occupied-ancestor conflicts identify all affected proposal candidates without filtering any move. A suggested hierarchy stays inert until its complete dependent operation plan is confirmed. Fake HTTP and offscreen Qt integration verify subset pruning, stale controls and actual disposable-file execution; real nested Windows junction tests pass. Real symlink tests remain privilege-blocked, and no new live-model or release qualification is claimed.

T17 implements a small read-only assessment before final strict T6 planning: distinguish globally invalid responses from independently invalid destination choices. Invalid JSON/schema/IDs or missing trusted scan/root evidence reject the whole proposal. Individually excluded moves and dependent conflicts are shown explicitly. Revalidate the entire retained set, rebuild its creation steps and obtain fresh approval. No arbitrary exception swallowing, automatic repair or partial execution on errors. The existing executor still stops on unexpected failure.

File ownership, ordering, depth limit and acceptance criteria are in TASKS.md. No new service, workflow framework or plugin layer is needed.

## Security limits and deployment

Python allowlists and validators are the enforcement boundary for this app. The local model is only a text generator: no filesystem tools, shell, Python execution, autonomous loop, or self-approval. This does not claim OS isolation from a separately compromised Ollama process or another program running as the user. Concurrent hostile path replacement remains an explicit limitation; never describe validation alone as a security sandbox.

Initial supported target: Windows 11, 64-bit Python >=3.12, local fixed NTFS folder. Reject detected unsupported/reparse storage and document that drive-letter syntax alone does not prove NTFS, fixed storage, or absence of cloud synchronization. T9 implements a small fixed-NTFS storage preflight before execution; no broad filesystem compatibility layer.

Deployment first means a documented local installation: Python, Ollama, one tested local model, install/launch commands, and a disposable-folder smoke test. Ollama setup/model download is an explicit user prerequisite; organization runs locally afterward. Test the actual selected model, not a broad model matrix. A bundled executable can follow an explicit request; an installer, code signing, enterprise telemetry, CI fleet, and automatic updater are not MVP dependencies.

The README and older guide may still describe AI-later sequencing until the deployment-documentation task updates them. This architecture and the safety contract govern the new scope; do not delete completed safety work to match older prose.


### T17 assessment and retained-plan boundary

`parse_candidate_proposal` checks bounded JSON, exact fields/types and unique known
IDs. `parse_proposal` and `build_organization_plan` remain strict. The desktop opts
into `request_conversation(..., candidate_review=True)` so original destination
strings can reach assessment. Default client callers retain strict behavior.
Original bounded model replies remain in history and diagnostics; the inspector
labels candidate data as structure/IDs only, never an approved plan.

`assess_organization_proposal` in `operations.py` returns immutable `MoveCandidate`,
`RejectedMove` and `ProposalAssessment` data from `models.py`. It checks shared
snapshot/root/source evidence before and after assessment, including sources of
rejected moves. Syntax failures are independent; case-insensitive file/folder
collisions exclude every producer and dependent candidate. Typed occupied-target
failures exclude all affected descendants. Other failures block globally.

Assessment reuses the strict planner for complete-batch filesystem checks rather
than duplicating the validator. Temporary plans are discarded, never approved or
exposed by the assessment; their weak registrations expire. Each conflict retry
removes at least one candidate, bounded by the existing manifest limit. The caller
must build a fresh strict plan from all retained candidates before review. No
approval or executor path accepts an assessment directly. Selection operates only
on the retained proposal and cannot resurrect rejected IDs. Executor/journal
behavior is unchanged: unexpected failure still stops the batch.


### T18 protected locations

`protection.py` resolves Windows Known Folders using `SHGetKnownFolderPath` (no guessed drive or basename blacklist). Successful system discovery is cached for the process; failures block work. Restart after changing Windows known-folder locations. The x64 known-folder API requires a 64-bit Python process. Current-user AppData and system/application locations are mandatory; arbitrary third-party installations outside these locations need a user exclusion.

`config.py` persists exclusions and a fresh revision on each settings save. `ui/services.py` supplies the current immutable policy explicitly to scans, assessment, planning, approval, execution and recovery. Public low-level APIs keep an optional policy argument for trusted callers; they always enforce system protection. Callers handling saved exclusions must supply the current policy, just as they must supply the trusted current root/scan. The model receives neither settings authority nor filesystem APIs.

Scan snapshots retain policy locally; manifests contain only eligible names/extensions. Plan/approval registries bind policy in memory, leaving journal and plan serialization unchanged. Application execution re-reads app-owned policy before each safety check under the execution lock, including the check after intent is persisted. Changed policy rejects/stops the batch; no automatic continuation. Existing no-overwrite, cancellation and recovery behavior remains.

`ui/protected_folders.py` is a small secondary settings dialog. Add/remove affects only user exclusions; mandatory rules have no disable control. Save retires reviews, clears inference context and requires folder reselection; Cancel preserves the current review. Settings are disabled during background work/execution. Prior local timeline/diagnostic evidence is retained, not resent after a settings reset.

These are application safeguards against accidental selection. They do not prevent another process changing paths/settings in the final check-to-use gap. Path exclusions are location-based, not persistent identity tracking of folders moved externally. No ACL changes, privileged service, sandbox framework or new dependency is introduced.


### Fresh request scans and folder chat isolation

Each organization request performs recovery inspection and a fresh scan before
inference, including follow-ups. The earlier snapshot is comparison evidence,
never the input scan reused for inference/planning. Identical manifests and
observations permit existing bounded history; changed files clear that history
before sending, preventing old IDs from changing meaning. Policy changes retain
the existing fail-closed behavior. Local result explanations remain scan-free.

Successful selection of a different canonical root deletes chat/review/result
state, transient archives and diagnostic captures, and increments UI chat generation
to discard the old draft. Revision checks discard late replies. Invalid/same-folder
selection preserves the visible transcript while approval invalidation continues.
Reset chat performs the same deletion in the current folder/model. Durable recovery
journals and recovery blockers remain independent and are never cleared by reset.


## Child link exclusions (2026-12-05)

The scanner classifies child entries using `Path.lstat()` before strict path
validation. Known symbolic links and mount-point/junction reparse tags are
excluded without resolving targets. Other entries still pass the existing strict
validator; a later redirect or any unclassified reparse/access failure blocks the
scan. Root and operation path validation are unchanged.

`ScanResult.skipped_links` is an optional tuple of relative names (default empty),
preserved by listing, name search and snapshots. It is local display evidence,
not model input or execution authority. The model manifest and journal format
are unchanged. Both conversation and manual rescan acceptance use `scan_notice`
to show the exclusion count and up to ten quoted names, with an explicit omitted
count. Existing entry limits include skipped links. No name whitelist, target
resolution, recursive scanning or extra dependency is introduced.


Checkbox selection timing (2026-12-06): `ReviewCard.selection_dirty` distinguishes
local selected IDs from the last validated plan. `select_moves` performs only
in-memory ID checks, revision advancement and confirmation invalidation.
`open_confirmation` dispatches strict planning once for a dirty, nonempty subset;
its accepted result opens a fresh exact confirmation without approval. Unchanged
validated plans keep the existing direct confirmation path. UI callbacks bind both
plan ID and render-time controller revision; execution additionally refuses a dirty
selection. Backend planning/approval/execution implementations remain unchanged.


## Malformed assistant JSON recovery (2026-12-06)

The local Ollama request uses nonstreaming schema-format output and temperature 0.
Keep types, required keys, additionalProperties=false, supplied-ID enum and finite
bounds. Destination regex grammar was removed from the generation schema after
synthetic Qwen3.5:9b checks reproduced extra JSON fragments with the old schema.
Python's destination syntax, depth, collision, containment and execution checks
remain unchanged. A generation schema is guidance, never execution authority.
Prompt-only simplification failed a measured check and weakened grouping quality,
so the established classification prompt is retained.

`_json_completion` catches only strict parsing failure of assistant content, after
a successful local-model check and complete chat envelope. It permits one new
show/chat pair with unchanged manifest/request/history and a trusted JSON-only
reminder plus schema text. Rejected content is not repaired, accepted as a prefix,
added to history or fed back to the model. Both responses reject duplicate keys,
nonfinite values and syntax errors; retried content passes all normal schema/ID
validation and strict Python planning before separate review/confirmation.
Transport, HTTP, remote/incomplete envelopes, length limits and schema/safety
validation failures do not trigger retries. A second parsing failure is explicit.

Diagnostics retain up to four exchanges per request, including the rejected
attempt and retry reason, under existing per-field and four-request retention
bounds. Clear/eviction cannot be undone by late retry events. Compact Developer
details summarizes show metadata and parsed move counts; full wire payloads,
including model licence and thinking fields, remain opt-in in the read-only view.


Chat deletion revision (2026-12-06): the former temporary chat archive behavior is
superseded. `_clear_chat` clears session conversation/review state and diagnostic
captures; it is shared by validated folder switches and `reset_chat`. Explicit
reset invalidates the revision, signals inference cancellation and clears pending
work. Late replies cannot restore the chat, and a cancelled queued conversation
returns before opening diagnostic capture. Reset preserves current root/model and
recovery state; durable journals and execution APIs are unchanged. Session chat log
is no longer exposed in Settings; prior helper types are retained for compatibility.


Diagnostic enrichment (2026-12-06): bounded `HttpExchange` snapshots retain passive
request/response summaries, raw assistant text, timing, validation stage, rejection
and traceback per exchange, including each retry. `DiagnosticStore` derives metadata
from the already captured bounded wire text; it cannot change the client response.
HTTP timing uses the capture's monotonic clock. `report_error` formats traceback
strings without locals; no exception/frame objects are retained. The transport
emits passive check/completion events around unchanged validations and reads.
Inference settings, system prompts, schema, retry policy and safety rules remain
unchanged. The existing inspector renders these fields and keeps exact captured
payloads under its full-payload toggle; no separate logging service or disk writes.


Inference context revision (2026-12-07): every Ollama chat request, including the
single malformed-JSON retry, explicitly requests num_ctx=16384. The generation
ceiling and original thinking policy are retained: initial false, follow-up null
(model default). Disabling follow-up thinking was tested and rejected because it
ignored a file exclusion. This practical context budget uses more model memory;
it is not a token-fit guarantee for every permitted manifest/history. No prompt,
schema, input bound, retry policy or filesystem rule changed. Length-limited
completions remain rejected before parsing, now with CompletionLimitError and
specific user feedback. Diagnostics keep one origin when the same error passes
through multiple layers. Evidence and limits are recorded in docs/testing.md.


Conversational refinement (2026-12-07): reuse controller.proposal, ReviewCard and
same-scan history; no new state service or executor API. Before invalidation the
controller copies accepted moves filtered by the current checkbox selection.
After fresh recovery/scan checks it rebuilds a temporary strict plan (no approval)
to validate this baseline and passes current_proposal through Services.converse.
The Ollama client validates/bounds it separately from historical model replies.
Only draft-bearing requests use the extended wire envelope: mode=modify/replace/
reset and excluded_file_ids. _refined_reply validates disjoint unique known IDs,
merges modify into the baseline, and returns the existing kind/message/moves
shape. No patch reaches the planner or executor. The complete result still passes
T17 assessment and strict T6 planning with new scan/plan identity. Existing APIs
without current_proposal keep their prior complete-proposal response shape.

Failed follow-ups retain inert draft data and a read-only Draft card, never the
old plan/confirmation capability. Original snapshot binding remains until a
successful fresh result; a later changed scan drops old draft/history before
inference. Cancellation/reset/reselection retire draft state using the existing
revision mechanism. Raw responses remain in the local bounded inspector; stored
conversation history contains normalized complete responses. Semantic scope is
model-selected and reviewable, not proof of user intent or execution authority.


Refinement completion (2026-12-11): put the latest request after history/current
proposal in serialized input. The focused refinement prompt defines its precedence;
output schema order places mode and exclusions before moves. Structured draft edits
use think=false, including their one parse-only retry; legacy history-only requests
keep the earlier default-thinking policy. No other inference limits change. This
narrow exception supersedes the earlier blanket follow-up thinking description.
Replace mode may explicitly exclude other known IDs absent from its new move list;
duplicate/unknown IDs, overlap with moved IDs, invalid fields or nonempty reset are
still rejected. This is a declared wire contract, not JSON repair. The complete
normalized proposal still passes unchanged assessment, planning and confirmation.
