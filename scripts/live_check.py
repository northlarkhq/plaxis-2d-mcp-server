"""Live check against a running PLAXIS 2D (Input and Output with their scripting servers on).

    .venv\\Scripts\\python scripts\\live_check.py            read-only checks
    .venv\\Scripts\\python scripts\\live_check.py --write    also: save a copy into the working directory, open
                                                          it, add a phase, change it, calculate it, view it

Settings come from the environment or from a .env file next to pyproject.toml (git-ignored), with
PLAXIS_INPUT_PORT, PLAXIS_INPUT_PASSWORD, PLAXIS_OUTPUT_PORT, PLAXIS_OUTPUT_PASSWORD, PLAXIS_WORKDIR.
Passwords are never printed. --write never touches the project that is open: it saves a copy first and
works on the copy.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from plaxis_2d_mcp import config  # noqa: E402
from plaxis_2d_mcp.helper_client import HelperFailure  # noqa: E402
from plaxis_2d_mcp.hub import Hub  # noqa: E402


def load_env_file():
    path = ROOT / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip('"'))


def show(title, value, limit=1500):
    text = json.dumps(value, indent=1, default=str)
    print("\n== %s\n%s" % (title, text if len(text) <= limit else text[:limit] + "\n... (%d chars)" % len(text)))


def step(title, func, *args):
    started = time.time()
    try:
        value = func(*args)
        show("%s  [%.1f s]" % (title, time.time() - started), value)
        return value
    except HelperFailure as exc:
        show("%s  FAILED [%.1f s]" % (title, time.time() - started), exc.as_dict())
        return None


def main():
    load_env_file()
    write = "--write" in sys.argv
    hub = Hub(config.load())
    hub.workspace.ensure()
    try:
        step("connect", hub.connect, "both")
        info = step("project_info (input)", hub.call, "input", "project_info", {})
        phases = step("list_phases (input)", hub.call, "input", "list_phases", {}) or {"phases": []}
        step("list_phases (output)", hub.call, "output", "list_phases", {})
        step("list_materials", hub.call, "input", "list_materials", {})
        step("list_objects plate", hub.call, "input", "list_objects", {"kind": "plate", "limit": 5})
        step("list_objects water_conditions", hub.call, "input", "list_objects",
             {"kind": "water_conditions", "limit": 3})
        names = [p["name"] for p in phases["phases"]]
        if len(names) >= 3:
            step("read_values staged", hub.call, "input", "read_values",
                 {"paths": ["Soils[0]"], "properties": ["Active", "Material"], "phases": names[1:3]})
            step("compare_phases", hub.run_job, "input", "compare_phases",
                 {"phase_a": names[1], "phase_b": names[2], "kinds": ["plate", "anchor", "soil"]}, 50)
        step("calculation_log", hub.call, "input", "calculation_log", {"phases": "failed"})
        step("status", hub.status)
        if not write:
            return
        source = (info or {}).get("file")
        if not source:
            print("\nNo project file open in Input; --write needs one.")
            return
        copy = hub.workspace.workdir / ("live_check_" + Path(source).name)
        step("save a copy into the working directory", hub.run_job, "input", "save_project",
             {"path": str(copy)}, 50)
        current = step("project now open in input", hub.call, "input", "project_info", {})
        if not current or os.path.normcase(current.get("file", "")) != os.path.normcase(str(copy)):
            print("\nInput is not on the copy; stopping before any change.")
            return
        calculated = [p["name"] for p in phases["phases"] if p.get("status") == "calculated" and p["index"] > 0]
        if not calculated:
            print("\nNo calculated phase to start from.")
            return
        last = calculated[-1]
        phase = step("create_phase", hub.call, "input", "create_phase",
                     {"reference_phase": last, "identification": "live check"})
        if not phase:
            return
        new = phase["phase"]
        step("set_values (MaxSteps)", hub.call, "input", "set_values",
             {"changes": [{"path": new, "property": "Deform.MaxSteps", "value": 500}]})
        step("compare_phases new vs parent", hub.run_job, "input", "compare_phases",
             {"phase_a": last, "phase_b": new}, 50)
        job = step("calculate the new phase", hub.run_job, "input", "calculate", {"phases": [new]}, 30)
        while job and job.get("state") in ("queued", "running"):
            job = hub.wait_job("input", job["job_id"], 30)
            print("  ... %s" % json.dumps(job.get("current", {}).get("live", {}), default=str))
        show("calculate result", job)
        step("save the copy", hub.run_job, "input", "save_project", {}, 50)
        step("open_results", hub.run_job, "input", "open_results", {"phases": [new]}, 50)
        step("connect output", hub.connect_output_after_view)
        step("list_phases (output)", hub.call, "output", "list_phases", {})
    finally:
        hub.shutdown()


if __name__ == "__main__":
    main()
