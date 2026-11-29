"""Finding the Python that ships with PLAXIS (the only one with PLAXIS's plxscripting package)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_PROBE = "import sys, plxscripting; print('%d.%d.%d' % sys.version_info[:3])"


class PythonNotFound(RuntimeError):
    pass


def candidates(configured: str | None = None) -> list[Path]:
    found: list[Path] = []
    if configured:
        path = Path(os.path.expandvars(os.path.expanduser(configured)))
        found.append(path / "python.exe" if path.is_dir() else path)
        return found
    program_data = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    program_files = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
    for vendor in (program_data / "Seequent", program_data / "Bentley" / "Geotechnical"):
        for distribution in ("PLAXIS Python Distribution V3", "PLAXIS Python Distribution V2"):
            found.append(vendor / distribution / "python" / "python.exe")
    for vendor in (program_files / "Seequent", program_files / "Bentley" / "Geotechnical"):
        try:
            products = sorted(vendor.glob("PLAXIS 2D*"), reverse=True)
        except OSError:
            products = []
        for product in products:
            found.append(product / "python" / "python.exe")
    return found


LAST_PROBLEM: dict[str, str] = {}


def probe(executable: Path, timeout: float = 30.0) -> str | None:
    """The interpreter's version when it can import plxscripting, else None (the reason in LAST_PROBLEM)."""

    if not executable.is_file():
        LAST_PROBLEM[str(executable)] = "no such file"
        return None
    try:
        # stdin: never the MCP server's own pipe
        result = subprocess.run([str(executable), "-I", "-c", _PROBE], capture_output=True, text=True,
                                stdin=subprocess.DEVNULL, timeout=timeout, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        LAST_PROBLEM[str(executable)] = "%s: %s" % (exc.__class__.__name__, exc)
        return None
    if result.returncode != 0:
        lines = [line for line in (result.stderr or "").splitlines() if line.strip()]
        LAST_PROBLEM[str(executable)] = lines[-1] if lines else "exit code %s" % result.returncode
        return None
    return result.stdout.strip() or None


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve() or os.path.samefile(a, b)
    except OSError:
        return False


def find(configured: str | None = None) -> tuple[Path, str]:
    """A Python with PLAXIS's plxscripting package, in this order:
    1. the configured one (PLAXIS_PYTHON), if it works;
    2. PLAXIS's own Python Distribution in the usual folders: its package matches the installed PLAXIS;
    3. this server's own Python, which has plxscripting from PyPI (the Claude Desktop extension does)."""

    tried = []
    configured_path = candidates(configured)[0] if configured else None
    if configured_path is not None:
        version = probe(configured_path)
        if version:
            return configured_path, version
        problem = LAST_PROBLEM.get(str(configured_path))
        tried.append(str(configured_path) + (" (%s)" % problem if problem else ""))
    for candidate in candidates(None):
        if configured_path is not None and _same_file(candidate, configured_path):
            continue
        if not candidate.is_file():
            tried.append("%s (not installed)" % candidate)
            continue
        version = probe(candidate)
        if version:
            return candidate, version
        problem = LAST_PROBLEM.get(str(candidate))
        tried.append(str(candidate) + (" (%s)" % problem if problem else ""))
    try:
        import plxscripting.easy  # noqa: F401  -- plxscripting from PyPI, installed with the server
        return Path(sys.executable), "%d.%d.%d" % sys.version_info[:3]
    except Exception as exc:
        tried.append("%s (%s)" % (sys.executable, exc.__class__.__name__))
    raise PythonNotFound(
        f"No Python with PLAXIS's plxscripting package was found (tried: {'; '.join(tried) or 'none'}). "
        "Install the PLAXIS Python Distribution (PLAXIS Input: Expert > Python > Configure Python interpreter), "
        "or install the plxscripting package into the server's Python.")
