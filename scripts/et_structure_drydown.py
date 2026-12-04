"""Drydown of one soil column under the four ET structures of Cristea & Burges (MODHMS at
Tarrawarra), run in our Richards columns: Lin-1 (MODFLOW EVT, d_e 5.05 m), Lin-2 (ETS1, three
segments), PhB-1 and PhB-2 (Kristensen & Jensen with exponential and linear root profiles).

The soil profile and parameters are the manuscript's (Mirus et al. 2009 units); the forcing is
synthetic (no rain, a diurnal PET cycle averaging 4 mm/day) and the starting state is
hydrostatic over a water table at the soil-bedrock contact. This shows our framework running
their four structures; it is not a reproduction of their results, which need the 3-D catchment,
the overland flow and the observed forcing.

    pixi run python scripts/et_structure_drydown.py

Produced with AI assistance (Claude Code)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from src.models.richards1d import RichardsColumns, VanGenuchten, graded_faces
from src.models.root_uptake import ETModel

OUT = Path("data/processed/et_structure_drydown")

# Cristea & Burges Table/section 2.4: A 0-0.22 m, B 0.22-1.32 m, bedrock to 15.82 m
z = graded_faces([(11, 0.02), (12, 0.05), (5, 0.1)], base=15.82, growth=1.25, dz_max=1.5)
zc = 0.5 * (z[:-1] + z[1:])
A = zc < 0.22
B = (zc >= 0.22) & (zc < 1.32)
rock = zc >= 1.32
soil = VanGenuchten(theta_r=np.where(rock, 0.06, 0.1),
                    theta_s=np.where(A, 0.48, np.where(B, 0.38, 0.20)),
                    alpha=np.where(rock, 6.0, 1.42), n=np.where(rock, 1.5, 5.01),
                    Ks=np.where(rock, 2e-9, 1.44e-6))

MODELS = {
    "Lin-1": ETModel(kind="evt", de=5.05),
    "Lin-2": ETModel(kind="evt", de=5.05, pxdp=(0, 0.75, 0.93, 1), petm=(1, 0.93, 0.75, 0)),
    "PhB-1": ETModel(kind="kj", root_profile="exponential"),
    "PhB-2": ETModel(kind="kj", root_profile="linear"),
}

days = 120
t = np.arange(days * 24 + 1) * 3600.0
hour = (t[:-1] / 3600.0) % 24
shape = np.maximum(np.sin(np.pi * (hour - 6) / 12), 0.0)          # daylight 06-18
pet = 4e-3 / 86400.0 * shape / shape.reshape(days, 24).mean(1).repeat(24)
psi0 = zc - 1.32                                                    # hydrostatic, WT at 1.32 m
depths = [0.02, 0.15, 0.30, 0.45]
idx = [int(np.argmin(np.abs(zc - d))) for d in depths]
report_days = [0, 10, 30, 60, 120]

res = {}
for name, et in MODELS.items():
    col = RichardsColumns(z, soil, bottom="noflow", dt_max=3600.0)
    out = col.run(psi0, t, np.zeros(days * 24), et=et, pet=pet,
                  out_times=np.array(report_days[1:]) * 86400.0)
    th = np.vstack([soil.theta(psi0)[None], soil.theta(out["psi"][:, 0])])
    et_tot = (out["transpiration"] + out["soil_evaporation"] + out["surface_evaporation"])[0]
    wt = [float(zc[np.argmax(p >= 0)] - p[np.argmax(p >= 0)]) if (p >= 0).any() else None
          for p in np.vstack([psi0[None], out["psi"][:, 0]])]
    res[name] = dict(
        theta={f"{d:.2f} m": [round(float(v), 4) for v in th[:, i]] for d, i in zip(depths, idx)},
        cumulative_et_mm=round(1e3 * float(et_tot.sum()), 1),
        transpiration_mm=round(1e3 * float(out["transpiration"].sum()), 1),
        water_table_depth_m=[None if w is None else round(w, 3) for w in wt],
        balance_error_max_m=float(np.abs(out["balance_error"]).max()))
    print(name, res[name]["cumulative_et_mm"], "mm ET;",
          {k: v[-1] for k, v in res[name]["theta"].items()}, "WT", res[name]["water_table_depth_m"])

OUT.mkdir(parents=True, exist_ok=True)
(OUT / "summary.json").write_text(json.dumps(dict(days=report_days, pet_mm_day=4.0,
                                                  cells=int(zc.size), models=res), indent=1))
print("wrote", OUT / "summary.json", "cells:", zc.size)
