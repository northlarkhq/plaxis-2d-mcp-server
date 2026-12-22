"""The MCP server "plaxis-2d": one set of tools for PLAXIS 2D Input and Output."""

from __future__ import annotations

from typing import Any, Literal

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from .helper_client import HelperFailure
from .hub import Hub
from .paths import PathRefused

Target = Literal["input", "output"]
Targets = Literal["both", "input", "output"]

INSTRUCTIONS = """\
Tools for PLAXIS 2D (unofficial). One server drives both programs: PLAXIS Input (the model: geometry,
materials, phases, calculation) and PLAXIS Output (the results). Tools that exist on both take
target="input" or "output". Connecting happens on first use; `status` shows both sides.
Relative paths are inside the working directory, and files are written only there or in the folder of a
project opened through this server. Long work (open, save, mesh, calculate, batch exports) runs as a job:
the tool waits up to wait_seconds, then returns a job_id to follow with job_status.
A null staged value means "not set in this phase": PLAXIS takes the value from the phase's PreviousPhase.
"""

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)


def _fail(exc: HelperFailure) -> ToolError:
    return ToolError(f"{exc.code}: {exc.message}")


async def _run(func, *args) -> Any:  # noqa: C901
    try:
        return await anyio.to_thread.run_sync(func, *args)
    except HelperFailure as exc:
        raise _fail(exc) from None
    except PathRefused as exc:
        raise ToolError(f"PATH_REFUSED: {exc}") from None


def _checked(func, *args):
    """A path check done before calling PLAXIS, as a tool error."""
    try:
        return func(*args)
    except PathRefused as exc:
        raise ToolError(f"PATH_REFUSED: {exc}") from None


def _job_outcome(view: Any) -> Any:
    """A failed job is a tool error; done, cancelled or still running is a result."""
    if isinstance(view, dict) and view.get("state") == "failed":
        error = view.get("error") or {}
        raise ToolError(f"{error.get('code', 'JOB_FAILED')}: {error.get('message', 'The job failed.')} "
                        f"(job {view.get('job_id')})")
    return view


def _args(**values: Any) -> dict:
    return {key: value for key, value in values.items() if value is not None}


