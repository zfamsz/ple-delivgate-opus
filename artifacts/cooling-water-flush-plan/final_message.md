**Deliverable summary**

- **Output file**: `/filesystem/final_batch4__mechanical_task5_pcw_flush_mop__blind/output/submission.zip` (created at turn 75; contains all 7 required files)
- **Files inside zip**:
  - `flush_plan.csv` (circuit + stage rows with skid, flow, volume, rinse displacements, discharge, etc.)
  - `chemistry_plan.csv` (treatment rows for CL-100, CL-210, MO-500, PS-330, NB-700, TA-90, PD-45, SA-100 with quantities, target ppm, hold days)
  - `acceptance_matrix.csv` (gate/parameter rows for pH, conductivity, iron, hardness, etc. with thresholds from site specs)
  - `schedule.csv` (activity rows with predecessors, start/finish hours, water draw)
  - `resources.json` (skid_assignment, water_profile, discharge_profile, power_check, chemical_orders, cost.total_usd)
  - `constraint_register.csv` (requirements citing specs, site memos, vendor quote, commissioning checklist)
  - `MOP.md` (narrative + design basis with governing constraint/margin per circuit, safety section)

- **Key results**: All circuits assigned skid(s) + flow/velocity/Reynolds/head (skid head limited by FS-600/1200 datasheets), rinse displacements (2–4) to meet acceptance criteria, cascade rinse where allowed, discharge to sewer within authorisation limits, water allocation respected, total cost ~$42k (lowest viable). Hydrostatic tests already recorded (CX-02) so no HYDRO rows. All numeric cells filled, no TBD/TBA. Register cites real documents (23_25_16_PCW_Cleaning..., SW-02, CX-03, VD-06, etc.). MOP records resolution of conflicts (e.g., discharge pH band, power at tie-ins). Package passes schema and is ready for offline grading.