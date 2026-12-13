# Conversational local file assistant UX

Updated 2026-12-04. Desktop UX specification, including T18 and the user-requested chat-first visual refresh. The Tkinter version was checkpointed in `e3d3492` before the user-requested migration to PySide6 (Qt). T15 builds on consolidated main and cleanup `f82ac22`, retaining T14 explanations, empty-scan handling and app-owned processing status. Deployment qualification remains T12 work.

## Product and scope

Chat is the primary interface. Users describe how they want the selected folder organized, receive conversational replies from local Ollama, and refine suggestions through follow-up messages. Proposed moves appear as reviewable cards in the conversation. Python validates plans; only an explicit application-controlled confirmation can start execution.

The workflow is: **select folder -> describe request -> scan filenames -> discuss proposal -> review cards -> explicitly confirm -> see actual results**.

This user-approved UX replaces the earlier form-oriented T11 presentation. The safety boundaries and backend responsibilities in TASKS.md and ARCHITECTURE.md still apply. The T13 conversation extension (`01e3753`) preserves the original moves-only API. T11 now connects it to desktop chat, review cards, explicit confirmation and execution/recovery reporting. TASKS.md records verification and remaining work.

The MVP still organizes only regular files directly inside one user-selected folder, using filenames and extensions. Preserve basenames; T16 supports destinations with at most three root-relative folder components, such as `Projects/Samurai/Sources`, without recursive source scanning. No file-content reads, previews, attachments, recursive organization, deletion, arbitrary rename, file launching, shell commands, cloud inference, autonomous tools, or general-purpose agent behavior.

## Screen and interaction

The main area is a scrollable conversation with a bottom text composer and Send button. Enter in the composer sends a message; Shift+Enter inserts a new line. No button is a default Enter/Return action, so Enter never confirms file operations. Messages, proposal cards, confirmation controls and execution reports are visually distinguishable.

A compact navy header contains the app name and a Settings menu. A single context row shows the selected folder and Choose folder / Change folder. The full path remains available as a tooltip and in the exact move review. Settings contains Local model, Protected folders, Rescan folder and Developer details. Reset chat sits beside Change folder. Model selection opens a small dialog with the current model and latest request status; it is not a continuously polled health indicator. Stop appears beside the composer only while work is pending.

Per the user's choice, `qwen3.5:9b` remains active by default. Opening the app, selecting a folder, opening settings or choosing a starter prompt does not contact Ollama or authorize file changes. The model check still runs before filenames are sent. Conversation status is short, application-owned language; model/transport details stay in settings and the diagnostic inspector.

These are secondary controls, but the active folder remains visible during review and confirmation. The model cannot select or change it. Selecting a folder validates and saves the choice and inspects recovery records; it does not send filenames to Ollama. Every request sent to Ollama first checks recovery and captures a fresh filename scan. Follow-up context is retained only when the manifest and safety observations are unchanged. If files changed, old file-ID context is discarded and the conversation explains that earlier preferences must be restated. Existing local explanation actions remain read-only and do not call Ollama or scan. An unsent request remains local in the composer; selecting a folder does not submit it automatically. After switching to a different validated folder, the visible conversation, draft, old reviews and inference context are cleared. Earlier conversation text is deleted, including its temporary log and diagnostic captures. Cancelling the picker, an invalid selection, or selecting the same canonical folder does not archive/erase the visible chat. Each app launch starts without an active folder and with the user-authorized `qwen3.5:9b` default, even though the earlier folder choice is saved in app configuration.

Without a validated folder, Choose folder uses the same deep-green primary style as other main actions. Cancellation/invalid selection retains that emphasis; a valid selection changes it to the quiet Change folder action. Execution/closing still disables context changes.

The welcome screen asks "What would you like to organize?" and explains: "Choose a folder, then tell me what you have in mind. I'll suggest a plan. You decide what moves." Three text suggestions fill an editable draft only. Users must Send explicitly. After the first conversation event, the welcome screen gives way to messages and inline reviews; the redundant startup instruction is omitted from the visible conversation. The welcome content can scroll on smaller windows without hiding the composer.

Example conversation:

1. User: "Group my photos and spreadsheets into separate folders."
2. Assistant: "I suggest Pictures and Spreadsheets. Review the proposed moves below."
3. Cards show `holiday.jpg -> Pictures/holiday.jpg` and `budget.xlsx -> Spreadsheets/budget.xlsx`, with both new folders identified.
4. User: "Call the spreadsheet folder Finance, and leave the photos where they are."
5. The earlier proposal is marked Superseded. A fresh validated card shows only `budget.xlsx -> Finance/budget.xlsx`.
6. The user selects Review and apply, checks the exact summary, then clicks the application-owned Confirm moves button.
7. An application result message reports what actually happened. The assistant never claims completion based on its own prediction.

Ambiguous requests may receive a brief clarification question. Unsupported requests receive a concise scope explanation, without executing a partial interpretation. A reply without proposed moves creates no actionable card.

## Relationships, hierarchy, review feedback and planned exclusions

T14 grouping/explanations, T15 review feedback and T16 nested destinations are implemented. T17 visible candidate exclusions are implemented. Existing no-write-before-confirmation and stale-review protections stay in force.

- Group from the complete filename context, not extension buckets alone. A source/export pair such as samuraiBase.xcf and samuraiBase.png can share a project folder. Include walkSprite.xcf only when the surrounding names or user instructions support the same project; otherwise leave it untouched or ask. Apply the same reasoning to household paperwork, travel, study, work and other everyday collections.
- Preview a bounded hierarchy such as Projects/Samurai/Sources and Projects/Samurai/Exports only where that detail is useful. The full relative destinations and all required new folders must be inspectable; do not create a hierarchy merely to make the proposal look sophisticated.
- Show application-owned "Suggested moves — no files have been moved by this proposal." beside every pending review, even if model prose wrongly claims completion. After submission, refer to Python's actual results separately. Prompt wording helps but cannot enforce truthful model prose.
- Show selected, rejected and unchanged counts. Independent invalid moves are visibly excluded with source, proposed destination and Python-generated reason. Globally invalid responses remain fully blocked. Rejection details appear in the review and exact-plan confirmation; no rejected move is selectable.
- For a reduced proposal, disclose the rejected items before the user reviews the valid remaining moves. Rebuild the plan, show its exact paths and required folder creations, and require new confirmation. Rejected files stay untouched. Do not auto-apply, hide failures or preserve approval from an earlier version.
- Unchanged includes omitted, uncertain, rejected and user-deselected files. Only assign a reason supported by actual evidence; "not proposed" is preferable to an invented explanation. A no-op is a valid outcome.
- Preserve scroll position and focus when changing selections within a review. Keep new responses and confirmation reachable without jumping away from the file the user is assessing.

