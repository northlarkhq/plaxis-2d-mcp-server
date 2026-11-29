"""Build the Claude Desktop extension: dist/plaxis-2d-<version>.mcpb (and the skill as dist/plaxis-2d-skill.zip).

    .venv\\Scripts\\python scripts\\build_mcpb.py        (needs uv: pip install uv)

A "uv" bundle (manifest 0.4): Claude Desktop provides Python and installs the dependencies listed in the
bundle's pyproject.toml (pinned by uv.lock) on first start. The server package goes to server/; the helpers it
starts run in PLAXIS's own Python.
The manifest follows the MCPB manifest spec (https://github.com/modelcontextprotocol/mcpb, MANIFEST.md);
`npx @anthropic-ai/mcpb validate build/mcpb/manifest.json` can check it where Node is available.
"""

from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build" / "mcpb"
DIST = ROOT / "dist"
REQUIRED = ("manifest_version", "name", "version", "description", "author", "server")


def version() -> str:
    text = (ROOT / "src" / "plaxis_2d_mcp" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1)


def tools() -> list[dict]:
    """Name and first sentence of each tool, from the server itself."""

    sys.path.insert(0, str(ROOT / "src"))
    import anyio
    from plaxis_2d_mcp import config
    from plaxis_2d_mcp.hub import Hub
    from plaxis_2d_mcp.server import build_server

    hub = Hub(config.load({"PLAXIS_WORKDIR": str(BUILD / "unused")}), diagnose=None, output_title=None)
    out = []
    for tool in anyio.run(build_server(hub).list_tools):
        text = " ".join((tool.description or "").split())
        first = re.split(r"(?<=[.:])\s", text, maxsplit=1)[0].rstrip(":")
        out.append({"name": tool.name, "description": first[:200]})
    return out


def manifest() -> dict:
    text = (ROOT / "packaging" / "manifest.template.json").read_text(encoding="utf-8")
    data = json.loads(text.replace("{{version}}", version()))
    data["tools"] = tools()
    return data


def validate(data: dict) -> None:
    missing = [k for k in REQUIRED if k not in data]
    assert not missing, "manifest lacks %s" % missing
    assert re.fullmatch(r"\d+\.\d+\.\d+([-+].+)?", data["version"]), "version is not semver"
    assert data["author"].get("name"), "author.name is required"
    server = data["server"]
    assert server["type"] in ("node", "python", "binary", "uv"), "bad server.type"
    used = set(re.findall(r"\$\{user_config\.([A-Za-z0-9_]+)\}", json.dumps(server)))
    declared = set(data.get("user_config", {}))
    assert used <= declared, "server uses undeclared user_config %s" % (used - declared)
    for key, field in data.get("user_config", {}).items():
        assert field["type"] in ("string", "number", "boolean", "directory", "file"), key
        assert field.get("title") and field.get("description"), key
        if field.get("sensitive"):
            assert field["type"] == "string", "%s: only strings can be sensitive" % key
    assert (BUILD / server["entry_point"]).is_file(), "entry_point missing in the bundle"
    assert (BUILD / data["icon"]).is_file(), "icon missing"
    if server["type"] == "uv":
        assert data["manifest_version"] >= "0.4", "the uv server type needs manifest_version 0.4"
        assert (BUILD / "pyproject.toml").is_file() and (BUILD / "uv.lock").is_file(), "uv bundle needs pyproject+lock"
        assert not (BUILD / "server" / "lib").exists(), "a uv bundle ships no server/lib"
    names = [t["name"] for t in data["tools"]]
    assert len(names) == len(set(names)), "duplicate tool names"


