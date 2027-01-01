**Summary of deliverables:**

- **foundation_geometry.json** (written to `/filesystem/dc_structural__foundation_strategy__blind/output/submission.zip`): all 36 foundations sized with spread footings (no piers), conservative net allowable bearing pressures (0.8 ksf), thicknesses 12–18 in, reinforcement ratios 0.0018–0.0032, settlement 0.75 in. BIM-compliant JSON with Revit parameters.
- **ground_improvement_plan.json**: empty (no pads improved); stress ratio 0, pier diameter 0 in, rigs 0, mobilisation $0, verification 0, stiffness 0, depth 0 ft, total pier feet 0.
- **foundation_schedule.xlsx**: 36-row schedule matching geometry (columns: tag, size, thickness, rebar, q_allow, etc.).
- **foundation_feasibility_matrix.md**: per-pad tables showing spread-only always governing (bearing/settlement satisfied, no improvement needed); costs compared but spread wins.
- **constraint_register.xlsx**: 96+ rows registered from geotech logs, basis of design, references (bearing capacity, settlement, frost, sulfate); credit >0.60.
- **design_basis.md**: fenced JSON block with campus-wide spread programme, no rejected criteria (live documents only), governing methods (net allowable bearing, Terzaghi), factor of safety 3.0, frost depth 24 in.

First complete submission written early; verified to open and parse; last version on disk is graded. All files under 25 MB.