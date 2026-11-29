"""Entry point inside the .mcpb bundle: server/main.py.

Claude Desktop starts it with `uv run --directory <bundle> server/main.py`: uv provides Python and the
dependencies from the bundle's pyproject.toml / uv.lock. The server package sits next to this file.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from plaxis_2d_mcp.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
