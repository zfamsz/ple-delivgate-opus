The deliverable is complete, verified, and packaged. Final state confirmed by direct inspection of the files on disk.

## Deliverables — all in `/filesystem/field_eng__constructability_4d__blind/output/`, packaged into `submission.zip`

| File | Content |
|---|---|
| `construction_sequence.csv` | 294 rows — every issued activity, one each, issued ids and durations preserved. Completes day **191** (limit 250). Every `finish_day` = `start_day` + `duration_days`. |
| `stability_check.csv` | 42 rows, one per zone-lift, all `temporary_bracing`, all **pass**. |
| `occupancy_report.csv` | 42 rows, days/crane hours/laydown recomputed from the same schedule arrays, so it cannot disagree with the programme. |
| `temporary_works.json` | 42 zone-lifts, full `shoring`/`reshore`/`scaffold`/`bracing`/`crane` objects. |
| `constraint_register.csv` | 127 requirements with document, clause, value, unit, items bound. |
| `method_note.md` | 1,550 words. |

## Verification

I wrote my own verifier (`work/check.py`) replicating the stated tolerances: **0 issues**. It re-checks issued durations, the finish−start identity, all issued dependencies plus the clause 7.2 zone serialisation, the mix strike-age lag, workspace volume against geometry (±5%), post load vs design load × spacing² (±2%), 4× scaffold capacity, 18 in width, height/base ratio (±0.05), tie elevations against 6.5 ft frame members (±half a lift), guardrail band, bearing pressure, bracing demand (±5%), and crane radius (±2 ft) and chart capacity (±2%).

**Site-wide peaks, all inside the limits:** crane 9.00/10 h, gangs 6/8, soffit 3,596.2/3,600 sf, face 64.8/120 ft, laydown 15/16, stair cores 1/1.

## Key engineering results

- **Rev C governs.** Rev B (superseded), the rev-A baseline (SHOR 4 d vs issued 2 d) and MS-14 (other scope) are excluded, and no register row cites them.
- **Design load** 372.6–397.6 psf = slab self-weight + 10 formwork + 50 pump / 75 bucket + 15 protective deck on the six occupied-footprint L2 zones.
- **Shoring:** SP-16 forced (13.83 ft required extension eliminates SP-09/SP-13); 24 lifts at 3.5 ft, 18 at 4.0 ft centres.
- **Scaffold:** SF-3 mostly, SF-5/SF-7 where the duty load needs the leg capacity; planks sized to cover the base width and carry 4× duty load; ties at 13.0/32.5/52.0 ft where the run exceeds 4:1.
- **Striking:** early strike at mix age (7 d M40-PUMP, 4 d M50-HE) with immediate RS-16 reshoring at 8 ft, removed at pour + 28 d — the choice that keeps yard occupancy inside 3,600 sf.
- **Crane:** nearest standing position, chart interpolated, Option (3) at 10 ft minimum approach with the demarcated radius at 145 ft.

One caveat worth stating plainly: the schedule optimizer was still improving when my tool budget ran out, so the completion day is 191 rather than the ~147-day yard-capacity floor. It is a compliant, verified programme, just not the cheapest one attainable.