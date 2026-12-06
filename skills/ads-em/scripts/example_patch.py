"""End-to-end example: a dual-probe square patch near 2.45 GHz, built, solved and checked without the GUI.

    run_ads.ps1 example_patch.py <new_workspace_dir> [f_ghz]

1. Creates a workspace, a library, a 1.6 mm FR4 substrate over an infinite ground, and a square patch with
   two orthogonal probe pins (P01 on x, P02 on y).
2. Solves it in Momentum through RFPro at 120 cpw, edge mesh Automatic (rfpro_run.simulate).
3. Reports the match at f, the coupling between the probes, and the passivity of the data.
Then get the far field with farfield.py (the command is printed at the end).

As drawn it resonates at 2.419 GHz (S11 -14.4 dB), probes isolated by 33 dB, largest singular value 0.990;
the far field gives 6.3 dB directivity and 2.0 dB gain (lossy FR4) per probe, linearly polarized
(ADS 2027, a few minutes on a desktop).
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from rfio import cti_s  # noqa: E402

LIB, CELL = "demo_lib", "patch"
ER, TAND, H_MM = 4.4, 0.02, 1.6
SIDE_MM, PROBE_MM = 28.6, 4.6  # patch side, probe offset from the centre

MATERIALS = f"""<!DOCTYPE Materials>
<Materials>
    <Conductors>
        <Conductor mur_real="1" tnom="" thermal_conductivity="" heat_capacity="" electron_path="" tc2="" imag="" name="Copper" tc1="" mur_imag="" real="5.8e+07 Siemens/m" parmtype="1"/>
    </Conductors>
    <Dielectrics>
        <Dielectric mur_real="1" lowfreq="" thermal_conductivity="" highfreq="" heat_capacity="" loss_type="0" electron_path="" er_imag="" valuefreq="" name="FR4_demo" mur_imag="0" er_loss="{TAND}" er_real="{ER}"/>
    </Dielectrics>
    <Semiconductors/>
    <roughness/>
</Materials>
"""

SUBST = f"""<!DOCTYPE Substrate>
<SubstrateModel>
    <stack BAL_TYPE="NONE" PURPOSE_TREATMENT="USE_ALL_EXCEPT_SPECIFIED" SPECIFIED_PURPOSES="" BAL_NUM="0">
        <material BAL_TYPE="INHERIT" materialname="AIR" BAL_NUM="0"/>
        <interface thick="0" BAL_TYPE="NONE" thickunit="micron" groundplane="1" materialname="PERFECT_CONDUCTOR" BAL_NUM="0"/>
        <material thick="{H_MM}" BAL_TYPE="INHERIT" thickunit="millimeter" materialname="FR4_demo" BAL_NUM="0"/>
        <interface thick="" BAL_TYPE="INHERIT" thickunit="micron" materialname="" BAL_NUM="0"/>
        <material BAL_TYPE="INHERIT" materialname="AIR" BAL_NUM="0"/>
    </stack>
    <layers>
        <layer thick="35" bottomrough="" precedence="0" toprough="" thickunit="micron" layer="1" subtype="0" sheet="1" index="1" materialname="Copper" pinsOnly="0" expand="0" negative="0" angle="90" processRole="1"/>
    </layers>
    <vias/>
    <substrates/>
</SubstrateModel>
"""


def build(wrk: Path) -> str:
    import keysight.ads.de as de
    from keysight.ads.de import db_uu as db

    if de.workspace_is_open():
        de.close_workspace()
    if wrk.exists():
        raise SystemExit(f"{wrk} exists: give a new folder (this example never overwrites a workspace)")
    ws = de.create_workspace(wrk)
    ws.open()
    lib = de.create_new_library(LIB, wrk / LIB)
    ws.add_library(LIB, wrk / LIB, de.LibraryMode.SHARED)
    lib.setup_schematic_tech()
    lib.create_layout_tech_std_ads("millimeter", 10000)
    (wrk / LIB / "materials.matdb").write_text(MATERIALS)
    sname = f"{CELL}.subst"
    (wrk / LIB / sname).write_text(SUBST)
    d = db.create_layout(f"{LIB}:{CELL}:layout")
    cond = d.create_layer_id("cond")
    a = SIDE_MM / 2
    d.add_polygon(cond, [(-a, -a), (a, -a), (a, a), (-a, a)])
    for name, xy in (("P01", (PROBE_MM, 0.0)), ("P02", (0.0, PROBE_MM))):
        dot = d.add_dot(cond, xy)
        term = d.add_term(d.find_or_add_net(name), name)
        d.add_pin(term, dot)
    d.save_design()
    ws.close()
    return sname


def main() -> None:
    import keysight.edatoolbox.multi_python as multi_python
    from checks import largest_singular
    from rfpro_run import make_view, simulate

    from farfield import caller_path

    wrk = caller_path(sys.argv[1])
    f0 = float(sys.argv[2]) if len(sys.argv) > 2 else 2.45
    sname = build(wrk)
    make_view(str(wrk), LIB, CELL, sname)
    kw = {"mesh": {"cpw": 120, "edge": "Automatic"}}
    with multi_python.xxpro_context() as ctx:
        rep = ctx.call(simulate, args=[str(wrk), LIB, CELL, sname, f"{f0 - 0.4:.3f} GHz", f"{f0 + 0.4:.3f} GHz", 40],
                       kwargs=kw)
    work = Path(rep["simulation_path"]) / "work"
    f, S = cti_s(work / "proj.afs", 2)
    k = int(np.argmin(abs(f - f0 * 1e9)))
    best = int(np.argmin(abs(S[:, 0, 0])))
    sv = largest_singular(S)
    out = {
        "status": rep["status"], "mesh": rep["mesh"], "ports": rep["ports"],
        "S11_dB_at_f": round(float(20 * np.log10(abs(S[k, 0, 0]))), 2),
        "S21_dB_at_f": round(float(20 * np.log10(abs(S[k, 1, 0]))), 2),
        "best_match_GHz": round(float(f[best] / 1e9), 4),
        "best_S11_dB": round(float(20 * np.log10(abs(S[best, 0, 0]))), 2),
        "largest_singular_value": round(float(sv.max()), 5),
        "passive": bool(sv.max() <= 1 + 1e-3),
        "results": str(work / "proj.afs"),
    }
    print(json.dumps(out, indent=1))
    print(f"\nFar field: run_ads.ps1 farfield.py {wrk} lib={LIB} cell={CELL} 2 f={f[best] / 1e9:.4f} "
          f"work={work}")
    shutil.rmtree(HERE / "__pycache__", ignore_errors=True)


if __name__ == "__main__":
    main()