T12 qualification must exercise these behaviors on disposable folders after their implementation, including everyday filename cases, ambiguous groups, nested paths, visible exclusions and explicit confirmation. No model evaluation may execute moves merely to score organization quality.

## Implemented T14 explanations and empty scans

Review cards include Python-derived group membership and files unchanged by the selected subset, followed by the model's clearly labelled filename-only rationale. After confirmation, the application groups only executor-confirmed successful moves by destination and separately reports stopped/not-started operations and created folders. Suggested rationale never establishes that a move happened.

Explain last result and supported explanation phrases read a bounded in-memory summary of the last proposal and actual outcome, with no worker, model call, scan, planning or approval. Unsupported or mixed post-execution wording asks the user to clarify. The summary is historical display text, not an executable context, and is cleared by root reselection. Explanations remain available when a subsequent complete scan is empty or recovery blocks new mutations.

An empty successful scan displays No files available to organize without asking Ollama or constructing an empty file-ID schema. Failed or incomplete scans remain errors. Only a new explicit organization request uses a fresh executable scan context.

A Processing panel below the conversation shows actual worker activity using fixed application-owned stage labels. It remains visible while cancellation waits for active work and stops when the work callable finishes. It does not expose a reasoning trace or claim per-operation completion.

Consolidation verification on 2026-12-03: 410 tests ran, 408 passed and two real-symlink privilege tests skipped. The earlier live-model and disposable Qt checks in docs/testing.md provide limited development evidence; they were not repeated during consolidation. Native manual usability and zero-skip release qualification remain outstanding.

## Implemented T15 review feedback

Pending review cards carry an application-owned, plain-text label: "Suggested moves — no files have been moved by this proposal." Model replies are headed "Local model (unverified suggestion; not an execution report)" even when their prose claims completion. Submitted cards instead direct the user to the application result for confirmed outcomes. Empty proposals show the unexecuted label, no Apply action and a filename list of unchanged files. Omitted or deselected filenames never acquire an invented explanation.

Rejected destination names show the known filename and file ID, exact proposed destination, specific Python reason and next action. Occupied-target feedback uses typed relative-path evidence from the existing validator; a shared occupied folder names all affected candidates. Values are inert plain text, including markup-like names and control characters shown through escaped representations. No absolute root or unrelated candidate is added to destination feedback. The complete response shape and source IDs are checked before destination attribution; malformed envelopes, unknown/duplicate IDs, invalid clarifications and failures without reliable attribution are explicitly global. Global errors retain their Python message and advise a fresh scan/request or checking local Ollama. T17 supersedes the earlier first-error behavior: independent syntax/occupied-target failures and all destination collision participants are excluded visibly. If attribution or shared safety cannot be established, the entire request remains blocked. Candidate assessment never grants execution authority.

Selecting or deselecting a move rebuilds the exact T6 plan inside the same review card and removes unneeded creations. During validation, the rows remain visible with disabled controls and an Updating selection label. When validation finishes, the row under inspection retains its screen position and its checkbox regains keyboard focus. Every edit still issues a fresh plan ID and closes and invalidates earlier confirmation. Retired widgets remain bound to their original plan IDs; late results cannot revive superseded reviews. New replies and newly opened confirmation scroll into view after layout.

Verification on 2026-12-03, including the requested visual follow-ups: 437 tests ran, 435 passed and two existing Windows symlink-permission tests skipped. Focused failures preceded implementation; fake HTTP and disposable fixtures cover false completion claims, rejection attribution, unchanged files, stale proposals/controls and confirmation invalidation. Offscreen Qt checks exercise keyboard deselection/reselection in a 34-move review, discovery of new replies/confirmation, separate labelled review surfaces, the composer's unfocused/focused border and the padded conversation boundary. No new live-model, native manual, DPI or accessibility qualification is claimed; those remain T12 work. At that T15 checkpoint nested destinations and partial acceptance were unavailable; T16/T17 below supersede those limits.

## Visual design

The interface presents an assistant conversation rather than a settings dashboard. A compact navy header visually continues the native title bar. The main canvas is warm neutral, with a centered reading width, borderless assistant replies, subtly tinted right-aligned user messages, and one composer boundary. Visible review and confirmation cards retain a single outline; their labelled sections use dividers instead of nested rounded boxes. Model suggestions remain explicitly unverified and separate from application-confirmed results.

| Element | Implementation |
| --- | --- |
| Canvas | Warm neutral `#FAFAF8`; no border around the conversation. |
| Header | Navy `#24324A`, white brand text; inactive slate matches the native caption. |
| Actions | Deep green `#176F61`; consistent 6-pixel corners, padding and type. Quiet actions use `#E8EEEA`. |
| Typography | Compact 13pt app name, a welcome-only 24pt question, 11pt body/composer and readable secondary labels. |
| Messages | Borderless assistant text; a restrained `#EDF1EE` user bubble taking about 80% of the conversation width. User text is 12pt, selectable, and measured at its actual wrapping width; the conversation scrolls instead of an inner message box. No model HTML or links. |
| Reviews | White cards with labelled explanation/actions, exact paths, selection and explicit confirmation. Color never grants approval. |
| Composer | One white surface with `#BBCBC1` border; the editor inside has no extra border. |
| Fonts | Installed Inter/Inter Variable, Segoe UI Variable Text, Segoe UI, Arial or system fallback; no downloads. |

Qt Widgets and the existing packaged stylesheet remain sufficient. `desktop.py` owns layout, settings-menu actions and review rendering; `chat_widgets.py` contains the small welcome and model-settings widgets. `theme.py` loads the stylesheet/font and applies optional native Windows caption colors. Native dragging, resizing, snap and caption controls remain intact. No frameless-window framework, new dependency or filesystem authority was added.

