# T12 readiness review and first test-release plan

Reviewed 2026-12-13 against local main `f709f5f`.

## Decision

Deliver the private tester build as a Windows x64 portable ZIP. Testers extract the whole folder and open Local File Assistant.exe. The app-only ZIP needs a separate Ollama installation and local model. The source-install checks below apply to developers. The remaining tester qualification is a native run on another Windows environment without Python installed.

To rebuild on Windows x64 with Python 3.15.2, run from the project root using a build environment:

```powershell
python -m venv build/portable-env
.\build\portable-env\Scripts\python.exe -m pip install PyInstaller==6.22.3 PySide6-Essentials==6.12.0
.\build\portable-env\Scripts\python.exe tools/build_portable.py
```

The build regenerates the application folder and ZIP under dist. Share the ZIP as a unit.

## Full ZIP for private testing

Run `.\build\portable-env\Scripts\python.exe tools/build_portable.py --full` on the build PC with Ollama, `qwen3.5:4b` and `qwen3.5:9b` installed. This writes `dist/Local-File-Assistant-Full-Windows-x64-4B-9B-test.zip`. The ZIP is 12.30 GB and extracts to 13.59 GB. Allow 30 GB free before downloading and extracting it.

Extract the entire ZIP into a local folder on your Windows computer, such as Downloads. Open `Local File Assistant.exe` and keep the `_internal` folder beside it. Use copies of files for testing.

### Second PC retest

1. Start the new executable from a fresh extraction using a normal Windows account. The old 9B-only ZIP does not contain these fixes.
2. Before sending, open **Settings > Local model**, choose **Lightweight (4B)** and click **Change model**. This changes the current session only.
3. Choose a small folder of test copies. Ask for a specific file in a named folder. Check the proposed folder path carefully and stop at review.
4. In **Settings > Developer details**, check the model, available memory estimate, 4,096-token context and HTTP status. A memory error should give local guidance without moving files or changing the model.
5. Close the app. If 4B worked, optionally repeat with **High quality (9B)** on a PC with enough memory. A failure at 9B may still require 4B.

