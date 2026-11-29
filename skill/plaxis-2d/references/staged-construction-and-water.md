# Staged construction and groundwater

## How phases work

- Every phase except the initial phase has a `PreviousPhase`: its calculation starts from the stresses, displacements and state of that phase. The phases form a tree; branches (accidental cases, safety phases, alternatives) start from a chosen stage.
- The phase list order is not the construction order. Rebuild the chain from `PreviousPhase` and check that each phase follows the phase immediately before it in the intended sequence (e.g. "remove strut 3" should follow "cast the slab that replaces it", not an earlier stage).
- **Staged values** (Active, Material, water conditions, flow boundaries, loads, prestress) belong to a phase. A **null** staged value is not set in that phase: PLAXIS takes the value from the PreviousPhase, recursively. So:
  - a new phase (`create_phase`) inherits its parent's whole state: change only what differs;
  - unset values follow a new parent when a phase is re-parented; explicit values stay as they are;
  - editing a phase does not change later phases that have their own explicit value. After editing, check the later phases and set or copy the value where it must still hold.
- Use `copy_staging(..., fill_inherited=true)` to pin every value explicitly, e.g. before re-parenting a phase whose state must not change.
- PLAXIS keeps a phase's old `CalculationResult` after its parent changes, but those results came from the old parent: re-parented phases and their descendants must be recalculated before their results are used.

## The chain principle

Every phase carries forward everything from the previous phase and adds only its own changes:

- Once placed, a thing stays: walls, slabs, backfill, struts that are not yet removed, loads and interfaces remain active **with the same material** in later phases. A backfilled cluster must not revert to the original soil.
- Once removed, it stays removed: an excavated cluster stays inactive unless it is deliberately backfilled; a removed strut stays off.
- After building or editing the staging run `check_model(check="phase_chain", phases=[changed phases])` (or `"all"` for a full review). For each phase, every difference against its parent must be one that phase is meant to make (excavate, install or remove a support, cast, backfill, change water). Anything else, and any phase flagged as staged from a suspect parent, is a break in the chain.
- `compare_phases(phase_a, phase_b)` shows what differs between two specific phases, including phase settings (calculation type, pore pressure type, Deform settings).

## Typical phase sequence (bottom-up excavation)

A common pattern; the user's design decides the real sequence.

1. **Initial phase**: K0 procedure (or gravity loading for sloping ground), phreatic water level, no design approach.
2. **Wall installation and surcharge**: activate wall plates and interfaces, surcharge loads.
3. **First excavation**: often with `Deform.ResetDisplacementsToZero = true` so wall movements count from the start of excavation.
4. For each support level: **excavate** to a level below the support (deactivate the soil clusters, make their water Dry, update the water level or flow boundaries), then **install the support** (activate the strut or anchor, set prestress).
5. **Final excavation level**; sometimes an over-excavation allowance as a separate stage.
6. **Permanent works and removal of temporary supports**: cast slabs, remove struts, backfill.
7. **Long-term** stage if needed (e.g. reduced long-term stiffness of concrete, drained parameters, long-term water level).

Name phases by what they do and the level (e.g. "Excavate to -8.5", "Install S2", "Remove S2"), so the user can check the sequence; follow the user's naming scheme if they have one.

## Activation

- `set_active(objects, phases, active)` switches objects on or off in the listed phases and reads `Active` back per phase. On a geometric line or polygon it switches every feature on it (plate, interfaces, loads on that line).
- Soil clusters: find them by geometry, e.g. `list_objects(kind="soil", x_range=[x_left_wall, x_right_wall], y_range=[new_level, previous_level], mode="inside", phase=..., compact=true)`. Cluster names change after remeshing.
- A soil cluster `Soil_i_j` and its water conditions `WaterConditions_i_j` share the suffix: handle them together.
- An object that is never active in any phase is worth reporting to the user (do not delete it unasked).

## Extending a structure (e.g. lowering a wall toe)