## Developer details

Developer details opens a nonmodal, read-only window. A request selector identifies each captured conversation request by a distinct request number, model and user-text preview. The full selectable text includes the user request, captured revision/scan identity, model, elapsed time and validation/network/application errors, including chained timeout causes. Elapsed request time includes preparation and planning as well as inference.

For each existing `/api/show` and `/api/chat` exchange, display the exact JSON body passed to the transport and whether sending completed, HTTP status, and the received raw body before JSON validation. Also show raw assistant content, including malformed JSON, and the validated move proposal when available. A clarification has no actionable proposal. A client-validated proposal is explicitly labelled as not being a T6 plan or approval; later planning failures remain visible alongside it. Diagnostics for cancelled or superseded requests keep their original identities and never reactivate cards.

All display is inert plain text. Copy copies the selected request's displayed details to the clipboard only when clicked. Clear removes all retained diagnostics without changing conversation history, cards, confirmation, approval, journals or files. It does not erase previously copied clipboard data. Closing or pressing Escape releases the panel's cached text but keeps the bounded store available for reopening. Clearing or evicting an in-flight request prevents later events from restoring its diagnostic entry.

Retention is process-local and fixed at the latest four requests, each with at most the two existing HTTP exchanges. Per-field UTF-8 display limits are 512 KiB per JSON request, 256 KiB per HTTP body or assistant content, 512 KiB per validated proposal, 4 KiB per error, 8 KiB for user request text, and 128 bytes each for model/scan labels. Clipped fields are explicitly identified. Invalid UTF-8 bytes are escaped; incomplete reads are labelled as received prefixes.

With diagnostics enabled, rejected HTTP responses, including HTTP 400 and status/header failures, receive one best-effort body read at the existing response-byte bound. The inspector displays that raw body without parsing it as a proposal or decompressing it. The original rejection remains in force even if the body resembles a valid proposal. A failed body read is shown separately without replacing the original HTTP/header error. Without diagnostics, early rejections remain fail-fast. There are no rereads, retries, additional model calls or changes to the configured request timeout. If no response bytes are available, the inspector says no body was captured.

There are no automatic disk logs, persistent diagnostic history, file-content reads or extra model calls. Diagnostics are never sent back to Ollama. Capture, formatting, initialization, display and clipboard failures are isolated from the normal workflow. The panel receives only the diagnostic store and exposes no execution, approval, retry or recovery action.

## Review cards and confirmation

Each proposal is a versioned card group rendered from the T6 plan, not from model prose or model-supplied paths. Each move card shows:

- Exact source and destination relative paths, preserving the filename.
- A selected/deselected control.
- Whether its exact destination folder already exists (from Python plan evidence, including nested folders) or will be created. Deselected rows say they will be revalidated when selected.

Show a batch summary with selected move count and all required new folders, including shared missing ancestors in parent-first order. Destinations use `/` between one to three safe Windows folder components; no filename is part of destination_folder. The top-level Trash subtree remains reserved. Excessive depth and malformed destination components exclude the affected moves with source/destination/reason/next-action feedback. An occupied shared ancestor excludes all dependent candidates visibly. Redirects, stale evidence, permission failures and unclassified shared safety failures still block the entire request. Long names must be inspectable in full without opening the file; do not rely on a truncated label for review. Render filenames and model text as inert text, never executable markup or file links. Do not expose IDs or filesystem identity metadata as normal user controls.

Deselecting a move rebuilds the T6 subset plan and removes unnecessary creation chains inside the same review card, retaining shared ancestors only while a selected move needs them. Follow-up messages can change grouping or destination folder names within the existing scope. Every revision produces a fresh plan identity and invalidates any earlier confirmation. Follow-up proposals leave old cards visible as Superseded, with their action controls disabled. Only one proposal is active.

Review and apply opens an application-controlled confirmation panel showing the current folder, exact selected moves and required folder creations. Confirm moves explicitly approves that immutable plan once and hands it to T9. Cancel returns to review without execution. Disable apply for empty, invalid, stale, superseded, already submitted or recovery-blocked plans. Immediately disable repeat submissions after confirmation.

Typed "yes", "apply", "go ahead", model approval fields, and assistant prose never mint approval. Typed text can be submitted as a conversational follow-up and supersede the current proposal; it cannot invoke confirmation. The app's confirmation controls cannot be generated by model text. Changing the selected folder or model, rescanning, revising the proposal or changing the selection closes any pending confirmation and invalidates its approval.

## Minimum conversation states

These are UI states, not a new workflow framework. The implementation identifiers are shown in parentheses. Model request status is separate, so a failed request does not hide existing results or recovery information.

| State | Conversation behavior | Backend connection and permitted transition |
| --- | --- | --- |
| Awaiting folder (`no_folder`) | Explain scope; retain an unsent request locally; highlight Choose folder in light blue. | Trusted folder picker/configuration and validators. No proposal or execution. Valid selection with no recovery blocker enters Ready. |
| Ready (`ready`) | Accept an organization request; show active folder and model. | T11 uses the complete current scan or dispatches T5 scanning on submission, using the user-authorized default or an optional explicit override. The backend still verifies the local model before sending filenames. |
| Preparing (`thinking`) | Show working/request status; allow cancellation; prevent overlapping submissions. | T5 must finish completely before T13. Capture root, scan ID and request/revision identity locally. Valid reply enters Clarifying or Reviewing; error enters Blocked. Also used while validating selection, rebuilding a subset or doing recovery I/O. |
| Clarifying (`clarification`) | Display a short model question and accept a follow-up. No apply control. | Bounded T13 conversation context. A subsequent reply may produce a fresh proposal. |
| Reviewing (`reviewable`) | Display model explanation plus Python-validated move cards; accept refinement/deselection. | T13 proposals pass T6 before cards become actionable. Refinement returns to Preparing; checkbox edits stay local. Review and apply validates a changed selection once, then opens exact confirmation. An empty subset enables no apply action. |
| Confirming (`confirming`) | Show the exact application-owned summary with Confirm moves and Cancel. | Only confirmation of the current immutable plan/root/scan issues one-use approval and starts T9. Cancel returns to review. Context or selection changes invalidate this panel. |
| Executing (`applying`) | Show applying status and Stop; disable changes to folder, model, proposal, selection and approval. | T9 uses T8 journaling/locking. There is no live per-operation progress counter; actual operation results arrive when the worker returns. Cancellation stops at supported operation boundaries; never promise rollback. |
| Finished (`finished`) | Show completed, stopped and not-started operations, including created folders. | Render T9 results, not model claims. Clear history and scan; the next request requires fresh scan context. A recovery-required result enters Blocked. |
| Blocked (`blocked`) | Explain invalid selection, failed/incomplete scan, stale plan, unavailable model, malformed response or recovery requirement. | Retry only through the relevant explicit user action. Recovery blockers disable new organization requests and execution until safely resolved; restarting chat does not clear journals. |

