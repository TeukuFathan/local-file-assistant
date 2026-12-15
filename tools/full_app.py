"""Entry point for the private Windows x64 build with its own local Ollama."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

from PySide6.QtWidgets import QApplication, QMessageBox

from file_assistant.ui import Services, main


def server_environment(runtime, state, port):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("OLLAMA_")}
    env.update(OLLAMA_HOST=f"127.0.0.1:{port}", OLLAMA_MODELS=str(runtime / "models"),
               OLLAMA_NO_CLOUD="1", OLLAMA_NOPRUNE="1", OLLAMA_NUM_PARALLEL="1",
               OLLAMA_MAX_LOADED_MODELS="1", OLLAMA_CONTEXT_LENGTH="4096", USERPROFILE=str(state),
               HOME=str(state), LOCALAPPDATA=str(state), APPDATA=str(state))
    return env


def own_process_tree(process):
    """Use a Windows job so the server and model runners exit with the UI."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    handle = wintypes.HANDLE(job)
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on Windows x64. The first two
    # LARGE_INTEGERs are followed by LimitFlags, then the remaining zero fields.
    limits = (ctypes.c_uint32 * 36)()
    limits[4] = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (kernel.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and kernel.AssignProcessToJobObject(handle, wintypes.HANDLE(int(process._handle)))):
        error = ctypes.get_last_error()
        kernel.CloseHandle(handle)
        raise ctypes.WinError(error)
    return handle


def close_job(job):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    if not kernel.CloseHandle(job):
        raise ctypes.WinError(ctypes.get_last_error())


def stop_server(process, job):
    """Wait for job termination. Only terminate the direct child if assignment failed."""
    if job:
        close_job(job)
    elif process.poll() is None:
        try:
            process.terminate()
        except PermissionError:
            # Windows can deny termination of a process which has just exited.
            # The bounded wait below must still verify that it actually stopped.
            pass
    process.wait(timeout=5)


def launch():
    app = QApplication(sys.argv)
    runtime = Path(sys.executable).parent / "_internal" / "ollama"
    state = Services().state_directory / "bundled-runtime"
    state.mkdir(parents=True, exist_ok=True)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    process = job = None
    try:
        process = subprocess.Popen(
            [str(runtime / "ollama.exe"), "serve"], cwd=runtime,
            env=server_environment(runtime, state, port), creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        job = own_process_tree(process)
        deadline = time.monotonic() + 20
        while process.poll() is None and time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=.3):
                    break
            except OSError:
                time.sleep(.1)
        else:
            raise OSError("The bundled local server failed to start.")
        if process.poll() is not None:
            raise OSError("The bundled local server exited.")
        return main(services=Services(endpoint=f"http://127.0.0.1:{port}"))
    except OSError as error:
        QMessageBox.critical(None, "Local File Assistant",
                             f"Could not start the full test build. Extract the entire ZIP and try again.\n{error}")
        return 1
    finally:
        if process is not None:
            try:
                stop_server(process, job)
            except (OSError, subprocess.TimeoutExpired) as error:
                QMessageBox.warning(None, "Local File Assistant",
                                    f"Could not verify local server shutdown.\n{error}")


if __name__ == "__main__":
    raise SystemExit(launch())
