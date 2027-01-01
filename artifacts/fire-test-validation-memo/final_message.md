I've written the validation memo as a Word document. The answer for Bianca is that the simulation did not validate, and her 129 min figure can't be used.

**Result:**

| Quantity | Value |
|---|---|
| S (run) | 131 min |
| D (test report) | 118 min |
| E = S − D | +13 min |
| u_val | ±9 min |
| Acceptance criterion (10% of D) | 11.8 min |
| Largest prediction that would have cleared it | 129.8 min |

- **Verdict:** |E| of 13 min exceeds both the 11.8 min criterion and the ±9 min uncertainty. Under our procedure that is an actionable model error. The positive sign means the model over-predicts endurance, which is the non-conservative direction.
- **Assembly:** The run geometry (revC) matches the certified assembly on every parameter Ironwood tabulates. The link between the drawing ID and the run geometry ID rests only on our own scoping memo and report, not on any Ocotillo or Ironwood document. revD, with the parapet, is not the run and is outside the certification.
- **Governing criterion:** The single-point criterion governs in both the test and the run. It is reached at 118 min in the test and 131 min in the run, so the §7 stub prediction of 131 min stands. The average criterion is reached at 163 min in the test and 176 min in the run.
- **Bianca's figure:** I did not adopt 129 min. Our procedure needs a reissued Red Butte report plus a calibration certificate, and neither is on file.
- **Model comparison:** The gap between the two criteria is 45 min in both the test and the run. The governing point sits about 85 °C above the nine-point mean at governance in the test and about 91 °C in the run. So the tie behaviour is reproduced well and the error is a delay in heating the whole wall. The rework belongs in the furnace-side boundary condition, the concrete properties (the drawing gives constants) and the cavity heat transfer. Nothing on the file server shows that rework has started.
- **Wildfire claim:** E119 validates the model against E119 only and says nothing about wildfire performance. Closing the gap would take a physical wildfire-type exposure test with a third-party report, plus a wood-frame reference if the comparative claim is kept. Any future comparison has to be reported as S, D, E and u_val on one line with units.
- **Rating:** If Bianca's 129 min were ever substantiated, it would clear the 120 min needed for the 2-hour rung. Only Ironwood can change the rating, and the rating stays 1 hour for now.
- **Checklist:** I close Item 6. Items 2, 3, 4, 5, 7, 9 and 10 stay open. Item 8 was already closed.
- **Also in the memo:** the stamp language and the short paragraph for Bianca.

**Caveats for your review:**
- The run's crossing times come from converting the 181 °C and 139 °C rises to absolute temperatures (202 °C and 160 °C on a 21 °C ambient) and interpolating.
- I used the procedure's default uncertainty components. The project-specific tabulation the procedure asks for isn't on file, and I didn't create it.
- The run models a 1830 mm × 2745 mm panel against the 3.05 m × 3.05 m test specimen. I flagged it as a possible contributor to the error, not as a deviation from the certified assembly.

Files are in `output/`:
- `E119_Validation_Memo_CFDME-2025-041_20251010.docx`