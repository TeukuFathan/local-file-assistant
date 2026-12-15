"""Build the Windows tester ZIP. Use --full for the private offline test bundle."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile


ROOT = Path(__file__).resolve().parents[1]
NAME = "Local File Assistant"
MODEL_MANIFEST = Path("manifests/registry.ollama.ai/library/qwen3.5/9b")


def model_files(models, tag='9b'):
    """Include just the local tag and its verified content-addressed blobs."""
    if tag not in ("4b", "9b"):
        raise ValueError("Unsupported bundled model")
    manifest = models / MODEL_MANIFEST.with_name(tag)
    data = json.loads(manifest.read_bytes())
    yield manifest
    for layer in [data["config"], *data["layers"]]:
        digest = layer["digest"]
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ValueError("Invalid model digest")
        blob = models / "blobs" / digest.replace(":", "-")
        if blob.stat().st_size != layer["size"]:
            raise ValueError(f"Incorrect model file size: {blob.name}")
        with blob.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest[7:]:
                raise ValueError(f"Model hash mismatch: {blob.name}")
        yield blob


def bundled_files(models):
    # The two tags can reference the same licence, template or other content.
    return dict.fromkeys(path for tag in ("4b", "9b") for path in model_files(models, tag))


def add_runtime(archive):
    runtime = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Ollama"
    models = Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")
    destination = Path(NAME) / "_internal" / "ollama"
    libraries = runtime / "lib" / "ollama"
    if not (libraries / "llama-server.exe").is_file():
        raise FileNotFoundError("Expected Windows llama.cpp runtime is missing")
    archive.write(runtime / "ollama.exe", destination / "ollama.exe")
    for path in sorted(libraries.rglob("*")):
        if path.is_file() and (path.suffix.lower() in {".dll", ".exe", ".dat", ".co", ".hsaco", ".txt"}
                               or path.name.endswith("_LICENSE")):
            archive.write(path, destination / path.relative_to(runtime))
    for path in bundled_files(models):
        # Quantized weights compress poorly. Stream into ZIP64 without a staging copy.
        archive.write(path, destination / "models" / path.relative_to(models), zipfile.ZIP_STORED)
    archive.writestr(f"{NAME}/START HERE.txt",
        "Extract the entire ZIP into a local folder on your Windows computer, such as Downloads.\n"
        "Open Local File Assistant.exe and keep the _internal folder beside it.\n\n"
        "Ollama and both local models are included. Use copies of files for testing.\n"
        "On a PC with less memory, open Settings > Local model, select Lightweight (4B),\n"
        "then click Change model before sending a request. High quality (9B) is the default.\n"
        "Review every suggested move before confirming. Close the app to stop its local server.\n")


def build(full):
    work = ROOT / "build" / ("full" if full else "portable")
    work.mkdir(parents=True, exist_ok=True)
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    output = work / "app" if full else dist
    entry = ROOT / "tools" / "full_app.py"
    if not full:
        entry = work / "launch.py"
        entry.write_text("from file_assistant.ui import main\nraise SystemExit(main())\n", encoding="utf-8")
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
        "--name", NAME, "--paths", str(ROOT), "--collect-data", "file_assistant.ui",
        "--add-data", f'{ROOT / "file_assistant/skills/file_organization.md"}:file_assistant/skills',
        "--copy-metadata", "PySide6-Essentials", "--copy-metadata", "shiboken6",
        "--add-data", f'{Path(sys.base_prefix) / "LICENSE.txt"}:licenses/python',
        "--specpath", str(work), "--workpath", str(work / "cache"), "--distpath", str(output),
        str(entry),
    ], cwd=ROOT, check=True)
    if not full:
        return shutil.make_archive(str(dist / "Local-File-Assistant-Windows-x64"),
                                   "zip", root_dir=output, base_dir=NAME)
    target = dist / "Local-File-Assistant-Full-Windows-x64-4B-9B-test.zip"
    pending = target.with_suffix(".partial")
    with zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for path in sorted((output / NAME).rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(output))
        add_runtime(archive)
    pending.replace(target)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true")
    print(build(parser.parse_args().full))