Cancelling inference invalidates its request identity immediately; discard late results even if the HTTP call cannot yet be interrupted. Keep the single worker busy until it finishes rather than starting another inference concurrently. Changing folder or starting a new scan invalidates all earlier in-flight responses and actionable cards. A late result must not replace a newer review or reuse recurring file IDs from another scan.

Inspect / rescan clears the previous scan, conversation context and review, checks recovery, then scans only if recovery permits it. Replacement folder/scan work waits for an occupied worker rather than starting another worker.

Closing during execution requests a safe stop and waits for the current operation/outcome handling when possible. Abrupt closure relies on journal inspection at restart; neither close nor restart grants permission to resume automatically.

## Conversation boundaries and task responsibilities

### T13: a small conversation extension

Retain the existing local-only HTTP client, strict proposal parsing, bounded transport, model checks and no-tool policy. Extend it to receive the user's organization request and bounded follow-up context separately from the filename manifest. Filenames and conversation text are untrusted data; neither can override safety policy or supply approval/root/scan identities.

The implemented T13 interface uses a strictly validated conversational response envelope with a response kind (clarification or proposal), bounded plain-text message, and the existing moves list. Clarification replies must have no moves. Proposal moves retain exactly `file_id` and `destination_folder`; pass them through the existing move parser. Reject unknown fields and malformed types. Model prose may explain or ask questions, but never supplies executable actions. T11 determines actual empty/invalid/error/result states.

Context stays in memory for the current folder/scan. The implemented bounds are 2,000 characters per user message, 4,000 per assistant message, eight user/assistant exchanges and a 16 KiB serialized conversation budget in addition to existing manifest/request bounds. T11 also rejects a completed exchange that would exceed its retained-history budget. When context is full, the app asks the user to rescan and restate all current preferences; earlier constraints are never silently dropped. There is no persistent chat storage, embedding store, external memory, model-controlled summary or autonomous loop.

Send only bounded organization text, validated prior proposal data and the existing inference manifest to local Ollama. Do not automatically include the selected absolute path, safety observations, configuration, journals or execution logs in conversation context. Do not solicit file contents or attachments. A folder change clears inference context; older messages may remain visible as inactive history. After execution, begin fresh scan context; old file IDs are not portable.

### T6: preserve the planner

T6 remains the source of reviewable operations. T11 assesses original candidates, then passes the complete retained proposal and trusted request/scan binding into the existing strict builder. Follow-up amendments are normalized by Python against the current accepted/selected draft into a complete replacement proposal for T6; they are never executable incremental commands. T6 validates the entire retained proposal and derives required folders before selection. Prose is never parsed into operations.

No planner redesign is required. Preserve immutable plans, identity/metadata checks, collision checks and deselection behavior. Plan IDs and observations remain local.

### T11: implemented desktop workflow

