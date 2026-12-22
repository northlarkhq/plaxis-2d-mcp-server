# Checklists

Run these with read-only tools and report the result as a table: passed / check this / blocking. Do not fix anything without the user's go-ahead.

## Before calculating

1. **Model and mesh**: `project_info` shows a mesh generated after the last geometry change. Ask the user whether they edited the model by hand in PLAXIS since (the tools cannot see that).
2. **Phase tree** (from `read_values` on `PreviousPhase`):
   - every phase's parent exists and is the intended previous stage; no stage is skipped;
   - branches (accidental cases, safety phases, alternatives) start from the intended stage;
   - identifications describe what each phase does.
3. **Chain**: `check_model(check="phase_chain", phases=[changed phases] or "all")`. Each phase's differences against its parent match its name; nothing reverts (backfill to original soil, removed strut back on, excavated soil back on); no phase flagged as staged from a suspect parent. Water differences in phases using pressures from the previous phase are ignored and fine, except an active cluster set Dry (`water_check` names it). Each phase also lists `settings_changed` (pore pressure type, displacement reset ...) against its parent; a prestress shows as `(not used)` in phases where `AdjustPrestress` is false, which is normal after the install phase.
4. **Calculation settings**:
   - initial phase: K0 procedure (or gravity loading where K0 is not appropriate);
   - construction phases: Plastic (or Consolidation where time matters);
   - safety phases: Safety, children of the stage checked, nothing continues from them;
   - pore pressure type per phase matches the water approach.
5. **Activation table** (`read_values(paths=[structures], properties=["Active"], phases=[...])`): each strut/anchor on from its installation phase to its removal phase; each accidental branch misses exactly the support it names; report elements that are never active.
6. **Prestress**: `AdjustPrestress` true and a `PrestressForce` of sensible sign and size in each installation phase; false afterwards unless intended. Prestress is a design decision: in a model you are checking, report missing prestress; do not add it unless asked.
7. **Excavated clusters**: inactive, and their water conditions Dry (or otherwise consistent) in the same phase and later; `Active` not switched back on by a water condition change.
8. **Water below the excavation**: no active cluster at or below a phase's excavation level is Dry, and each excavation phase has an active head boundary on its excavation surface at that level (the phase chain check's `water_check` names the phases; their entries hold `active_dry_clusters`, `excavated_clusters_not_dry`, `head_not_at_segment_level`, `head_inside_active_soil`, `no_head_at_excavation_level`, `head_covers_part_of_excavation`, `head_above_excavation_level`; it looks only at horizontal head boundaries: read `list_objects(kind="flow_bc", phase=<phase>)` for sloping or vertical ones); for each excavation phase `compare_phases(<parent>, <phase>, kinds=["soil", "water_conditions", "flow_bc", "flow_model_bc"])` (against the last phase that calculated pore pressures when the parent uses pressures from the previous phase) shows only the newly excavated clusters going inactive and Dry, and the excavation-surface head at the new level (see staged-construction-and-water.md).
9. **Water**: global water level, cluster water conditions and flow boundaries (Active, Behaviour, Distribution, Href or h_start/h_end) match each phase's excavation level and dewatering; walls' interfaces in flow are consistent with the intended cut-off.
   - Every active Head boundary whose two ends sit at different ground or water levels uses `"Start/end values"`, with `h_start`/`h_end` matching the levels at its `start` and `end` points (`list_objects(kind="flow_bc", phase=...)`). A constant `Href` on such a segment is a blocking finding.
10. **Materials**: no feature without a material; staged material changes (backfill, long-term stiffness, treated ground) in the right phases; drainage types match the analysis (drained/undrained); plate `w`, `EA`, `EI` and anchor `EA`, `LSpacing` plausible.
11. **Design approach** (`check_model(check="design_approach")`): the intended approach on the intended phases, none on the initial phase; factors as in the design basis; strength parameters linked to their labels (confirm hand-made links with the user); variable loads labelled in factored phases. An empty factor list means the table was not read, not that there are no factors (golden rule 12): read the rows before reporting.
12. **Numerical control**: default iteration parameters unless a documented exception; `ShouldCalculate` true only on the phases to run.

## After calculating

1. Every phase run ended calculated. For each failed or stopped phase report PLAXIS's message, the step reached and the reached SumMstage (`calculation_log`, `list_steps`), and what you suggest; change settings only as agreed (see `modelling-practice.md`, "Numerical control").
2. Phases reported as calculated but with SumMstage below 1 (`incomplete`): state the value; do not call them OK.
3. Phases that were skipped (parent without valid results) or that were re-parented: calculate them in chain order before using any result downstream.
4. Safety phases: reached SumMsf, and that it levelled off (`get_curve`).
5. Save the project (closing the project in Output first if the save is incomplete).
6. Plausibility of results: wall deflection shape and magnitude, strut forces increasing as expected with excavation, no unexpected jumps between consecutive stages, factored cases giving larger effects than unfactored ones.
7. Report results in tables with units, phase identification and `Phase_n`, structure names (Output) with their position, and whether values are factored.
