**Geotechnical review: near-surface mechanics, trial 3.** AI-generated review (Claude, geotechnical earthquake engineer persona). Read-only; I ran nothing.

Credit first. The column physics is coded as documented: Bishop χ = S_e, hydrostatic u, Gassmann with Brie, travel-time Vs30. The docstring calls every parameter nominal and names the static map as a slope proxy. The problems are in what the output is used for.

**Wrong**

1. **The anchor sits on the NEHRP boundaries, so class flips are artefacts.** Fix before sharing. `src/data/fetch_vs30.py:44-45` assigns each slope bin its lower edge: 180, 240, 300, 360, 490, 620, 760. Three are class boundaries. Every cell steeper than 7.9° gets exactly 760. In `mech_sites.csv`, Paradise runs 761.4 to 752.7 m/s and SNOTEL 1085 runs 759.5 to 760.3; both cross B/C on a change under 1.2%. Test: count cells whose class changes during the run. I expect a large fraction, all from the binning.

2. **The slope proxy is applied at the wrong scale.** Fix before sharing. Wald-Allen was calibrated on 30 arc-second slopes; 90 m slopes are steeper, so Vs30 is biased high. Class 0 averages 488 m/s (`mech_by_class.csv`), and Paradise is "unconsolidated" at 761. Use the SVM where it covers and a geology-based Vs30 elsewhere. I did not check which USGS product covers the corridor. Test: residuals against measured Vs30 profiles in Pierce County, by map unit.

3. **Anchor and exponent contradict each other.** Fix before sharing. A class-0 column anchored at 760 m/s keeps n = 0.5 and φ = 0.30 over all 30 m (`near_surface_mechanics.py:89`, `:212-214`). Either the anchor is wrong or the material is. Test: histogram `g_scale` by class; rerun with n tied to anchored Vs30 and report the change in dVs30.

4. **Class 0 lumps four different materials.** Fix before sharing. Vashon till (Qgt, 14.9% of the domain, overconsolidated), loose Holocene alluvium (Qa), clay-rich Osceola and Electron lahars, and landslide debris share one sand-like retention curve (α = 0.2/kPa, n = 1.6). Liquefaction susceptibility differs across all four. Split the class at least into Holocene alluvium and granular lahar, clay-rich lahar, glacial, and colluvium. Sending the Rainier plugs to bedrock is immaterial (0.18%). Ice cells have no class, so proglacial debris-flow source areas produce no output.

**Untested**

5. **The class-0 signal is smaller than its own spread and may be spin-up.** Fix before sharing. dVs30 falls monotonically to −0.86% by 2026-01-10 while `dvs30_sd_pct` stays at 0.89 to 0.97. The water table starts from the TOPMODEL fallback and no well constrains it. The spread omits n, φ, retention and K₀, which I expect to dominate (standing concern 7). The reference is the run mean, so it moves with run length. Tests: restart with the water table shifted ±2 m; Monte Carlo over n in 0.25 to 0.6. Fix the reference to a stated date.

6. **Suction stress in the top metres is unchecked.** Later for Vs30, blocking for any slope-stability use. The home-made pedotransfer (`dvv_coupling.py:73-74`) with the 1500 kPa cap can give S_e·ψ of several hundred kPa at 0.25 m in clay. Test: plot S_e·ψ against S_e per texture class beside Lu and Likos (2006) curves.

**What the hazards need instead of Vs30**

7. **±1% Vs30 informs none of the three decisions.** Fix before sharing: say so in section 5.
   - Site class: the proxy error is tens of percent. Report P(class) with `nehrp_class_probabilities`, not a time series to four decimals.
   - Liquefaction: triggering uses stress-normalised Vs1 in the layer, which removes the effective-stress change this model computes. The water table enters through σ′_v and saturation. The deliverable is absolute seasonal-high depth to water in Qa and granular Qvl, to under 1 m. Test: `wt_depth` against boring and well levels in the Puyallup valley. With a 5 m fallback and no wells, state that the product cannot deliver this yet.
   - Debris flows: initiation needs pore pressure and suction stress at 0.5 to 3 m on the slope, with slope-parallel head (u = γ_w h cos²β) and σ_v scaled by cos²β. From these comes an infinite-slope factor of safety and P(FS < 1). `profiles=True` already returns `p_eff` and `theta`; write them out at fixed depths. Runout models need bed saturation, solid fraction, permeability and clay fraction. A daily step cannot resolve intensity-driven triggering.

8. **Later: dv/v assimilation.** State the depth kernel of the frequency band first; it will not be the top 30 m.

**Verdict:** fit to proceed to the calendar-2025 filter run, since mechanics is post-processing; but replace the binned 90 m slope anchor (1, 2) and withhold Vs30 class or hazard claims until 3 to 5 and 7 are addressed.

Files: `/home/mdenolle/gwl-space-time-smooth/src/models/near_surface_mechanics.py`, `/home/mdenolle/gwl-space-time-smooth/src/data/fetch_vs30.py`, `/home/mdenolle/gwl-space-time-smooth/src/models/dvv_coupling.py`, `/home/mdenolle/gwl-space-time-smooth/scripts/run_near_surface_mechanics.py`, `/home/mdenolle/gwl-space-time-smooth/data/processed/lithology_crosswalk.json`, `/home/mdenolle/gwl-space-time-smooth/data/processed/soil_state_enkf/trial3_nosmap/viz/mech_by_class.csv`, `/home/mdenolle/gwl-space-time-smooth/data/processed/soil_state_enkf/trial3_nosmap/viz/mech_sites.csv`, `/home/mdenolle/gwl-space-time-smooth/docs/soil_state_reanalysis.md` (section 5).
