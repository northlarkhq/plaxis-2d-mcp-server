"""Looking at the PLAXIS programs from outside: are they running, is their scripting server on, is a dialog open.

Used to explain a failed connection or a time-out in plain words. Reads process and window titles only.
"""

from __future__ import annotations

import csv
import os
import subprocess

EXECUTABLES = {"input": "Plaxis2DXInput.exe", "output": "Plaxis2DOutput.exe"}
_NO_WINDOW = 0x08000000


def _processes(image: str) -> list[tuple[int, str]]:
    """(pid, main window title) of each running copy of an executable."""

    text = subprocess.check_output(["tasklist", "/v", "/fo", "csv", "/nh", "/fi", f"imagename eq {image}"],
                                   creationflags=_NO_WINDOW, timeout=15).decode("mbcs", errors="replace")
    rows = []
    for row in csv.reader(text.splitlines()):
        if len(row) >= 9 and row[0].lower() == image.lower():
            try:
                rows.append((int(row[1]), row[-1]))
            except ValueError:
                continue
    return rows


def _dialog_titles(pids: set[int]) -> list[str]:
    """Titles of visible dialog boxes (window class #32770) owned by these processes."""

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[str] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids:
            return True
        class_name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, class_name, 64)
        if class_name.value == "#32770":
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, 256)
            found.append(title.value or "(untitled dialog)")
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return found


def output_title(port: int) -> str | None:
    """The window title of the PLAXIS Output whose scripting server is on this port; it names the project
    and phase shown ("... SERVER ACTIVE on port 10001 ... - [<project> - Calculation results, <phase> [Phase_4]")."""

    if os.name != "nt":
        return None
    try:
        pids = {pid for pid, _ in _processes(EXECUTABLES["output"])}
        for title in _window_titles(pids):  # tasklist cuts titles short; the window has the whole one
            if f"SERVER ACTIVE on port {port}" in title:
                return title
    except Exception:
        return None
    return None


def _window_titles(pids: set[int]) -> list[str]:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[str] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                title = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, title, length + 1)
                found.append(title.value)
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return found


def diagnose(program: str, port: int) -> dict | None:
    """Why PLAXIS Input/Output may not answer on a port; None when nothing is visibly wrong (or not Windows)."""

    if os.name != "nt":
        return None
    name = "PLAXIS " + program.title()
    try:
        processes = _processes(EXECUTABLES[program])
    except Exception as exc:
        return {"code": "UNKNOWN", "message": f"{name}'s processes could not be checked ({exc.__class__.__name__})."}
    if not processes:
        if program == "output":
            return {"code": "OUTPUT_NOT_RUNNING",
                    "message": "PLAXIS Output is not running. Open the results from Input (open_results), which "
                               "starts Output with its scripting server on, then connect."}
        return {"code": "INPUT_NOT_RUNNING", "message": "PLAXIS Input is not running. Start it, open the project "
                                                        "and switch on its scripting server (Expert > Configure "
                                                        "remote scripting server)."}
    try:
        dialogs = _dialog_titles({pid for pid, _ in processes})
    except Exception:
        dialogs = []
    if dialogs:
        return {"code": f"{program.upper()}_DIALOG",
                "message": f"{name} shows a dialog ({'; '.join(dialogs[:3])}) and does not answer scripts until "
                           f"someone closes it.", "dialogs": dialogs}
    titles = [title for _, title in processes]
    if not any(f"SERVER ACTIVE on port {port}" in title for title in titles):
        return {"code": f"{program.upper()}_WITHOUT_SERVER",
                "message": f"{name} is open but its scripting server is not on port {port}: in {name} use Expert > "
                           f"Configure remote scripting server, port {port}, with the password from the settings."}
    return None