def build_server(hub: Hub) -> FastMCP:
    mcp = FastMCP("plaxis-2d", instructions=INSTRUCTIONS)
    ws = hub.workspace

    # -- connection -----------------------------------------------------------------------------

    @mcp.tool(annotations=READ)
    async def status() -> dict:
        """Both programs at a glance: settings (port, whether a password is set), connection, program name and
        version, any running job, PLAXIS's Python, the working directory. Never shows passwords."""
        return await _run(hub.status)

    @mcp.tool(annotations=WRITE)
    async def connect(target: Targets = "both") -> dict:
        """Connect to PLAXIS Input, Output or both with the ports and passwords from the extension settings.
        Results are per program: one failing does not stop the other. Tools also connect by themselves on first
        use, so call this mainly to check the setup or after restarting PLAXIS. A failure explains the cause
        (program not running, scripting server off, wrong port, wrong password, dialog open)."""
        return await _run(hub.connect, target)

    @mcp.tool(annotations=WRITE)
    async def disconnect(target: Targets = "both") -> dict:
        """Drop the connection to Input, Output or both. The project stays open in PLAXIS."""
        return await _run(hub.disconnect, target)

    # -- project ------------------------------------------------------------------------------------

    @mcp.tool(annotations=READ)
    async def project_info(target: Target = "input") -> dict:
        """The open project: file, title, company, description, units, mesh, phases (Input); in Output the
        project's name and the phase on display (from Output's window title) and the number of phases."""
        def info() -> dict:
            out = hub.call(target, "project_info", {})
            if target == "output" and hub._output_title:
                from .hub import output_view
                out.update(output_view(hub._output_title(hub.settings.output.port)))
                if "phase_shown" in out:
                    out["phase_shown_note"] = ("The phase in Output's window title: the plot Output last brought "
                                               "forward. Exports can change a plot's phase without changing the "
                                               "title; list_plots gives each plot's phase.")
            return out
        return await _run(info)

    @mcp.tool(annotations=WRITE)
    async def open_project(path: str, target: Target = "input", wait_seconds: float = 30) -> dict:
        """Open a .p2dx project in Input (to model) or in Output (to read its results). A relative path is in
        the working directory. Unsaved changes in the program are lost. Runs as a job."""
        file = _checked(ws.project_file, path)
        if not file.is_file():
            raise ToolError(f"NOT_FOUND: no project at {file}.")
        ws.remember_project(file)
        result = _job_outcome(await _run(hub.run_job, target, "open_project", {"path": str(file)}, wait_seconds))
        if isinstance(result, dict) and result.get("state") == "done":
            if target == "output":
                hub.mark_output_opened()
            else:
                hub.input_file = str(file)
        return result

    @mcp.tool(annotations=DESTRUCTIVE)
    async def new_project(extents: list[float] | None = None) -> dict:
        """Start a new, empty project in PLAXIS Input. Unsaved changes to the open project are lost.
        `extents` [xmin, ymin, xmax, ymax] (m) sets the model's soil contour; the vertical extent is then set by
        the soil layers (their top and bottom levels)."""
        return await _run(hub.call, "input", "new_project", {"extents": extents} if extents is not None else {})

    @mcp.tool(annotations=WRITE)
    async def save_project(path: str | None = None, wait_seconds: float = 30) -> dict:
        """Save the Input project: in place, or as `path` (inside the working directory or the project's own
        folder). Checks that the file was really written; PLAXIS Output holding the results open can make a
        save incomplete. Runs as a job."""
        args = {}
        if path:
            file = _checked(lambda: ws.check_writable(ws.project_file(path)))
            file.parent.mkdir(parents=True, exist_ok=True)
            args["path"] = str(file)
        result = _job_outcome(await _run(hub.run_job, "input", "save_project", args, wait_seconds))
        saved = (result.get("result") or {}).get("saved") if isinstance(result, dict) else None
        if saved:
            ws.remember_project(saved)
        return result

    @mcp.tool(annotations=DESTRUCTIVE)
    async def close_project(target: Target = "input") -> dict:
        """Close the project in Input or Output. Unsaved changes in Input are lost: save first."""
        return await _run(hub.call, target, "close_project", {})

    @mcp.tool(annotations=WRITE)
    async def recover_project() -> dict:
        """Recover the Input project from PLAXIS's automatic recovery copy (after a crash)."""
        return await _run(hub.call, "input", "recover_project", {})

    # -- reading the model ------------------------------------------------------------------------

    @mcp.tool(annotations=READ)
    async def list_phases(target: Target = "input") -> dict:
        """The phases in order. Input: name, identification, parent (previous_phase), calculation status,
        should_calculate, design approach. Output: steps and whether results exist."""
        return await _run(hub.call, target, "list_phases", {})

    @mcp.tool(annotations=READ)
    async def list_materials(target: Target = "input") -> dict:
        """All material sets (soil, plate, anchor, geogrid, embedded beam...) with type, model and drainage."""
        return await _run(hub.call, target, "list_materials", {})

    @mcp.tool(annotations=READ)
    async def list_objects(kind: str, target: Target = "input", phase: str | None = None,
                           x_range: list[float] | None = None, y_range: list[float] | None = None,
                           mode: Literal["inside", "intersects"] = "inside", offset: int = 0, limit: int = 200,
                           compact: bool = False) -> dict:
        """Objects of one kind with their bounding box: point, line, polygon, borehole, soil_layer, soil, plate,
        geogrid, anchor, embedded_beam, interface, line_load, point_load, flow_bc, line_displacement,
        line_contraction (tunnel lining contraction, staged C in %), water_level, water_conditions (with
        Pref/Pinc/RefPos where Conditions is User-defined, e.g. grout pressure). Tunnels: list_tunnels. With
        `phase`, also their staged values there (Active, Material, Conditions...; flow_bc: Behaviour, Distribution and the values those use, e.g. h_start/h_end with the
        segment's start and end points). x_range/y_range [min, max] keep objects inside (or crossing) a window.
        Paged."""
        return await _run(hub.call, target, "list_objects",
                          _args(kind=kind, phase=phase, x_range=x_range, y_range=y_range, mode=mode, offset=offset,
                                limit=limit, compact=compact))

    @mcp.tool(annotations=READ)
    async def inspect(path: str = "", target: Target = "input", limit: int = 80) -> dict:
        """Any object by its path (e.g. "Phase_3", "Phase_3.Deform", "Plates[0].Material", "SoilMat_1"): its
        type and readable property values, and which properties are staged (per phase: read those with
        read_values and phases). Empty path = the model itself."""
        return await _run(hub.call, target, "inspect", {"path": path, "limit": limit})

    @mcp.tool(annotations=READ)
    async def list_members(path: str = "", target: Target = "input") -> dict:
        """The property and command names of any object (what `inspect` and `read_values` can read), and which
        properties are staged. Some PLAXIS properties are lower case (h_start, qx_end, x_start...)."""
        return await _run(hub.call, target, "list_members", {"path": path})

    @mcp.tool(annotations=READ)
    async def read_values(paths: list[str], properties: list[str], phases: list[str] | None = None,
                          target: Target = "input") -> dict:
        """Read several properties of several objects at once. Properties may be dotted ("Deform.MaxSteps").
        With `phases`, reads staged (phase-dependent) values in each listed phase, e.g. paths=["Plate_1"],
        properties=["Active", "Material"], phases=["Phase_1", "Phase_2"]; null means not set there (inherited)."""
        return await _run(hub.call, target, "read_values", _args(paths=paths, properties=properties, phases=phases))

    # -- changing the model (Input) ------------------------------------------------------------------

    @mcp.tool(annotations=WRITE)
    async def set_values(changes: list[dict[str, Any]], phase: str | None = None) -> dict:
        """Set any properties, each read back. A change is {"path": "Plate_1", "property": "Material",
        "value": {"ref": "PlateMat_2"}, "phase": "Phase_3"}; property may be dotted ("Deform.MaxSteps");
        objects are given as {"ref": name}. With a phase (per change or for all), the staged value in that
        phase is set; without, the plain property. Covers phase settings, material assignment, loads,
        water conditions, flow boundaries (Behaviour, Distribution, Href, h_start/h_end...), material
        parameters. A note says when a value is not used by the object's Behaviour/Distribution there.
        Failures are reported per change, the rest still applies."""
        return await _run(hub.call, "input", "set_values", _args(changes=changes, phase=phase))

    @mcp.tool(annotations=WRITE)
    async def set_active(objects: list[str], phases: list[str], active: bool = True) -> dict:
        """Activate (or deactivate) objects in phases, PLAXIS's activate/deactivate. A geometric object
        (line, polygon) switches all features on it. Reads Active back per phase."""
        return await _run(hub.call, "input", "set_active", {"objects": objects, "phases": phases, "active": active})

    @mcp.tool(annotations=WRITE)
    async def create(kind: str, points: list[Any] | None = None, on: list[str] | None = None,
                     x: float | None = None, thickness: float | None = None,
                     side: Literal["positive", "negative"] | None = None, material_type: str | None = None,
                     name: str | None = None, material: str | None = None,
                     properties: dict[str, Any] | None = None) -> dict:
        """Create one object. kind: point, line, polygon (points: [[x, y], ...] or point names);
        borehole (x); soil_layer (thickness); plate, geogrid, embedded_beam, anchor (node-to-node),
        interface (side), line_load, line_displacement (on existing lines, or new points);
        fixed_end_anchor, point_load (on a point); water_level (points); material (material_type: soil,
        plate, anchor, geogrid, embedded_beam; properties such as {"Identification": "Wall", "EA": 1e7}).
        Optional name, material (to assign) and properties (set on the new object). The right mode is
        entered by itself."""
        return await _run(hub.call, "input", "create",
                          _args(kind=kind, points=points, on=on, x=x, thickness=thickness, side=side,
                                material_type=material_type, name=name, material=material, properties=properties))

    @mcp.tool(annotations=WRITE)
    async def create_tunnel(center: list[float], radius: float | None = None, shape: str = "circular",
                            lining: list[Literal["plate", "positive_interface", "negative_interface",
                                                 "contraction"]] | None = None,
                            material: str | None = None, name: str | None = None,
                            cross_section: dict[str, Any] | None = None) -> dict:
        """Create a tunnel centred at `center` [x, y] (circular: `radius` in m) with its lining on every
        segment: by default plate, positive and negative interfaces and a contraction (pass `lining` to choose;
        `material` = the lining plate's material). Generates it and answers the model features (Plate_n,
        PositiveInterface_n, NegativeInterface_n, LineContraction_n), centre, box and radius. Other shapes:
        `shape` and `cross_section` properties of PLAXIS's tunnel cross-section (check with list_tunnels)."""
        return await _run(hub.call, "input", "create_tunnel",
                          _args(center=center, radius=radius, shape=shape, lining=lining, material=material,
                                name=name, cross_section=cross_section))

    @mcp.tool(annotations=READ)
    async def list_tunnels() -> dict:
        """The model's tunnels: centre, size, shape, radius, the lining features on each segment and the model
        features (Plate_n, LineContraction_n ...) of the lining. Switches PLAXIS Input to structures mode
        (tunnels are listed only there); other tools switch back as needed."""
        return await _run(hub.call, "input", "list_tunnels", {})

    @mcp.tool(annotations=WRITE)
    async def create_phase(reference_phase: str | None = None, position: Literal["after", "before"] = "after",
                           identification: str | None = None) -> dict:
        """Add a phase starting from reference_phase (default: the last one), or insert one before it (the
        reference phase then starts from the new one). The new phase inherits everything; change only what
        differs."""
        return await _run(hub.call, "input", "create_phase",
                          _args(reference_phase=reference_phase, position=position, identification=identification))

    @mcp.tool(annotations=DESTRUCTIVE)
    async def delete_phase(phase: str, reparent_children_to: str | None = None) -> dict:
        """Delete a phase. If other phases start from it, give reparent_children_to (they are moved first)."""
        return await _run(hub.call, "input", "delete_phase",
                          _args(phase=phase, reparent_children_to=reparent_children_to))

    @mcp.tool(annotations=WRITE)
    async def set_mode(mode: Literal["soil", "structures", "mesh", "flow_conditions", "staged_construction"],
                       phase: str | None = None) -> dict:
        """Switch PLAXIS Input's mode; with phase (staged construction), show that phase. Other tools switch
        mode by themselves when they need to."""
        return await _run(hub.call, "input", "set_mode", _args(mode=mode, phase=phase))

    @mcp.tool(annotations=WRITE)
    async def copy_staging(from_phase: str, to_phases: list[str], kinds: list[str] | None = None,
                           objects: list[str] | None = None, dry_run: bool = False, fill_inherited: bool = False,
                           wait_seconds: float = 30) -> dict:
        """Make phases match another phase's staging: Active, materials, water conditions, flow boundaries,
        loads, anchors' prestress... (kinds: soil, global_water, flow_model_bc, deformation_bc,
        water_conditions, flow_bc, interface, line_load, point_load, line_displacement, plate,
        line_contraction, anchor,
        embedded_beam, geogrid; default all). global_water is the phase's global water level,
        flow_model_bc / deformation_bc the model boundaries (GroundwaterFlow / Deformations BoundaryXMin...). Flow boundaries
        and line loads include their Distribution and start/end values. objects limits it to some objects.
        dry_run lists what would change. Every write is read back. Runs as a job."""
        return _job_outcome(await _run(hub.run_job, "input", "copy_staging",
                                       _args(from_phase=from_phase, to_phases=to_phases, kinds=kinds,
                                             objects=objects, dry_run=dry_run, fill_inherited=fill_inherited),
                                       wait_seconds))

    @mcp.tool(annotations=READ)
    async def compare_phases(phase_a: str, phase_b: str, kinds: list[str] | None = None,
                             objects: list[str] | None = None, wait_seconds: float = 30) -> dict:
        """What differs between two phases: staged values that apply in each (own or inherited, same kinds
        as copy_staging) and the phase settings (calculation type, pore pressures, Deform settings...)."""
        return _job_outcome(await _run(hub.run_job, "input", "compare_phases",
                                       _args(phase_a=phase_a, phase_b=phase_b, kinds=kinds, objects=objects),
                                       wait_seconds))

    @mcp.tool(annotations=DESTRUCTIVE)
    async def run_command(command: str, path: str = "", arguments: list[Any] | None = None,
                          target: Target = "input") -> dict:
        """Run any PLAXIS command on an object (or on the model when path is empty), for what no other tool
        covers, e.g. command="setglobalwaterlevel", arguments=[{"ref": "BoreholeWaterLevel_1"},
        {"ref": "Phase_2"}]. Objects as {"ref": name}. list_members shows an object's commands."""
        return await _run(hub.call, target, "run_command", _args(command=command, path=path, arguments=arguments))

    # -- mesh and calculation (Input) ------------------------------------------------------------------

    @mcp.tool(annotations=WRITE)
    async def generate_mesh(element_size_factor: float | None = None, enhanced_refinement: bool | None = None,
                            wait_seconds: float = 30) -> dict:
        """Generate the mesh (PLAXIS's relative element size factor and enhanced refinements are optional).
        Runs as a job; the result gives the element and node count."""
        return _job_outcome(await _run(hub.run_job, "input", "generate_mesh",
                                       _args(element_size_factor=element_size_factor,
                                             enhanced_refinement=enhanced_refinement), wait_seconds))

    @mcp.tool(annotations=WRITE)
    async def calculate(phases: list[str] | None = None, parent_check: Literal["strict", "off"] = "strict",
                        wait_seconds: float = 20) -> dict:
        """Calculate phases (default: those marked for calculation), one at a time in chain order. A phase
        whose previous phase has no valid results is skipped (parent_check="strict"). Runs as a job:
        job_status shows the phase being calculated with live progress (step, SumMstage, errors) and, per
        finished phase, PLAXIS's own result and log. cancel_job stops before the next phase (the running
        phase can only be stopped with Stop in PLAXIS). Save afterwards to keep the results."""
        return _job_outcome(await _run(hub.run_job, "input", "calculate",
                                       _args(phases=phases, parent_check=parent_check), wait_seconds))

    @mcp.tool(annotations=READ)
    async def calculation_log(phases: list[str] | Literal["failed", "all"] = "failed") -> dict:
        """Why phases failed or what they reached: state, LogInfo, PLAXIS's own log record (ErrorCode,
        ErrorMsg, StepsCount) and Reached (SumMstage, SumMsf; flags phases that stopped short)."""
        return await _run(hub.call, "input", "calculation_log", {"phases": phases})

    @mcp.tool(annotations=WRITE)
    async def open_results(phase: str | None = None, wait_seconds: float = 45) -> dict:
        """Open a calculated phase (default: the last calculated one) in PLAXIS Output, as Input's View
        calculation results does. Output starts with its scripting server on when it is not running; the
        output side is then connected. Save first: Output reads the saved results."""
        def run() -> dict:
            closed = hub.close_output_project()  # a fresh model plot for the project (see Hub.close_output_project)
            view = hub.run_job("input", "open_results", _args(phases=[phase] if phase else None), wait_seconds)
            if closed:
                view["output_project_closed_first"] = True
            if view.get("state") == "done":
                result = view.get("result") or {}
                expect = None
                if result.get("project"):
                    expect = "%s - Calculation results, %s [%s]" % (result["project"], result.get("identification"),
                                                                    result.get("phase"))
                view["output"] = hub.connect_output_after_view(expect_view=expect)
            return view
        return _job_outcome(await _run(run))

    # -- results (Output) ---------------------------------------------------------------------------------

    @mcp.tool(annotations=READ)
    async def list_result_types(group: str | None = None, contains: str | None = None) -> dict:
        """Result groups (Plate, NodeToNodeAnchor, EmbeddedBeam, Soil, Interface...) or, with group, its result
        types (e.g. Plate.M2D, Plate.MEnvelopeMax2D, Soil.Utot, Soil.SigxxE); contains filters by name."""
        return await _run(hub.call, "output", "list_result_types", _args(group=group, contains=contains))

    @mcp.tool(annotations=READ)
    async def get_results(result_types: list[str], phase: str | None = None, phases: list[str] | None = None,
                          objects: list[str] | None = None, step: str | int | None = None,
                          location: Literal["node", "stresspoint", "element", "materialpoint"] = "node",
                          at: list[Any] | None = None, along: list[list[float]] | None = None, points: int = 21,
                          offset: int = 0, limit: int = 300, summary_only: bool = False,
                          relative_to: str | None = None) -> dict:
        """Results from PLAXIS Output, one result group per call (e.g. ["Plate.Nx2D", "Plate.Q2D", "Plate.M2D"]).
        - one phase: values per node (with X, Y) of objects ("Plate_1", "NodeToNodeAnchor_*") or of all of
          that kind, with min/max (and where) in `summary`; paged rows; summary_only skips the rows.
        - several phases: min/max per phase and the envelope over them (with the phase of each extreme).
        - at [x, y] (or a list of points), or along [[x1, y1], [x2, y2]] with `points`: values at points
          (soil results; null where there is no soil). Along a line each phase also gets `integral` (trapezoidal,
          e.g. the settlement trough area in m3/m for Soil.Uy); relative_to="<phase>" gives values minus that
          phase's, relative_to="previous" each phase minus its own previous phase (the trough increment of each
          tunnel; a phase that resets displacements to zero is given as it is, its values being its own increment).
          An explicit relative_to across a phase that resets displacements mixes two zero points. `ends` gives
          the values at both ends of the line; `edge_warning` says when that offset is a noticeable share of the
          integral.
        Output names whole structures (Input's Plate_1_1... are Plate_1): list_structures shows them.
        step: "last", a step number or name (only stored steps have results). Phases without results are refused
        rather than read as zeros."""
        common = dict(result_types=result_types, objects=objects, step=step, location=location, at=at,
                      along=along, points=points, offset=offset, limit=limit, summary_only=summary_only or None)
        wanted = phases or ([phase] if phase else [])

        def tree() -> tuple[dict, dict]:
            """Input's phase tree {phase: previous} and reset flags {phase: bool}: Output's phases know neither."""
            listing = hub.call("input", "list_phases", {})
            previous = {row.get("name"): row.get("previous_phase") for row in listing.get("phases", [])}
            names = [n for n in previous if n]
            resets = hub.call("input", "read_values", {"paths": names,
                                                       "properties": ["Deform.ResetDisplacementsToZero"]})
            reset = {row.get("path"): (row.get("values") or {}).get("Deform.ResetDisplacementsToZero") is True
                     for row in resets.get("rows", [])}
            return previous, reset

        if relative_to != "previous":
            def explicit() -> dict:
                result = hub.call("output", "get_results",
                                  _args(phase=phase, phases=phases, relative_to=relative_to, **common))
                if not relative_to or hub.output_shows_other_project():
                    return result
                try:
                    previous, reset = tree()
                except Exception:
                    return result  # Input not reachable: the tool description's caution stands
                crossing, unrelated = [], []
                for name in wanted:
                    current, path = name, []
                    while current and current != relative_to:
                        path.append(current)
                        current = previous.get(current)
                    if current != relative_to:
                        unrelated.append(name)
                    elif any(reset.get(p) for p in path):
                        crossing.append(f"between {relative_to} and {name}, "
                                        f"{', '.join(p for p in path if reset.get(p))} resets displacements to zero")
                warnings = []
                if crossing:
                    warnings.append("The difference mixes two zero points: " + "; ".join(crossing) +
                                    ". Use relative_to=\"previous\" or a phase after the reset.")
                if unrelated:
                    warnings.append(f"{relative_to} is not before {', '.join(unrelated)} in the phase tree, so the "
                                    f"difference is not an increment of that phase. Use one of its earlier phases "
                                    f"(or relative_to=\"previous\").")
                if warnings and isinstance(result, dict):
                    result["relative_warning"] = " ".join(warnings)
                return result
            return await _run(explicit)

        def per_phase() -> dict:
            shown = hub.output_shows_other_project()
            if shown:
                raise ToolError(f"PROJECT_MISMATCH: Output shows '{shown}', but relative_to=\"previous\" takes the "
                                f"phase tree from the project open in Input, which is another one. Open the same "
                                f"project in both, or give relative_to=<phase>.")
            previous, reset = tree()
            tables = []
            for name in wanted:
                if reset.get(name):
                    # its displacements already count from zero at its start: they are its own increment
                    table = hub.call("output", "get_results", _args(phase=name, **common))
                    table["relative_to"] = None
                    table["relative_note"] = (f"{name} resets displacements to zero: its values are already its own "
                                              f"increment (nothing subtracted).")
                    tables.append(table)
                    continue
                if not previous.get(name):
                    raise ToolError(f"NOT_FOUND: Input has no previous phase for {name!r} (relative_to=\"previous\" "
                                    f"reads the phase tree from the project open in Input; give relative_to=<phase>).")
                tables.append(hub.call("output", "get_results",
                                       _args(phase=name, relative_to=previous[name], **common)))
            if len(tables) == 1:
                return tables[0]
            return {"phases": tables, "relative_to": "previous (each phase's previous phase, from Input)"}
        return await _run(per_phase)

    @mcp.tool(annotations=READ)
    async def list_steps(phase: str | None = None, phases: list[str] | Literal["all"] | None = None,
                         offset: int = 0, limit: int = 0) -> dict:
        """One phase's steps (first and last, or a page with limit) with reached values (SumMstage, SumMsf...),
        or for several phases ("all") their step count, results and whether they stopped short (incomplete)."""
        return await _run(hub.call, "output", "list_steps", _args(phase=phase, phases=phases, offset=offset,
                                                                  limit=limit))

    @mcp.tool(annotations=READ)
    async def get_curve(x: str, y: str, phases: list[str] | Literal["all"] = "all", point: str | None = None,
                        coords: list[float] | None = None, max_points: int = 2000) -> dict:
        """A curve over the calculation steps, e.g. x="Soil.Utot" at a point, y="SumMstage" (or "SumMsf" for a
        safety analysis). Each axis is "Step", a reached value (SumMstage, SumMsf, SumMweight, ForceX, ForceY,
        Time, Pmax...) or a result type at a curve point (point) or coordinates (coords)."""
        return await _run(hub.call, "output", "get_curve", _args(x=x, y=y, phases=phases, point=point, coords=coords,
                                                                 max_points=max_points))

    @mcp.tool(annotations=READ)
    async def list_structures(phase: str | None = None, kinds: list[str] | None = None) -> dict:
        """The structures in Output (plates, anchors, embedded beams, geogrids, interfaces) with their extent,
        node count and orientation in a phase (default: the last with results); inactive ones listed apart."""
        return await _run(hub.call, "output", "list_structures", _args(phase=phase, kinds=kinds))

    @mcp.tool(annotations=WRITE)
    async def export_results(kind: Literal["table", "structures", "anchors"], phases: list[str] | Literal["all"],
                             folder: str = "exports", objects: list[str] | None = None,
                             result_types: list[str] | None = None,
                             quantities: list[Literal["forces", "displacements"]] | None = None,
                             combined: bool = False, prefix: str = "export", overwrite: bool = False,
                             wait_seconds: float = 30) -> dict:
        """Write results to CSV in the working directory (folder is relative to it).
        - table: any result_types of one group, for objects (or all of that kind), all phases in one file.
        - structures: PLAXIS's structure tables per phase x structure x quantity (forces: N, Q, M with PLAXIS's
          envelopes; displacements: ux, uy, utot), or combined into one file per quantity, plus a min/max per
          phase and the envelope over the phases (with the phase of each extreme).
        - anchors: X, Y, N of every anchor in each phase.
        Phases without results are skipped, never written as zeros. Runs as a job."""
        target_folder = _checked(ws.writable, folder)
        return _job_outcome(await _run(hub.run_job, "output", "export_results",
                                       _args(kind=kind, phases=phases, folder=str(target_folder), objects=objects,
                                             result_types=result_types, quantities=quantities,
                                             combined=combined or None, prefix=prefix, overwrite=overwrite or None),
                                       wait_seconds))

    # -- plots (Output) ---------------------------------------------------------------------------------

    @mcp.tool(annotations=READ)
    async def list_plots() -> dict:
        """Output's plots with what each shows (result type, plot type, phase, step, scale)."""
        return await _run(hub.call, "output", "list_plots", {})

    @mcp.tool(annotations=WRITE)
    async def create_plot(kind: Literal["structure", "cross_section", "structural_forces"],
                          objects: list[str] | None = None, start: list[float] | None = None,
                          end: list[float] | None = None, base_plot: str = "Plot_1") -> dict:
        """A new plot in Output: structure (of objects, for Plate/anchor results), cross_section (start, end on
        base_plot) or structural_forces. Scripting cannot close plots."""
        return await _run(hub.call, "output", "create_plot", _args(kind=kind, objects=objects, start=start, end=end,
                                                                   base_plot=base_plot))

    @mcp.tool(annotations=WRITE, structured_output=False)
    async def export_plot(plot: str = "Plot_1", phase: str | None = None, step: str | int | None = None,
                          result_type: str | None = None, plot_type: str | None = None,
                          scale_factor: float | None = None, zoom: Any = None, hide: list[str] | None = None,
                          show: list[str] | None = None, frame: dict[str, bool] | None = None, width: int = 1600,
                          height: int = 1000, path: str | None = None, overwrite: bool = False,
                          return_image: bool = True, convert_plot: bool = False) -> list:
        """Export an Output plot as PNG (into the working directory's exports folder unless path is given) and
        show it. Optionally set phase, step, result_type (e.g. "Soil.Utot", "Plate.M2D"), plot_type,
        scale_factor (structure diagrams are scaled to the structures by default), zoom ("full",
        {"box": [[x1, y1], [x2, y2]]}, {"object": "Plate_1"}, {"point": [x, y]}), hide/show objects, frame
        {"legend", "title", "rulers", "axes", "frame", "logo": bool}. The plot is put back afterwards.
        A plot keeps the kind of results it was created with: use create_plot kind="structure" for wall or
        lining diagrams. A structure result_type on the model plot (Plot_1) is refused, because PLAXIS would turn
        it into a structure plot for as long as Output runs (no soil results any more); convert_plot=true allows
        it anyway. Use a landscape size: PLAXIS fits zooms into a landscape window."""
        import json as _json
        import time as _time
        from mcp.server.fastmcp import Image
        file = ws.exports / f"plot_{plot}_{_time.strftime('%Y%m%d_%H%M%S')}.png" if not path else None
        target = _checked(ws.writable, path) if path else file
        if target.suffix.lower() != ".png":
            raise ToolError("INVALID_ARGUMENT: the path must end in .png.")
        if target.exists() and not overwrite:
            raise ToolError(f"FILE_EXISTS: {target} exists; pass overwrite=true.")
        target.parent.mkdir(parents=True, exist_ok=True)
        result = await _run(hub.call, "output", "export_plot",
                            _args(plot=plot, phase=phase, step=step, result_type=result_type, plot_type=plot_type,
                                  scale_factor=scale_factor, zoom=zoom, hide=hide, show=show, frame=frame,
                                  width=width, height=height, path=str(target), convert_plot=convert_plot), 55)
        content: list = []
        if return_image and target.is_file():
            content.append(Image(path=target))
        content.append(_json.dumps(result, indent=1))
        return content

    # -- checks (Input) -----------------------------------------------------------------------------------

    @mcp.tool(annotations=READ)
    async def check_model(check: Literal["phase_chain", "design_approach"],
                          phases: list[str] | Literal["all"] = "all", kinds: list[str] | None = None,
                          max_differences: int = 25, wait_seconds: float = 30) -> dict:
        """Checks of the Input model.
        - phase_chain: each phase's staging against its previous phase (values that apply, own or inherited):
          what changes per phase, by kind (the global water level and model boundaries included), and phases
          that look staged from the wrong parent; max_differences listed per phase (0: counts only). Water
          values are skipped for phases that take pore pressures from the previous phase. water_check names
          the phases where water looks wrong: active clusters set Dry, dug clusters left wet, Head boundaries off their level or
          under active soil, excavation surfaces without a head or with an old one left on above. Runs as a job (slow on big
          models: roughly 10-20 ms per value and phase; e.g. 5 phases x 1,800 values took 100 s).
        - design_approach: partial factors of each design approach, which phases use one, whether factors
          above 1 have material links (PLAXIS cannot report links: only those made with factor_links are
          known), a C2-like model without reduced strengths, active loads without a load factor label."""
        if check == "phase_chain":
            return _job_outcome(await _run(hub.run_job, "input", "check_model",
                                           _args(check=check, phases=phases, kinds=kinds,
                                                 max_differences=max_differences), wait_seconds))
        return await _run(hub.call, "input", "check_model", {"check": check})

    @mcp.tool(annotations=WRITE)
    async def factor_links(design_approach: str | None = None, set: dict[str, Any] | None = None) -> dict:
        """Design approaches' material and load factors and the material links made through this server.
        With set={"label": "MaterialFactorLabel_2", "materials": "all_soils" or [names], "parameters":
        ["cRef", "phi"], "dry_run": false} (and design_approach), link those parameters to the factor label.
        The links are recorded in the project (save it); PLAXIS cannot list or remove links itself."""
        return await _run(hub.call, "input", "factor_links", _args(design_approach=design_approach, set=set))

    # -- jobs ---------------------------------------------------------------------------------------

    @mcp.tool(annotations=READ)
    async def job_status(job_id: str | None = None, target: Targets = "both", wait_seconds: float = 0) -> dict:
        """A background job's state, progress and (when done) its result. Without job_id: the recent jobs of
        the targeted programs. wait_seconds waits up to that long (max 50) for the job to end."""
        if job_id:
            def one() -> dict:
                program = hub.find_job(job_id) if target == "both" else target
                return hub.wait_job(program, job_id, wait_seconds)
            return _job_outcome(await _run(one))

        return await _run(hub.list_jobs, target)

    @mcp.tool(annotations=WRITE)
    async def cancel_job(job_id: str) -> dict:
        """Ask a background job to stop at its next safe point (for a calculation: PLAXIS's own stop)."""
        def cancel() -> dict:
            program = hub.find_job(job_id)
            return hub.call(program, "cancel_job", {"job_id": job_id})
        return await _run(cancel)

    return mcp