See [memory measurements and smoke tests](./testing.md#packaged-ollama-memory-compatibility-2026-12-14). The development PC passed startup and shutdown checks. Retesting on the affected PC remains open.

## Evidence and gaps

| Check | Evidence | Status |
| --- | --- | --- |
| Integrated code | main f709f5f, clean at review start; three commits ahead of origin/main | Local baseline; not published |
| Regression suite | Last final run: 619 tests, 616 passed, three real-symlink permission skips | Development pass; not a release pass |
| Strict Windows qualification | Developer ran the supplied command and reported OK, exit code 0 on 2026-12-13; the runner rejects failures/skips | PASSED, developer-reported; earlier agent preflight privilege block resolved for this run |
| Conversational refinements | Four synthetic local-model checks passed; developer reports manual checklist works | Useful evidence; not fresh-install qualification |
| Python | 3.15.2, 64-bit; Windows build 26300 | Observed reference runtime |
| Qt dependencies | PySide6-Essentials 6.12.0, shiboken6 6.12.0; pip check passes | Consistent current environment |
| Ollama/model | Ollama 0.40.22; qwen3.5:9b, installed ID prefix 56671c2ab938 | Reference setup; fresh-machine setup pending |
| App resources | theme.qss, folder SVG and Lucide licence/notice present in checkout; package-data patterns exist | Installed distribution not yet verified |
| Minimum Python promise | pyproject.toml and README say >=3.12; current final suite was run on 3.15.2 | Python 3.12 qualification pending |
| Tester instructions | README currently combines editable developer install, tests and launch; model setup instructions are missing | Update required |
| Clean installation | No final-version normal package installation and outside-checkout launch recorded | Pending |
| Recovery/support guidance | Runtime records exist; concise tester troubleshooting and state-retention guidance are missing | Documentation pending |

Setuptools is absent from the current runtime, which is not an application defect:
it is declared as a build-only dependency. A clean pip installation must verify
that build isolation obtains it correctly. The local py launcher could not be
accessed during this review; that does not prove any other Python version is absent.
Use an explicit interpreter path when recording qualification runs.

The observed Qt package accepts Python >=3.10,<3.16; its compatibility metadata does
not substitute for testing this app on the declared minimum. Choose one recorded
release runtime. Either qualify the existing 3.12 minimum too, or explicitly revise
the support promise based on evidence; do not silently claim all versions work.

## Ordered work and acceptance

### 1. Complete the real Windows safety gate

Status: completed for main f709f5f by developer report (OK, exit 0). The full
console output and exact test count were not supplied; no independent rerun is
claimed. The strict runner requires actual tests and zero failures/skips.

Owner: developer with a Windows session permitted to create symlinks.
Files: no implementation changes; append results to docs/testing.md.

From the repository root in an Administrator PowerShell (or another suitably
privileged test environment), use the same interpreter as the development run:

```powershell
& 'C:\Users\Fathan\AppData\Local\Python\pythoncore-3.15-64\python.exe' tools/qualify_windows.py
```

Acceptance: runner exits 0, current full suite runs with zero failures and zero
skips. Record commit, Python version/architecture, Windows build, filesystem and
counts. Use the existing disposable fixture runner; do not grant the desktop app
administrator privileges or operate on personal files to qualify it. This review's
process elevation did not supply the Windows symlink privilege. No security setting
was altered. Repeat this gate for the final candidate if executable code changes.

### 2. Write the tester setup and troubleshooting guide

Owner: one implementation agent, with developer review.
Files: README.md, docs/deployment.md, docs/testing.md; pyproject.toml only if the
verified support/version metadata needs correction.
Dependency: fixed candidate scope; step 1 is complete for the current implementation.

Separate tester installation from developer editable-install/test commands.
Document a fresh virtual environment, ordinary `pip install .` from the fixed
source snapshot, and `python -m file_assistant`. Use the recorded runtime versions
for the first candidate; keep a small tested dependency constraints file if needed
for repeatability, rather than adding a dependency-management service.

Document explicit user installation/startup of Ollama and download of the chosen
local qwen3.5:9b model. Check current official instructions when writing those steps.
State that installation/model download needs connectivity, while filename requests
remain local; never add sign-in, cloud fallback or automatic model downloads.
Explain selecting a disposable folder, review/confirmation, Reset chat, protected
folders, model unavailable/timeout errors and read-only Developer details.

Describe application state under %LOCALAPPDATA%/FileAssistant. Chat diagnostics are
memory-only; configuration and recovery journals are durable. Removing an install
or resetting chat must not be presented as undoing moves or clearing unresolved
recovery. Explain how to report a problem without automatically uploading filenames
or diagnostics. Acceptance: a tester can follow the guide without IDE knowledge.

### 3. Verify a clean installation and actual desktop launch

Owner: implementation agent for an isolated venv check; developer/tester for a
separate Windows account, machine or disposable Windows test environment.
Files: docs/testing.md; deployment helpers only if separately justified/assigned.
Dependencies: steps 1-2 before declaring release readiness.

Install the candidate normally, not editable, in a fresh venv. Launch outside the
checkout and verify file_assistant imports from that venv, not the repository.
Confirm stylesheet, SVG icons, Qt platform support and required bundled notices are
present. Run the app as an ordinary user. A venv on the development machine is a
useful first check but does not replace testing without existing developer setup
or application state. No broad OS/model matrix is needed.

Acceptance on copied/disposable files: select -> scan -> propose -> refine -> review
-> cancel/confirm -> inspect the actual result. Check selection preservation, one
file exclusion, full replacement/reset, failed-follow-up draft retention, missing
Ollama/model, cancellation, protected-folder rejection, destination conflicts,
restart and recovery reporting. Confirm files remain unchanged before approval.
Use existing automated fault-injection tests for interrupted execution; do not
simulate crashes against personal files. Record native display scaling/long-name
usability and any deviations from the guide.

### 4. Freeze and hand off the private candidate

Owner: developer, after review of the evidence.
Files: README.md, TASKS.md, docs/testing.md and release metadata if necessary.
Dependencies: all gates above pass for the actual candidate, not an earlier version.

Record the exact commit, runtime/model versions, completed smoke checklist and
known limitations. Share only the intended source snapshot and guide; exclude
.test-tmp, .venv, diagnostics, configuration, journals and local models. Publish/push
only when instructed; current local main has not yet been pushed. Mark T12 complete
only after the zero-skip gate and clean-install/manual evidence exist.

## Delegation

Use one agent for the setup documentation and clean-venv work: these tasks touch the
same files and do not benefit from parallel writers. The developer can independently
run the privileged qualification command and provide its result. A second agent is
optional for a bounded read-only review of the final diff, not a second installer
implementation. Brief it with this checklist, SAFETY_CONTRACT.md, current commit
and test results; there is no need to replay the project's entire history.
