"""Entry point: `plaxis-2d-mcp-server` (stdio MCP server)."""

from __future__ import annotations

import atexit
import logging
import sys


def main() -> int:
    from . import config
    from .hub import Hub
    from .server import build_server

    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        settings = config.load()
    except ValueError as exc:
        print(f"plaxis-2d: bad setting: {exc}", file=sys.stderr)
        return 2
    hub = Hub(settings)
    try:
        hub.workspace.ensure()
    except OSError as exc:
        print(f"plaxis-2d: the working directory {settings.workdir} cannot be created: {exc}", file=sys.stderr)
    atexit.register(hub.shutdown)
    build_server(hub).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
