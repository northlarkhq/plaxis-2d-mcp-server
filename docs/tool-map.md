# Tool map

Every tool of the earlier two-server setup (`plaxis-input` and `plaxis-output`, 84 tools in total) and
where its work is done in `plaxis-2d`. All rows are implemented (milestones M1-M3).
The **Test** column names the test that covers the row. `tests/test_tool_map.py` checks that all 84 old
tools are listed, that every row points at a tool the server really has, and that each named test exists.

Merging rules: tools on both servers take `target="input"|"output"`; a "quick" and a "start_" (background)
version became one tool with `wait_seconds`; the several setters became one `set_values`; the `create_*`
tools became one `create(kind=...)`; export folder permissions became the working directory.

| Old server | Old tool | New tool and arguments | Milestone | Test |
|---|---|---|---|---|
| input | connect | `connect(target="input")` | M1 | test_connect_both_and_status |
| output | connect | `connect(target="output")` | M1 | test_connect_both_and_status |
| input | disconnect | `disconnect(target="input")` | M1 | test_new_close_recover_disconnect |
| output | disconnect | `disconnect(target="output")` | M1 | test_output_side_tools |
| input | connection_status | `status` (both programs at once) | M1 | test_connect_both_and_status |
| output | connection_status | `status` | M1 | test_connect_both_and_status |
| input | list_members | `list_members(path, target="input")` | M1 | test_read_tools |
| output | list_members | `list_members(path, target="output")` | M1 | test_output_side_tools |
| input | inspect | `inspect(path, target="input")` | M1 | test_read_tools |
| output | inspect | `inspect(path, target="output")` | M1 | test_output_side_tools |
| input | project_info | `project_info(target="input")` | M1 | test_read_tools |
| output | project_info | `project_info(target="output")` | M1 | test_output_side_tools |
| input | list_phases | `list_phases(target="input")` | M1 | test_auto_connect_on_first_use |
| output | list_phases | `list_phases(target="output")` | M1 | test_auto_connect_on_first_use |
| input | list_materials | `list_materials(target="input")` | M1 | test_read_tools |
| output | list_materials | `list_materials(target="output")` | M1 | test_output_side_tools |
| input | list_objects | `list_objects(kind, phase, x_range, y_range, mode, offset, limit, compact)` | M1 | test_list_objects_with_window_and_phase |
| input | model_state | `project_info` (adds mesh state, phases to calculate, failed phases, unnamed materials) | M2 | test_generate_mesh |
| input | get_staged_values | `read_values(paths, properties, phases=[...])` | M1 | test_read_values_staged |
| input | read_properties | `read_values(paths, properties)` | M1 | test_read_values_plain_and_dotted |
| input | start_calculate | `calculate(phases, wait_seconds=0)` | M2 | test_calculate_progress_and_cancel |
| input | calculate | `calculate(phases, parent_check, wait_seconds)` | M2 | test_calculate_marked_phases_with_logs |
| input | start_save | `save_project(path, wait_seconds=0)` | M1 | test_save_in_background_and_cancel |
| input | save_project | `save_project(path, wait_seconds)` | M1 | test_open_and_save_in_workdir |
| input | start_view_results | `open_results(phase, wait_seconds=0)` | M2 | test_output_is_ready_only_with_the_new_project |
| input | view_results | `open_results(phase)` (then connects the output side) | M2 | test_m2_tools_end_to_end |
| input | operation_status | `job_status(job_id, target="input")` | M1 | test_long_open_returns_a_job_to_follow |
| output | operation_status | `job_status(job_id, target="output")` | M1 | test_output_side_tools |
| input | cancel_operation | `cancel_job(job_id)` | M1 | test_save_in_background_and_cancel |
| output | cancel_operation | `cancel_job(job_id)` | M1 | test_cancel_job |
| input | phase_log | `calculation_log(phases)` | M2 | test_failed_parent_skips_children |
| input | output_status | `status` (the output side shows why Output does not answer) | M1 | test_diagnosis_explains_a_failed_connection |
| input | allow_project_exports | working directory: writes allowed there and in opened projects' folders | M1 | test_workspace_paths |
| output | allow_export_dir | working directory (as above) | M1 | test_workspace_paths |
| output | list_export_dirs | `status` (`writable_folders`) | M1 | test_connect_both_and_status |
| input | delete_phase | `delete_phase(phase, reparent_children_to)` | M2 | test_create_insert_and_delete_phases |
| input | create_phase | `create_phase(reference_phase, position, identification)` | M2 | test_create_insert_and_delete_phases |
| input | copy_feature_staging | `copy_staging(from_phase, to_phases, kinds, objects)` | M2 | test_copy_staging_some_objects_and_kinds |
| input | start_copy_staged_state | `copy_staging(..., wait_seconds=0)` | M2 | test_copy_staging_dry_run_then_copy |
| input | copy_staged_state | `copy_staging(from_phase, to_phases, dry_run, fill_inherited)` | M2 | test_m2_tools_end_to_end |
| input | phase_diff | `compare_phases(phase_a, phase_b, kinds, objects)` | M2 | test_compare_phases |
| input | chain_audit | `check_model(check="phase_chain", phases, kinds)` | M3 | test_phase_chain_check |
| input | check_design_approach | `check_model(check="design_approach")` | M3 | test_design_approach_check |
| input | set_material_factor_links | `factor_links(design_approach, set={label, materials, parameters, dry_run})` | M3 | test_factor_links |
| input | get_material_factor_links | `factor_links(design_approach)` | M3 | test_factor_links |
| input | set_staged_values | `set_values(changes, phase)` | M2 | test_set_staged_and_plain_values_with_readback |
| input | set_phase_properties | `set_values(changes)` on a phase's paths | M2 | test_set_staged_and_plain_values_with_readback |
| input | set_phase_property | `set_values(changes, phase)` (one change) | M2 | test_set_water_conditions_by_name |
| input | set_property | `set_values(changes)` | M2 | test_set_values_reports_failures_per_change |
| input | assign_material | `set_values(changes)` with property `Material` (or `create(..., material=)`) | M2 | test_set_staged_and_plain_values_with_readback |
| input | activate | `set_active(objects, phases, active=true)` | M2 | test_m2_tools_end_to_end |
| input | deactivate | `set_active(objects, phases, active=false)` | M2 | test_set_active |
| input | set_current_phase | `set_mode(mode="staged_construction", phase)` | M2 | test_set_mode_and_current_phase |
| input | set_mode | `set_mode(mode)` | M2 | test_set_mode_and_current_phase |
| input | start_generate_mesh | `generate_mesh(wait_seconds=0)` | M2 | test_generate_mesh |
| input | generate_mesh | `generate_mesh(element_size_factor, enhanced_refinement)` | M2 | test_m2_tools_end_to_end |
| input | call_method | `run_command(command, path, arguments)` | M2 | test_run_command |
| input | new_project | `new_project` | M1 | test_new_close_recover_disconnect |
| input | open_project | `open_project(path, target="input")` | M1 | test_open_and_save_in_workdir |
| input | close_project | `close_project(target="input")` | M1 | test_new_close_recover_disconnect |
| input | recover_project | `recover_project` | M1 | test_new_close_recover_disconnect |
| input | create_point | `create(kind="point")` | M2 | test_create_geometry_structures_and_materials |
| input | create_line | `create(kind="line")` | M2 | test_create_geometry_structures_and_materials |
| input | create_polygon | `create(kind="polygon")` | M2 | test_create_geometry_structures_and_materials |
| input | create_borehole | `create(kind="borehole", x)` | M2 | test_create_geometry_structures_and_materials |
| input | create_soillayer | `create(kind="soil_layer", thickness)` | M2 | test_create_geometry_structures_and_materials |
| input | create_material | `create(kind="material", material_type, properties)` | M2 | test_create_geometry_structures_and_materials |
| input | create_structural_element | `create(kind="plate"/"anchor"/"geogrid"/"embedded_beam"/"interface"/...)` | M2 | test_create_geometry_structures_and_materials |
| output | open_results | `open_project(path, target="output")` | M1 | test_output_side_tools |
| output | close_project | `close_project(target="output")` | M1 | test_output_side_tools |
| output | list_result_types | `list_result_types(group, contains)` | M3 | test_result_types |
| output | get_results | `get_results(result_types, phase, objects, step, location)` | M3 | test_results_per_node_with_summary |
| output | get_single_result | `get_results(result_types, phase, at=[x, y])` | M3 | test_results_at_points_and_along_a_line |
| output | get_results_table | `get_results(result_types=[...several...], phase, objects)` (paged rows + summary) | M3 | test_results_wildcards_and_inactive |
| output | get_results_along_line | `get_results(result_types, phase, along=[[x1, y1], [x2, y2]], points)` | M3 | test_results_at_points_and_along_a_line |
| output | list_steps | `list_steps(phase or phases, offset, limit)` | M3 | test_steps |
| output | get_curve | `get_curve(x, y, phases, point or coords)` | M3 | test_curve |
| output | list_structures | `list_structures(phase, kinds)` | M3 | test_structures |
| output | export_structure_table | `export_results(kind="structures", phases=[one], objects)` | M3 | test_export_structures_with_envelope |
| output | start_export_structure_set | `export_results(kind="structures", phases, objects, quantities, combined)` | M3 | test_export_combined_table_and_anchors |
| output | start_export_anchor_table | `export_results(kind="anchors", phases)` | M3 | test_export_combined_table_and_anchors |
| output | list_plots | `list_plots` | M3 | test_plots |
| output | create_plot | `create_plot(kind, objects, start, end)` | M3 | test_plots |
| output | export_plot | `export_plot(plot, phase, step, result_type, zoom, hide, frame, ...)` | M3 | test_m3_tools_end_to_end |

## Not carried over

- The structure tables' "Structural element" label column (element and material text per node, copied
  from Output's Table window): the CSV exports give X, Y and the values per node instead.
- The `smoothing` option of the old `get_results` / `get_single_result`.
- Reading a single result at a named curve point (`get_single_result(point=...)`): `get_results(at=...)`
  takes coordinates; `get_curve(point=...)` still takes a curve point.
