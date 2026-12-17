# Local File Assistant

Local File Assistant helps you organize a Windows folder through chat. Choose a folder and tell the assistant how you want it arranged. For example, ask it to keep lecture notes together by subject or group artwork from the same game project.

The assistant runs on your computer and uses filenames and your description. Your file contents stay unread. You can change a suggestion, leave files where they are, or discard the plan. Files move only after you review the list and click **Confirm moves**.

This version is being tested. Try it with copies of files. See the [release checklist](./docs/deployment.md) for testing progress and the [development history](./docs/testing.md#problems-encountered-and-what-changed) for past issues and fixes.

## Try the Windows app

Extract the entire ZIP into a local folder on your Windows computer, such as Downloads. Open `Local File Assistant.exe` and keep the `_internal` folder beside it.

**Full ZIP (4B and 9B)** includes Ollama and both local models. If your PC has limited memory, open **Settings > Local model**, choose **Lightweight (4B)** and click **Change model** before sending a request. **High quality (9B)** is the default. Changing the model clears the current review and conversation context.

If the app runs out of memory, close other apps and try again with 4B. The app never switches to a cloud model. Use copies for testing and check the suggested folder names before confirming.

**App-only ZIP** requires [Ollama for Windows](https://ollama.com/download/windows). Download `qwen3.5:9b` or `qwen3.5:4b` in Ollama and select the installed model in the app.

## Developer installation and checks

64-bit Python 3.12 or newer is required. Initial product target: Windows 11, local fixed
NTFS storage, one explicitly selected existing workspace. Release support is
not yet qualified. The UI and its tests require `PySide6-Essentials>=6.12,<7`,
which provides the Qt Widgets modules without unused add-on packages.
Setuptools is a build-only dependency for standard Python package metadata and
installation; it is not a runtime dependency.

From the repository root:

```powershell
python --version
python -m pip install -e .
python -m unittest discover -s tests -v
python tools/qualify_windows.py
python -m file_assistant
```

The qualification command rejects skipped tests and requires a Windows NTFS environment
where real symlinks can be created. See [testing instructions](./docs/testing.md).
`python -m file_assistant` opens the Qt desktop with `qwen3.5:9b` active by
default; no model-selection step is required. Click Choose folder, choose a disposable folder, then send an organization
request. The welcome suggestions only fill your draft. Settings > Local model
provides an optional model override. Ollama must be running for proposals; the
app does not download models. Review and apply opens the exact summary; only
Confirm moves authorizes file changes. The app starts without an active folder.
The sample sandbox constant does not configure a folder automatically.

For guided organization, choose a folder and select **Tidy by filename** on
the welcome screen. The selected local model suggests folder names based on
filenames and extensions and asks which grouping you prefer. Reply with your
own names or choose its suggestions to get a proposal for review.

Each AI request refreshes filenames first. Hover over Settings > Rescan folder
for its manual-reset behavior. Reset chat or switching to a different folder
deletes the earlier conversation, temporary logs and diagnostic captures.
Recovery records are retained separately.

**Settings > Protected folders** lets you add persistent subtree exclusions. Saving retires
old reviews and requires folder selection again. Windows, Program Files,
ProgramData and current-user AppData locations are always protected; whole-drive
roots and hidden/system entries cannot be organized. Custom application folders
outside these locations can be protected using the same dialog.

Settings > Developer details opens a read-only view of the latest four conversation
requests: exact sent JSON, captured raw/invalid replies, validated proposals and
errors. Data is bounded and kept in memory only. Copy is manual clipboard access;
Clear changes no chat, approval or files. See [UX details](./UX.md#developer-details)
for capture limits. The panel never runs JSON or authorizes moves.

## Agreed scope

Never launch user files, read their contents, overwrite existing destinations,
or permanently delete them. Deletion is outside the current UI scope. Mutations
require safety validation, appropriate confirmation, and recovery records.
See the safety contract and UX verification limits before broader use.

- [Safety contract](./SAFETY_CONTRACT.md): authoritative behavior rules.
- [Architecture](./ARCHITECTURE.md): decisions, module boundaries, and limitations.
- [Tasks](./TASKS.md): dependencies, ownership, acceptance criteria, and status.
- [Original guide](./Windows_Local_File_Assistant_Guide.docx): historical only.
  Its single-script commands, Python 3.11 minimum, opening files, grouping,
  external trash, and deferred tests/recovery conflict with the current contract.

Development follows tests first, using temporary fixtures. Local AI proposes
filename-only organization; it has no filesystem, approval or shell tools.


Scans skip symbolic links and junctions inside the selected folder and show what
was skipped. This allows Documents to be organized even when it contains Windows
compatibility links such as My Music. Select the actual Music/Pictures/Videos
folder separately to organize it. Links are never followed or used for moves;
unknown reparse objects and access failures still block scanning.


Use Reset chat beside Change folder to start a fresh conversation in the same
folder. Changing to another folder deletes the old chat too, including temporary
chat logs and diagnostic captures. Reset does not undo moves or erase recovery
records, and is unavailable while applying file operations.
