"""Settings, read from the environment (Claude Desktop fills them from the extension's install dialog)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PORTS = {"input": 10000, "output": 10001}


@dataclass(frozen=True)
class ProgramSettings:
    program: str
    host: str
    port: int
    password: str = field(repr=False)  # never shown

    def public(self) -> dict:
        return {"host": self.host, "port": self.port, "password_set": bool(self.password)}


@dataclass(frozen=True)
class Settings:
    input: ProgramSettings
    output: ProgramSettings
    workdir: Path
    plaxis_python: str | None
    request_timeout: float  # seconds for one PLAXIS request (long work runs as jobs instead)

    def program(self, name: str) -> ProgramSettings:
        return self.input if name == "input" else self.output


def _port(raw: str | None, default: int, name: str) -> int:
    if raw in (None, ""):
        return default
    try:
        number = float(str(raw).strip())  # a number field may arrive as "10000" or "10000.0"
        port = int(number)
        if port != number:
            raise ValueError
    except ValueError:
        raise ValueError(f"{name} must be a port number, not {raw!r}.") from None
    if not 1 <= port <= 65535:
        raise ValueError(f"{name} must be between 1 and 65535, not {port}.")
    return port


def _clean(raw: str | None) -> str:
    """Claude Desktop passes an unset optional field as an empty string or as the literal ${user_config.x}."""

    raw = (raw or "").strip()
    return "" if raw.startswith("${") and raw.endswith("}") else raw


def known_folder(name: str) -> Path:
    """The user's real Documents or Desktop folder (Windows may redirect them, e.g. to OneDrive)."""

    ids = {"DOCUMENTS": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}", "DESKTOP": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"}
    if os.name == "nt" and name in ids:
        try:
            import ctypes
            from ctypes import wintypes
            import uuid

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                            ("Data4", ctypes.c_ubyte * 8)]

            raw = uuid.UUID(ids[name]).bytes_le
            guid = GUID.from_buffer_copy(raw)
            path = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(path)) == 0:
                try:
                    return Path(path.value)
                finally:
                    ctypes.windll.ole32.CoTaskMemFree(path)
        except Exception:
            pass
    return Path.home() / name.title()


def expand_placeholders(text: str) -> str:
    """${HOME}, ${DOCUMENTS}, ${DESKTOP} in a path, in case a client passes a default through unreplaced."""

    for name, value in (("HOME", lambda: Path.home()), ("DOCUMENTS", lambda: known_folder("DOCUMENTS")),
                        ("DESKTOP", lambda: known_folder("DESKTOP"))):
        token = "${%s}" % name
        if token in text:
            text = text.replace(token, str(value()))
    return text


def default_workdir() -> Path:
    return known_folder("DOCUMENTS") / "PLAXIS 2D MCP"


def load(environ: dict[str, str] | None = None) -> Settings:
    env = os.environ if environ is None else environ
    host = _clean(env.get("PLAXIS_HOST")) or "127.0.0.1"
    programs = {}
    for name in ("input", "output"):
        upper = name.upper()
        programs[name] = ProgramSettings(
            program=name, host=host,
            port=_port(_clean(env.get(f"PLAXIS_{upper}_PORT")), DEFAULT_PORTS[name], f"PLAXIS_{upper}_PORT"),
            password=_clean(env.get(f"PLAXIS_{upper}_PASSWORD")))
    raw_workdir = expand_placeholders(_clean(env.get("PLAXIS_WORKDIR")))
    if "${" in raw_workdir:  # some other unreplaced placeholder: never create a folder named after it
        raw_workdir = ""
    workdir = Path(os.path.expandvars(os.path.expanduser(raw_workdir or str(default_workdir()))))
    timeout_text = _clean(env.get("PLAXIS_REQUEST_TIMEOUT"))
    timeout = float(timeout_text) if timeout_text else 45.0
    return Settings(input=programs["input"], output=programs["output"], workdir=workdir.resolve(),
                    plaxis_python=_clean(env.get("PLAXIS_PYTHON")) or None, request_timeout=timeout)