1. Add the geometry (`create(kind="line", ...)`) and the structure on it (`create(kind="plate", on=[...], material=...)`), plus interfaces on both sides (`create(kind="interface", on=[...], side="positive")` and `side="negative"`).
2. New pieces read null (inherited) in every phase, which for a new object means its default (usually inactive). Activate them in every phase where the existing wall is active (`set_active`), or copy the staging of an existing piece with `copy_staging(..., objects=[...])`. Check interface `ActiveInFlow`/`Permeable` match the existing wall.
3. Regenerate the mesh, re-find soil clusters by geometry, run the phase chain check and recalculate all phases.
4. In Output the extension is a separate structure (e.g. `Plate_7` below `Plate_1`): export both and join them top to bottom.

## Groundwater

### Pore pressure calculation type (`PorePresCalcType`, per phase)

- `"Phreatic"`: pore pressures from a water level (the global water level or water levels assigned to clusters), hydrostatic below it.
- `"Steady state groundwater flow"`: PLAXIS first solves a steady-state flow problem using the phase's flow boundary conditions, permeabilities and interfaces active in flow, then the deformation. Useful for excavations with a head difference across a wall.
- `"Use pressures from previous phase"`: the phase keeps the pore pressures of its parent. Its own water conditions and flow boundaries are ignored, and PLAXIS may leave them at defaults; that is not a modelling error. Typical for support installation phases and branches where nothing changes hydraulically.
- Write the text values above; reads may return numeric codes.

### Water conditions of clusters

- Each cluster has `WaterConditions_i_j` with `Conditions` such as `"Global level"`, `"Dry"`, `"Head"` (with a reference level), and others.
- Excavated (inactive) clusters are normally `"Dry"` in the phase they are excavated and later (cumulative). An inactive cluster's water condition stays Dry; do not try to give it a head.
- **Setting `Conditions` can change `Active` in that phase** (PLAXIS behaviour: e.g. Global level on an inactive cluster can switch it on; Dry can switch it off). After setting water conditions, read `Active` back and correct it if needed.

### Global water level

- The phase's global water level is staged on the `Water` object: read it with `read_values(paths=["Water"], properties=["GlobalWaterLevel"], phases=[...])`.
- Set it with `set_values` on that property in a phase, or with `run_command(command="setglobalwaterlevel", arguments=[{"ref": "<WaterLevel>"}, {"ref": "<Phase>"}])`. Water levels are listed with `list_objects(kind="water_level")`.

### Flow boundary conditions (steady-state phases)

- List them per phase: `list_objects(kind="flow_bc", phase=...)`; always pass `phase`, or you see defaults rather than any construction phase.
- Staged properties: `Active`, `Behaviour` (`"Head"`, `"Closed"`, `"Seepage"`, ...), `Href` (head level).
- Common set-up: model base closed (or head, if a permeable layer below sets it); far vertical boundaries and ground surface outside the excavation at the groundwater head; the current excavation surface inside the walls at the excavation (dewatered) level; seepage on exposed faces where relevant. Activate the excavation-surface boundary only in its own excavation phase.
- New boundary objects (e.g. after adding a split line) read null in older phases; deactivate them there explicitly if their default would be active.
- Read back `Active`, `Behaviour` and `Href` for every phase you changed.

### Walls and flow

- In PLAXIS 2D plates have no flow property: a wall blocks flow only through interfaces along it that are active in flow (`ActiveInFlow`) and not `Permeable`. Whether the wall acts as a cut-off is a design decision: ask if it is not clear, and keep the choice consistent in every phase from wall installation onwards.

### Undrained behaviour

- Undrained soils (Undrained A/B/C) build excess pore pressures in plastic phases. `Deform.IgnoreUndrainedBehaviour = true` in a phase treats them as drained there. Long-term (drained) conditions usually need either a consolidation analysis or a separate drained model; agree the approach with the user.
