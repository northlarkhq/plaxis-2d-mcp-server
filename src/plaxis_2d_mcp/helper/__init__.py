"""Helper process that runs inside PLAXIS's own Python, next to its ``plxscripting`` package.

Rules for everything in this sub-package:
- standard library only (plus ``plxscripting``, imported lazily);
- Python 3.7 syntax, the oldest Python a supported PLAXIS ships;
- no imports from the rest of ``plaxis_2d_mcp`` except this sub-package.
"""