def _hex(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


# Icon "D" (Contour): displacement contours spreading below an excavation between two walls. Drawn on a 64-unit
# square, painted back to front; everything is clipped to a rounded square (corners transparent).
_ICON_BACKGROUND = "#123047"
_ICON_ELLIPSES = ((32, 26, 34, 30, "#1f5a84"), (32, 24, 25, 22, "#2f8fb3"), (32, 22, 17, 15, "#5cc0a0"),
                  (32, 20, 10, 9, "#f0d64a"), (32, 18, 5, 4.5, "#ec6a3c"))
_ICON_COVERS = ((0, 0, 64, 16, _ICON_BACKGROUND), (22, 0, 20, 24, _ICON_BACKGROUND))  # ground surface, the pit
_ICON_WALLS = ((19, 10, 3.5, 36, "#e8eef2"), (41.5, 10, 3.5, 36, "#e8eef2"))


def _inside_rounded(x: float, y: float, x0: float, y0: float, w: float, h: float, r: float) -> bool:
    if not (x0 <= x <= x0 + w and y0 <= y <= y0 + h):
        return False
    cx = min(max(x, x0 + r), x0 + w - r)
    cy = min(max(y, y0 + r), y0 + h - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def _icon_colour(x: float, y: float):
    if not _inside_rounded(x, y, 0, 0, 64, 64, 14):
        return None
    colour = _ICON_BACKGROUND
    for cx, cy, rx, ry, fill in _ICON_ELLIPSES:
        if ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1:
            colour = fill
    for x0, y0, w, h, fill in _ICON_COVERS:
        if x0 <= x <= x0 + w and y0 <= y <= y0 + h:
            colour = fill
    for x0, y0, w, h, fill in _ICON_WALLS:
        if _inside_rounded(x, y, x0, y0, w, h, 1):
            colour = fill
    return colour


def icon(path: Path, size: int = 256, samples: int = 4) -> None:
    """Icon D as an RGBA PNG, each pixel averaged over samples x samples points (smooth edges)."""

    scale = 64.0 / size
    cache: dict[str, tuple[int, int, int]] = {}
    rows = []
    for py in range(size):
        row = bytearray([0])
        for px in range(size):
            r = g = b = a = 0
            for sy in range(samples):
                for sx in range(samples):
                    colour = _icon_colour((px + (sx + 0.5) / samples) * scale, (py + (sy + 0.5) / samples) * scale)
                    if colour is None:
                        continue
                    rgb = cache.setdefault(colour, _hex(colour))
                    r, g, b, a = r + rgb[0], g + rgb[1], b + rgb[2], a + 1
            n = samples * samples
            row.extend((round(r / a), round(g / a), round(b / a), round(255 * a / n)) if a else (0, 0, 0, 0))
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)) + \
        chunk(b"IDAT", raw) + chunk(b"IEND", b"")
    path.write_bytes(png)


def uv() -> str:
    found = shutil.which("uv") or str(Path(sys.executable).with_name("uv.exe"))
    if not Path(found).is_file():
        raise SystemExit("uv is needed to build the bundle: .venv\\Scripts\\python -m pip install uv")
    return found


def write_project() -> None:
    """The bundle's own pyproject.toml: just the dependencies (not a package), pinned with uv.lock."""

    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    block = project.split("dependencies = [", 1)[1].split("\n]", 1)[0]
    deps = re.findall(r'^\s*"([^"]+)"', block, re.M)
    python = re.search(r'requires-python\s*=\s*"([^"]+)"', project).group(1)
    lines = ["[project]", 'name = "plaxis-2d-extension"', 'version = "%s"' % version(),
             'requires-python = "%s"' % python, "dependencies = ["] + ['    "%s",' % d for d in deps] + \
        ["]", "", "[tool.uv]", "package = false", ""]
    (BUILD / "pyproject.toml").write_text("\n".join(lines), encoding="utf-8")
    subprocess.run([uv(), "lock", "--directory", str(BUILD), "--quiet"], check=True)


def build() -> Path:
    if BUILD.exists():
        shutil.rmtree(BUILD)
    server = BUILD / "server"
    server.mkdir(parents=True)
    shutil.copy2(ROOT / "packaging" / "server_main.py", server / "main.py")
    shutil.copytree(ROOT / "src" / "plaxis_2d_mcp", server / "plaxis_2d_mcp",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    write_project()
    for name in ("LICENSE", "README.md"):
        shutil.copy2(ROOT / name, BUILD / name)
    icon(BUILD / "icon.png")
    data = manifest()
    (BUILD / "manifest.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    validate(data)
    DIST.mkdir(exist_ok=True)
    out = DIST / ("plaxis-2d-%s.mcpb" % data["version"])
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(BUILD.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(BUILD).as_posix())
    return out


def build_skill() -> Path | None:
    source = ROOT / "skill" / "plaxis-2d"
    if not (source / "SKILL.md").is_file():
        return None
    DIST.mkdir(exist_ok=True)
    out = DIST / "plaxis-2d-skill.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.write(path, ("plaxis-2d/" + path.relative_to(source).as_posix()))
    return out


if __name__ == "__main__":
    bundle = build()
    print("%s  %.1f MB" % (bundle, bundle.stat().st_size / 1e6))
    skill = build_skill()
    if skill:
        print(skill)