The Qt interface retains one public controller facade with workflows in ui/controllers/ and one background worker. T11 owns the conversation display, bounded session context, active request/revision identity, cards, subset selection, confirmation and invalidation. A `QTimer` polls queued worker completions on the GUI thread; widgets are never updated by the worker. Closing while work is active ignores the initial window-close event, requests cancellation and continues polling until the outcome is handled, without joining the worker on the GUI thread. Only one proposal is active, and repeat apply requests are rejected. The `file_assistant/ui/` package separates controller, desktop rendering, backend adapters, worker, text formatting and theme; see [UI package boundaries](./ARCHITECTURE.md#ui-package-boundaries).

Call T13 only for proposals/clarifications; T6 for plans; T9 only after explicit application-controlled confirmation. Show execution and recovery reports as application messages, clearly separate from model suggestions. Scope/refusal messages and empty/error explanations can be deterministic app text; no extra model call is needed for status reporting.

### T8/T9 and T12: retain existing responsibilities

Journaling, locking, no-overwrite execution and recovery remain unchanged by this presentation choice. The cancellation lifecycle fix in commit 99b27ee was reviewed on 2026-11-22. Known unsubmitted operations can become not_executed while retaining records; uncertain attempts still require explicit recovery acknowledgement. T11 must show the exact recovery findings and collect a separate app-controlled confirmation before calling resolve_recovery. Acknowledgement preserves historical uncertainty and permits a new reviewed plan; it never retries or resumes the old batch. Chat text cannot acknowledge recovery or clear journals.

In the implemented UI, Inspect / rescan refreshes recovery findings. Review recovery evidence opens a separate panel showing historical roots, operation paths, conclusions and observations. Only Confirm acknowledgement submits the captured evidence for backend revalidation. Changed findings, corrupt journals or unsafe/inaccessible state stay blocked. Recovery review can include journals for previously selected roots in the same trusted app-state directory; those roots are displayed explicitly. Configuration and recovery may write app-owned state before move confirmation; they do not authorize managed-file changes.

T12 still verifies the complete disposable-folder workflow and documents local setup. It should exercise conversation refinement and explicit confirmation as part of that workflow.

## Acceptance criteria and verification

- A user can request organization and refine a proposal through chat without editing JSON.
- A clarification or invalid response changes no managed files and enables no apply action.
- Move cards exactly reflect T6 output, including preserved names and necessary new folders.
- Deselecting or refining supersedes the old plan and invalidates confirmation; late responses cannot restore it.
- Typing approval-like text or receiving approval-like model text never executes operations.
- Only the app-owned confirmation for the current exact plan calls T9 once.
- No scan, chat request, clarification or review creates destination folders or moves files.
- Folder/model status stays accessible; root selection remains a trusted picker action.
- Inference and execution keep the UI responsive; cancellation/results reflect actual backend limits.
- Conversation remains bounded and local, with no content reads, tools or expanded file operations.
- Tests use fake T13 replies and disposable fixtures; one manual local-model conversation/refinement smoke test verifies the final wiring.

Current verification on 2026-11-23:

- The full suite after Developer details ran 335 tests: 333 passed and two existing real-symlink tests skipped for Windows creation permissions. At that checkpoint UI coverage was in `tests/test_ui.py`, `tests/test_ui_qt.py` and `tests/test_ui_theme.py`; T14 later split these into `tests/test_ui*.py` modules. Capture/retention coverage is in `tests/test_diagnostics.py`.
- Automated controller and disposable-folder service integration cover clarification/refinement, subset rebuilding, exact approval, delayed replies, cancellation with partial effects, recovery blocking/acknowledgement, file preservation and close handling. Model services/transport are faked in these tests.
- Sixteen offscreen Qt widget tests exercise actual controls, plain model/Unicode path text, Enter/Shift+Enter behavior, exact confirmation, subset rebuilding, superseded controls, GUI-thread result delivery, minimum-size confirmation visibility, recovery and close handling. They include real disposable-folder service execution with fake model transport; the GUI tests use the offscreen platform without opening desktop windows.
- Scripted native Windows Qt smoke used fake model transport and real services on disposable fixtures. It exercised clarification/refinement, visible controls, exact confirmation/cancel, execution, file preservation, separate recovery acknowledgement, clean close and the real `python -m file_assistant` module entry point. Initial and confirmation screenshots were visually inspected. A temporary wheel build verified inclusion of `theme.qss` and the runtime dependency metadata. These are not a manual live-model conversation or a full installed-release qualification.
- Developer details adds 16 capture/retention tests and 11 offscreen widget tests for success, malformed outer/assistant JSON, invalid UTF-8, timeout/incomplete-read errors, clipping, eviction, Clear during a worker request, immutable observations, distinct/stale request identities and failure isolation. Panel actions make no HTTP/disk calls and preserve approval enforcement. A separate native Qt smoke with fake HTTP connections verified raw rejected data, read-only rendering, Copy/Clear and ordinary app confirmation on disposable files; its panel screenshot was visually inspected. Clipboard access was mocked during the smoke.
- At that checkpoint, live Ollama desktop conversation/refinement was unverified; T14 later added the disposable live-model Qt cycle documented in docs/testing.md. Broader model reliability, full keyboard/screen-reader accessibility, long-path visual stress and a DPI/window-size matrix remain unverified. The T13 live-model smoke checks the backend only. The pre-migration Tkinter checkpoint passed 296 tests (two existing skips); its results do not replace Qt checks. T12 installation/deployment qualification remains separate.

## Impact on the existing plan

T11 wires the completed T13 conversation contract, T6 planning and T8/T9 execution/recovery. The user requested Qt after the UI package split and visual refresh, explicitly replacing the original Tkinter/standard-library-only UI choice. PySide6 is the added UI dependency; the controller, worker, services and backend safety boundaries are unchanged. No file-management capability was added. T15 review feedback and T16 bounded nested destinations are implemented on consolidated main `0ebe987` including cleanup. T17 candidate exclusions are now implemented; broader deployment qualification under T12 remains future work when assigned. The safety contract remains authoritative.


## T16 verification and manual checklist

T16 uses fake model responses and disposable filesystem fixtures. Automated checks cover full nested destinations/new-folder previews, reused nested-directory labels, subset pruning, fresh exact-plan confirmation, rejection feedback, real Windows execution, cancellation, journal failures and restart inspection. T15 scroll/focus/stale-control tests and T14 empty-scan, explanation and diagnostics tests remain in the full suite. Real nested junction cases pass; real-symlink creation remains blocked by Windows permissions. No new live-model, native manual/DPI/accessibility or installed-release qualification is claimed.

Manual checks (pending, use only a disposable folder with disposable files):

1. Add two top-level files and an existing `Projects/Samurai` folder. Request `Projects/Samurai/Sources` and `Projects/Samurai/Exports`. Inspect full destinations and every required new folder; verify nothing has been created during review.
2. Open confirmation, cancel it, then deselect a move. Verify the selection changes immediately and the review stays in position. Click Review and apply: its unused branch must be absent from the newly validated confirmation. Confirm and check preserved names/bytes only in the selected destination.
3. With fresh disposable files, request four folder levels, traversal or a destination under an existing file. Verify affected candidates are visibly rejected with useful feedback, rejected files stay unchanged, and any independent remaining plan still requires fresh confirmation.
4. On another disposable batch, use Stop during execution. Check the actual completed/untouched items and retained created folders; restart and inspect any unfinished evidence. Never expect automatic cleanup, rollback, retry or resume.


## T17 manual disposable-folder checklist

1. Request one valid nested move and one invalid destination. Verify the review
   shows the rejected filename, exact destination and reason; only the valid move
   has a checkbox. No folders or moves occur before confirmation.
2. Deselect/reselect the valid move. Rejection evidence must remain visible,
   scroll/focus stable, and the earlier confirmation invalid. Confirm the new plan:
   only the selected valid file moves; rejected/omitted files remain untouched.
3. Try a shared file-as-folder conflict and a case-insensitive file/folder conflict.
   All dependent/colliding candidates must be excluded together, with no silent winner.
4. Try an all-invalid reply: no Apply action. Try malformed/unknown/duplicate IDs,
   stale source evidence or a redirected ancestor: the whole request must block.
5. Open Developer details: original model content and structurally parsed candidates
   may include rejected destinations; the label must say they are not an approved
   plan. The active review/confirmation contains only the strictly planned remainder.

T17 automated verification (2026-12-03): 488 tests ran, 485 passed and three Windows real-symlink tests skipped for creation permissions. Fake HTTP, offscreen Qt and disposable execution were used; no live-model or native manual qualification is claimed. The checklist above and zero-skip link qualification remain T12 release checks.


## T18: Protected folders

The secondary **Settings > Protected folders** action opens the protection dialog. Its dialog explains mandatory Windows/application protection and hidden/system exclusions. Users can Add folder, Remove selected, Save protections or Cancel. Only user exclusions appear in the editable list; removing one never disables automatic system protection. Missing configured folders stay listed/protected.

Saving clears the active folder, scan, AI context, pending review and confirmation. The conversation asks the user to choose a folder again. Earlier cards are superseded; previous display/diagnostic evidence stays local. Controls are unavailable during inference/execution. A failed save leaves old reviews retired and shows the error. A corrupt existing policy blocks work instead of silently resetting protection. Recovery inspection may report protected historical locations as uncertain; it never retries their operations.

Manual check (pending, disposable fixtures only):

1. Create a disposable root with a top-level file and a Private subfolder containing another disposable file. Add Private in Protected folders, save, reselect the root and scan. Private must be absent from the model manifest and destination suggestions derived from that scan.
2. Obtain a review, open confirmation, then add an exclusion. The old confirmation must disappear and the old card must be superseded. Reselect/rescan before obtaining another review.
3. Restart the application and reopen Protected folders: exclusions persist. Cancel an edit: no settings or review change. Remove a user exclusion and save: a fresh folder selection/scan is required.
4. On disposable entries only, set Windows Hidden/System attributes; scanning omits them. An entry made hidden after review must block execution. Never use actual Windows/program files for mutation testing.

Automated coverage uses offscreen Qt, real Windows attributes, disposable backend execution and fake model services. Native layout/DPI/accessibility qualification remains part of T12.


## Windows title-bar styling

The main window uses a muted navy native caption (#24324A), white title text,
and a softer slate caption (#45546B) when inactive. Standard Windows icon,
window controls, dragging, resizing and snap behavior remain native. High
contrast uses system caption colors; unavailable native styling falls back
without blocking the application.

Verification (2026-12-04): six theme tests and 52 offscreen Qt regression tests
passed. A real Windows app window accepted both DWM color-setting calls. No
folder was selected or file operation performed. Native visual/high-contrast
manual qualification remains separate from this API smoke check.


## Chat-first visual refresh verification (2026-12-04)

Full suite: 525 tests, 522 passed, three existing Windows symlink-permission
skips. New tests were written first for welcome/settings visibility, draft-only
starter prompts, model-setting cancellation/invalidation, settings without
execution controls and small-window composer access. Existing safety, review,
keyboard, scrolling, recovery and diagnostic tests remain in the suite;
old border/color assertions were updated to the requested presentation.

Native Windows rendering was inspected at 1080x850 and 820x650 using disposable
fixtures, including the welcome screen and exact move confirmation. No moves
were executed by these visual checks. Full DPI/accessibility, live-model and
release qualification remain T12 work. `git diff --check` passed.


Sent-message sizing follow-up (2026-12-04): replaced the narrow, estimated-height
user editor with a wider plain-text bubble using height-for-width measurement.
Long words and multiline requests wrap without clipping; review-row anchoring
and keyboard focus remain stable. Tests were added first; all 138 UI tests pass.
Native Windows checks verified the reported message at normal and small sizes.

Settings > Rescan folder refreshes names and safety metadata after outside file
changes. It clears the old scan, inference context and pending review, checks
recovery, and captures a fresh scan. It does not read user-file contents, contact
Ollama or move files. Earlier messages remain visible as history, but are not
reused as the new inference context.


## Automatic refresh and session chat log (2026-12-04)

Hover over Settings > Rescan folder for an explanation. This manual action clears
AI context and pending review, checks recovery and refreshes filenames without
moving files or contacting Ollama. Every AI request already gets a fresh scan;
unchanged evidence preserves follow-up context, while changed files start fresh
context so old file IDs cannot silently refer to different files. Recovery or
scan failures block inference. Every resulting plan belongs to its new scan.

Changing to another validated folder archives the previous visible conversation
as plain text and shows the welcome screen for the new folder. Old cards, results,
confirmation and drafts cannot carry over. Late worker replies remain rejected.
Settings > Session chat log displays archived messages and review summaries with
no restore/apply controls. It never feeds transcripts back to Ollama.

The archive keeps at most 10 conversations with up to 64 KiB of recent UTF-8 text
each; truncation is labelled. It is stored only in process memory, not in a log
file. Closing the app clears both the archive and viewer, including when a worker
must finish before shutdown. A new launch has no old chats. Durable filesystem
recovery journals are separate and are retained as required by the safety contract.


## Scan failure explanations (2026-12-05)

Automatic request scans and Settings > Rescan folder show the scanner's recorded
path and reason when a scan is incomplete, including cancellation and entry/size
limits. Show up to ten recorded errors and explicitly count additional omitted
errors. These are plain display text, never instructions or executable paths.
An incomplete scan still blocks model contact and planning and retires earlier
approval. Advise selecting a smaller folder or resolving the listed issue before
rescanning; do not suggest changing model settings or destination depth for this
failure. Developer details preserve the same scan reason and explain that HTTP
is the application's communication with local Ollama.


## Linked folders inside Documents (2026-12-05)

A successful scan may exclude symbolic links/junctions while organizing ordinary
files directly in the selected folder. Both automatic requests and manual rescans
show a notice such as: "Skipped 3 linked entries: 'My Music', 'My Pictures',
'My Videos'. These links were not followed or changed." Show up to ten names and
a count for additional exclusions. Explain that users should select the actual
Music/Pictures/Videos folder separately to organize its direct files.

Do not present these exclusions as an incomplete scan. Do not automatically follow
links, switch folders or offer to remove them. This is based on filesystem
metadata: an ordinary folder named My Music remains an eligible destination.
Unknown reparse objects and genuine access/validation failures still show the
blocking scan-error message. Every proposed move still requires review and
explicit confirmation.

Manual check: use a disposable folder with ordinary files and a junction to a
second disposable folder. Rescan and request a proposal: the notice should appear,
the linked name should not be offered as a destination, and ordinary files should
remain reviewable. After approving ordinary moves, both the link and its target
contents must remain unchanged. Selecting the junction itself must be rejected.


## Optional folder context (revised 2026-12-06)

Keep the welcome explanation short: "Tell me about your files and how you want
them grouped." State that filenames are used, contents are never read and every
move requires review. The input has its own simple placeholder: "How would you
like to organize this folder?".

The detailed examples live in the clickable "Organize by theme or subject"
starter alongside the existing suggestions. It fills an editable draft about
game documents by theme, finances by year, and lecture notes/annotations by
subject (maths or physics), leaving uncertain files unchanged. Users should edit
the example to fit their own files. Clicking it sends nothing; only Send submits
the draft through the existing bounded request/history path. Context remains
optional, with no new content access or execution authority.


## Immediate checkbox selection (2026-12-06)

Checking/unchecking proposed moves changes a local draft immediately. It makes no
Ollama request, scan or planner call and does not show a busy state. Old confirmation
is retired immediately. Show the selected count and label it as pending validation;
retain the earlier explanation under Original suggestion, not as the exact edited
plan. All checkboxes remain editable, including after deselecting everything.
An empty selection disables Review and apply.

Review and apply validates the final changed selection once on the worker, using
the unchanged strict planner and captured scan. It then displays the exact new
plan, including only required folders, for the separate Confirm moves action.
Validation failure, cancellation or superseded context cannot open confirmation.
Checkboxes from an earlier UI rendering cannot edit the current draft. Keyboard
focus/scroll position stay with the edited row; the new confirmation scrolls into
view. The session chat log labels any unvalidated selection separately from the
last validated proposal. No model or filesystem safety rules change.


## Grouped move review (2026-12-06)

Why these changes? is a full-width clickable disclosure, collapsed by default.
It shows only the full AI-generated rationale as selectable plain text; generated
unchanged-file lists and section prefixes are omitted from this surface. Exact
confirmation and read-only result summaries retain their existing content.

Replace the repeated action list with selected-file and destination-group counts.
Group files by their full destination folder path (case-insensitive grouping with
validated spelling). Each group has a folder icon, wrapping exact path, New or
Existing label, selected/total count, tri-state parent checkbox and expansion
chevron. Groups start collapsed. Partial selection -> all on parent activation;
all -> none. Individual compact rows show a subtle file icon and exact filename, with circular selection indicators on the right. The whole row is clickable; excluded filenames are muted but remain selectable. Group and
explanation expansion persist across selection edits. Empty selection disables
Review and apply; rejected moves remain separately visible and unselectable.

Selection remains local; Review and apply validates the selected subset and opens
the unchanged exact confirmation. No AI, filesystem, policy or backend changes.
Keyboard focus and scroll anchoring are preserved for both individual/group edits.
Expanded content wraps within the conversation without its own scrollbars.


### Rounded folder cards and file rows (2026-12-06)

Destination groups use compact rounded cards with a lightly contrasting header.
The selected/total count and New/Existing label sit beneath the exact folder path.
Each header provides Include all or Exclude all, the group selection indicator
(including partial state), and an independent expansion chevron. Bulk actions
work while collapsed without expanding the group. Groups start collapsed and
retain expansion during edits. File rows have subtle generic file icons, wrapping
plain filenames and right-aligned green circular indicators. Clicking anywhere
in a row or pressing Space toggles its selection. Muted excluded rows remain
interactive; disabled historical/busy controls remain disabled. No associated
application or user-file thumbnail/icon extraction is used.

The controller, local selection timing, validation and explicit exact-plan
confirmation are unchanged. Only the conversation scrolls; file rows and headers
introduce no nested scrolling surfaces.


### Bundled outline review icons (2026-12-06)

Move Review uses local Lucide SVGs: muted category icons for images, videos,
PDFs, documents, archives, audio, scripts and spreadsheets, with a generic file
fallback. Category selection uses only a case-insensitive filename extension.
Unknown/no-extension names remain generic; icons do not assert file contents.
Excluded file icons are further muted. Folder icons use green outlines and switch
to folder-open when expanded. Disclosure chevrons are 22 px; folder dropdown
buttons have a 32 x 32 px hit target. Full-width explanation disclosure remains
clickable. Generic user-file thumbnails or associated applications are not used.

Assets and complete Lucide/Feather licence notices live under
`file_assistant/ui/assets/lucide/`, with pinned upstream provenance in NOTICE.md.
`ui/icons.py` loads only fixed bundled resource names, renders transparent SVGs
at multiple DPI scales using existing QtSvg support, and caches icons in memory.
Package data includes every SVG and licence/notice. No runtime network requests,
extra dependencies or changes to selection/validation/confirmation are introduced.


## JSON retry and concise Developer details (2026-12-06)

Malformed assistant JSON is discarded and may trigger one fresh local generation.
A second malformed reply shows a clear error stating that the automatic retry was
used and no proposal was accepted. No partial proposal or repair reaches review.
Developer details labels the retry, its parsing reason and first rejected content;
normal validation and exact confirmation are still required for a valid reply.

Default diagnostics show relevant model metadata, attempt status, errors, rejected
content and the latest assistant text, with a count of parsed candidates. Do not
repeat full request/history/schema and chat envelope in the compact view. "Show
full HTTP payloads" reveals the captured request/response JSON and parsed proposal.
Apache terms originate in Ollama's /api/show licence metadata; they are not useful
in the default debugging summary. Full capture remains available and licence data
is never removed from the model installation. Copy copies the displayed mode.


### Stable destination disclosure layout (2026-12-06)

Expanding/collapsing a destination changes only that group's existing body and
icons. The clicked header stays at its current viewport position while later
folders move naturally. No controller notification, card/conversation rebuild,
selection change or model/backend request occurs. Expansion state stays local.
New-reply/confirmation scrolling is a one-shot action, not a standing instruction
for every scrollbar-range change. A temporary header anchor spans Qt's deferred
layout/body-resize passes and is released once geometry settles. A new controller
render supersedes that local anchor. Reserve the existing narrow scrollbar gutter
and fix group vertical size to content so widths, padding and alignment stay stable.
At a scroll-range boundary Qt may clamp to the available range; no artificial
blank conversation area is added to preserve an impossible offset.


## Reset chat and folder-change deletion (2026-12-06)

This supersedes earlier temporary conversation-archive behavior. Reset chat is a
visible secondary button beside Choose/Change folder. It deletes the current
conversation, draft, reviews, pending confirmation, model history, temporary chat
log and diagnostic captures, while keeping the selected folder and model. The
welcome screen returns. A fresh request performs normal recovery/scan validation.

Selecting a different validated folder deletes the previous chat in the same way;
it is not archived and Session chat log is no longer offered in Settings. Cancelled
or invalid folder selections and reselecting the same canonical folder preserve
the conversation. Reset invalidates in-flight results and queued inference cannot
recreate old captures. The occupied worker may still finish before new work starts.
Reset is disabled during file execution/closing and preserves all recovery blockers,
acknowledgement requirements, protection settings and durable journals. Resetting
chat does not undo moves or delete user files.


## Conversational suggestion presentation (2026-12-06)

Assistant summaries and their Suggested organization cards share one conversation
surface, removing the separate long model message and its extra vertical gap.
Display Assistant as the speaker. Generate a short one/two-sentence summary from
validated move operations and distinct final destination paths; do not copy file
or folder totals from model prose. Folder counts refer to destinations containing
moves, not every intermediate directory in a creation chain. Local draft counts
remain identified separately until revalidated.

The full AI rationale appears only in the collapsed Why these changes? disclosure,
rendered as plain selectable text. No generated unchanged-file list, explanation
prefix or per-file essay is repeated above it. The model instruction requests one
or two short sentences about the main groups, with no lengthy per-file descriptions;
long replies still remain inspectable inside the disclosure and debug capture.
Empty/all-rejected proposals use the same presentation without creating a plan or
enabling Apply; rejection details remain visible and lifecycle state stays ready.
Clarification questions remain visible as Assistant messages.

Show a discreet No changes applied yet on current suggestions. Replaced suggestions
say they are no longer active; submitted suggestions refer to actual application
results. Internal states/plan/scan IDs are shown in Developer details as current
session review evidence, separate from the selected request capture. The existing
exact confirmation screen, controls, stale-plan restrictions and safety rules are
unchanged. Internal history, original rationale, executor explanations and debug
payloads remain available without being duplicated in the main proposal display.


## Per-attempt inference diagnostics (2026-12-06)

The existing read-only inspector captures all current/retained requests, including
rejections, before response validation. Each HTTP exchange shows its own result,
HTTP status/duration and validation check/rejection origin. Each chat attempt also
shows observed inference options/model, request/context/manifest byte sizes,
generation limit, thinking configuration, reported token usage/completion reason,
raw assistant content and bounded exception traceback. Requests that fail before
HTTP show their application error/traceback with HTTP fields unavailable.

Keep the concise view and existing Show full HTTP payloads toggle: it displays the
exact sent/attempted JSON and captured raw response (within existing byte caps),
including rejected responses. Never reread HTTP bodies or user files for telemetry.
Record missing server fields as not reported/null; a missing num_ctx is the
model/server default, not an estimated context window. Byte sizes are not token
counts; Ollama prompt_eval_count/eval_count are separately labelled server evidence.
Keep retry outcomes separate. These are observed values, never validation authority.

Tracebacks are formatted strings without frame locals. Per-error/check/trace text
is capped at 4 KiB; existing 512 KiB request/256 KiB response limits and four-request,
up-to-four-exchanges-per-request retention remain. Mark every clipped field and
incomplete body. Clear/eviction, chat reset/folder change and app exit discard data;
only manual Copy uses the clipboard. No automatic diagnostic persistence, new
requests, prompt/parameter changes or relaxed validation are introduced.


Context-limit feedback (2026-12-07): if Ollama reports done_reason=length, explain
that the model ran out of space before finishing, no proposal was accepted and
no files were moved by this request. Suggest a shorter conversation (Reset chat
and restate preferences) or a smaller folder; keep detailed limits in Developer
details. Do not suggest rescanning as a remedy for a model token limit. Never
accept partial JSON or retry a length-limited response automatically.


## Conversational refinement revision (2026-12-07)

Send the current accepted/selected draft separately as current_proposal, alongside
bounded history and the filename manifest. Fresh-scan comparison must establish
that IDs still refer to the same files, and strict planning must revalidate that
draft before inference. Rejected candidates and unchecked moves are not part of
this baseline. Changed scan context omits both the old draft and old history.
The existing 16 KiB conversation budget includes current_proposal; do not silently
truncate any draft or prior preference to make it fit.

With a draft, the wire reply adds mode and excluded_file_ids. modify lists only
changed/new destinations and explicit cancellations; Python preserves unmentioned
moves exactly. replace supplies an entirely new plan; reset supplies no moves.
The prompt permits replace/reset only for explicit whole-plan requests and asks
for clarification if scope is ambiguous. Keeping a proposed move unchanged does
not mean cancelling it. Mode/ID interpretation remains a model suggestion, so the
complete normalized proposal still requires review, T17/T6 validation and explicit
application-controlled confirmation. Prose never changes files or grants approval.

Starting a follow-up immediately retires the old plan and confirmation. Its card
becomes a read-only Previous draft. A failed request retains its selected draft
and history; the old Apply/confirmation controls remain disabled. Send another
follow-up (for example, keep the previous proposal) to obtain fresh validation
and a new review. A clarification also retains the draft without reviving approval.
A successful proposal supersedes it, including an explicit empty replacement.
Reset chat, folder/model/policy changes and rescanning invalidate that context;
late requests cannot restore it. Existing four-request bounded diagnostics retain
the exact draft-bearing request, raw reply and normalized proposal, including each
failed retry, through Show full HTTP payloads. Nothing is automatically persisted.


Refinement qualification (2026-12-11): the final live local-model check passed a
single destination edit, an exclusion, full replacement and reset. Replace mode
may explicitly list other known files as excluded, provided none is also moved;
only its complete new move list reaches planning. The model still proposes scope,
so users must review the resulting complete card. See docs/testing.md for exact
results, rejected approaches and the limits of this synthetic qualification.
