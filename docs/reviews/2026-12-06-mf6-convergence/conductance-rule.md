# Conductance-rule trials (issue #295, MF6 conversion of SIR 2024-5026)

Written with AI assistance (Claude Code). Run directories: `/tmp/claude-39101/s/088714042374/scratchpad/mf6_trials/runs/conductance-rule-*`, each with `comparison.json`. Batch scripts: `/tmp/claude-39101/s/088714042374/scratchpad/mf6_trials/cr/batch1.py` and `batch2.py`.

All runs start from the archived heads with the base IMS (BICGSTAB ILU(0), DBD theta 0.8, kappa 1e-4, gamma 0) unless the change column says otherwise. Head comparison is against the NWT rerun on the corridor's saturated cells (n = 671,879). The 0.01 ft target was not reached by any run.

| tag | change | fidelity | outer its | last dvmax (ft) | pass 0.1 / 5 ft | budget % | median abs (ft) | p95 (ft) | max (ft) | within 1 ft |
|---|---|---|---|---|---|---|---|---|---|---|
| base (reference) | none | - | 500 | 2.317 | no / yes | 1.83 | 0.202 | 4.98 | 262.0 | 0.788 |
| conductance-rule-amthmk | NPF ALTERNATIVE_CELL_AVERAGING AMT-HMK, Newton | discretization | 500 | -0.143 | no / yes | -0.53 | 0.132 | 3.37 | 285.9 | 0.845 |
| conductance-rule-amthmk-hcs | AMT-HMK + HIGHEST_CELL_SATURATION, Newton | discretization | 500 | 0.248 | no / yes | -0.68 | 0.132 | 3.36 | 285.9 | 0.839 |
| conductance-rule-amtlmk | AMT-LMK, Newton | discretization | 500 | -0.162 | no / yes | -2.11 | 0.185 | 4.54 | 286.0 | 0.820 |
| conductance-rule-log | LOGARITHMIC, Newton | discretization | 500 | -0.177 | no / yes | 0.09 | 0.159 | 3.83 | 268.5 | 0.823 |
| conductance-rule-amthmk-om1400 | AMT-HMK, cap 1400 | discretization | 1400 | -0.057 | yes (first at 648) / yes | -0.21 | 0.215 | 4.43 | 285.9 | 0.793 |
| conductance-rule-amthmk-kappa1e-3 | AMT-HMK + DBD kappa 1e-3, cap 1000 | discretization (+ solver path) | 1000 | -0.062 | yes (first at 959) / yes | 0.00 | 0.308 | 5.84 | 285.9 | 0.739 |
| conductance-rule-nonewton-harm | Newton off (standard formulation), no rewetting, harmonic | discretization | killed after >=12 | 5.6e5 at outer 12 | no / no | - | - | - | - | - |
| conductance-rule-nonewton-amthmk | Newton off, no rewetting, AMT-HMK | discretization | killed after >=12 | -4.0e6 at outer 12 | no / no | - | - | - | - | - |

The "fidelity" label for the alternative averaging runs is "different discretization of the same inputs": K, thicknesses and boundaries are unchanged, only the inter-cell conductance rule differs. None of these runs changes the model. None of them reproduces NWT's rule either, which is harmonic-mean K times upstream saturated thickness; MF6 6.7.0 has no upstream-thickness option.

## Findings

MF6 6.7.0 accepts all three ALTERNATIVE_CELL_AVERAGING values with NEWTON UNDER_RELAXATION. Every one of them removes hot spot A. At L5 R203 C403-404 and L4 R203 C405 the base is 119-125 ft above NWT after 500 iterations; AMT-HMK, AMT-LMK and LOGARITHMIC all put those cells within 0.7-1.1 ft of NWT (2.0 ft at L5 R202 C405), and the dvmax cluster at rows 201-204 disappears. The rule for thick-into-thin flow is what built the mound there. AMT-HMK at 500 iterations is the best head match in this family: corridor median 0.132 ft, p95 3.37 ft, 84.5% within 1 ft, budget error -0.53%, against 0.202 ft, 4.98 ft, 78.8% and 1.83% for the base. LOGARITHMIC is second (p95 3.83 ft, budget 0.09%). AMT-LMK is worse on p95 (4.54 ft) and budget (-2.11%). HIGHEST_CELL_SATURATION on top of AMT-HMK changes the heads very little (p95 3.36 ft) and makes the late iterations oscillate (10 sign flips in the last 50, last dvmax 0.248 ft).

The same rules make hot spot B worse. The maximum difference rises from 262.0 ft to 285.9 ft at L5 R230 C297, and L5 R233 C299 becomes the dvmax cell in all three Newton runs. There, a 0.2 ft L5 cell (K 200) holds an NWT head 286 ft above its top and drains sideways into a 12.2 ft L5 neighbour with K 7.7. NWT's upstream rule gives that face a conductance of harmonic K (about 14.8 ft/d) times 0.2 ft. Harmonic transmissivity (base) gives roughly 19 times that, and AMT-HMK roughly 31 times. Both drain the mound, AMT-HMK more so. So the conductance rule matters in both directions, as Check 4 predicted. No single MF6 averaging reproduces NWT at both hot spots, because NWT picks the thickness by flow direction.

None of the averaging rules converges to 0.01 ft. After the first 100 iterations all of them crawl with no sign flips: AMT-HMK goes from 0.498 ft at iteration 200 to 0.143 ft at 500 and 0.057 ft at 1400. It passes 0.1 ft first at iteration 648. At the rate seen between 1000 and 1400 iterations (0.078 to 0.057 ft), 0.01 ft would need several thousand more iterations. This is an extrapolation, not a measurement. The crawl also moves the heads away from NWT, as it did in the base: from 500 to 1400 iterations, 84,462 active cells move more than 1 ft (68% downward, in all 13 layers, 55% of them under 1 ft thick), corridor p95 rises from 3.37 to 4.43 ft, and all-active p95 from 4.27 to 6.18 ft. Raising DBD kappa to 1e-3 reaches 0.062 ft by iteration 1000 but ends with a worse head match (p95 5.84 ft, 73.9% within 1 ft). At 1400 iterations dvmax sits at L13 R268 C319, a confined layer, under the hot spot B area.

Turning Newton off (standard formulation, cells convertible, no rewetting) fails at once, with or without AMT-HMK. Every outer iteration hits INNER_MAXIMUM 300. The first head change is -1.74e30 ft (harmonic) or 2.43e9 ft (AMT-HMK), and changes are still 1e5-1e7 ft at outer 12. More than 100,000 DRY conversion entries appear in the listing (112,918 and 101,191), and dried cells stay inactive without REWET. Both runs were killed by hand after about 13 minutes and wrote no heads. The standard formulation with REWET/WETDRY and THICKSTRT were not tried: with this many cells drying in the first iterations, rewetting would need tuned WETDRY values per cell, which is a model-input decision, not a conversion choice.

The useful result is AMT-HMK at a fixed 500 iterations: the best head match in this family, but not converged and labelled as a different discretization. Its residual error is concentrated in the hot spot B thin-cell sheet, where the base harmonic rule is already too conductive and AMT-HMK is more so.
