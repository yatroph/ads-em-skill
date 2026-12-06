"""Headless Momentum (Microwave) runs through RFPro, without the ADS GUI.

make_view() creates an RFPro view of a layout cell; simulate() loads it in the xxPro engine, sets the
"Momentum Microwave" preset, the ports, the mesh and an adaptive sweep, runs it, and returns a report of
what was actually set (read back from the engine) plus where the results landed.

Run with ADS's Python through run_ads.ps1, which sets EMPRO_LICENSE_FILE for the engine. Results are in
<simulation_path>/work/proj.afs (CITIfile, read it with rfio.cti_s), simulation_path from the report; the
first run of a cell is <workspace>/simulation/<lib>/<cell>/rfpro/000001/000002.

Before trusting the S-parameters: check passivity (python checks.py passive <proj.afs> <n>), and pass
mesh={"cpw": 120, "edge": "Automatic"} for final runs; the preset (20 cpw, edge mesh off) can give
non-passive data that looks like a port bug.
"""

from __future__ import annotations

import re
from pathlib import Path

VIEW = "rfpro"
ANALYSIS = "Full EM Analysis"
REF_PIN = "Reference Pin On Cover"


def natural_key(s: str) -> list:
    """Sort key that orders the numbers inside names by value: P1, P2 ... P9, P10."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def make_view(wrk: str, lib: str, cell: str, subst: str) -> None:
    """subst is the substrate file name in lib, e.g. "FR4_1p6.subst". After changing a substrate, delete
    <lib>/<cell>/rfpro (and simulation/<lib>/<cell>) first: an RFPro view keeps the substrate it was made with."""
    import keysight.ads.de as de
    import keysight.ads.emtools as em

    ws = de.open_workspace(wrk)
    if not de.cellview_exists(lib, cell, VIEW):
        em.create_empro_view((lib, cell, VIEW), "rfpro", (lib, cell, "layout"), (lib, subst))
    ws.close()


def simulate(wrk: str, lib: str, cell: str, subst: str, f_start: str, f_stop: str, max_samples: int,
             farfield_at: str | None = None, mesh: dict | None = None,
             dataset: str | None = None, ports: dict | None = None,
             simplify: bool | None = None, plans: list | None = None) -> dict:
    """f_start, f_stop: strings with units, e.g. "1 GHz". max_samples: the adaptive sweep's limit; check
    proj.log for "frequency range not completely covered" afterwards.

    ports: {name: ([plus pins], [minus pins])}, numbered in the order given; default is each pin against
    the cover, in natural order (P1, P2 ... P10). Ports already saved in the view are kept when ports is
    None; a ports dict that differs from them replaces them, and the report says so.

    mesh: {"cpw": 120, "edge": "Automatic"} for final runs. Momentum meshes at the highest solved
    frequency, so a narrow rerun needs a point at the original top frequency to keep the same mesh.

    plans: optional list of adaptive sweeps [(f_start, f_stop, max_samples), ...] used instead of the single one,
    e.g. a coarse sweep over the whole range plus dense ones over the bands, so a sharp out-of-band resonance
    cannot use up the sample limit. Put the highest frequency in one of them: the mesh follows it. When plans is
    given, f_start, f_stop and max_samples are not used (pass the outer range anyway, for the record).

    simplify: None leaves RFPro's layout simplification as the preset sets it. A bool sets
    opts.preprocessorSettings.simplifyLayout after the preset, reads it back and reports it.
    """
    import os

    import empro
    import empro.toolkit.analysis as xa
    import empro.toolkit.simulation as xs

    xa.loadDesign(path=wrk, lib=lib, subst=subst, cell=cell, layout_view="layout", sipi_view=VIEW)
    proj = empro.activeProject
    report: dict = {}
    with proj:
        analysis = next(a for a in proj.analyses if a.name == ANALYSIS)
        report["ports_before"] = [p.name for p in analysis.ports]
        # Port k is the k-th pin: sort naturally so P10 comes after P9, not between P1 and P2.
        pins = sorted((str(getattr(x, "name", x)) for x in proj.layout.topLevelPins
                       if str(getattr(x, "name", x)) != REF_PIN), key=natural_key)
        report["pins"] = pins
        if ports is not None and len(analysis.ports) > 0:
            have = [(p.name, [x.name for x in p.plusPins()], [x.name for x in p.minusPins()]) for p in analysis.ports]
            want = [(name, list(plus), list(minus)) for name, (plus, minus) in ports.items()]
            if have != want:
                # A saved view keeps the ports of its first run; asked for others, replace them.
                if not hasattr(analysis.ports, "clear"):
                    raise RuntimeError(f"{lib}/{cell}: the saved view has ports {have}, not the ones asked "
                                       f"for; delete {lib}/{cell}/{VIEW} and rerun make_view()")
                analysis.ports.clear()
                report["ports_replaced"] = have
        if len(analysis.ports) == 0:
            for name, (plus, minus) in (ports or {n: ([n], [REF_PIN]) for n in pins}).items():
                analysis.ports.append(xa.createPortFromPins(plus, minus, name=name))
        report["ports"] = [
            (p.name, [x.name for x in p.plusPins()], [x.name for x in p.minusPins()], str(p.referenceImpedance))
            for p in analysis.ports
        ]
        opts = analysis.simulationSettings
        opts.setPresetByName("Momentum Microwave")
        if simplify is not None:
            pre = opts.preprocessorSettings
            pre.simplifyLayout = bool(simplify)
            report["simplify_layout"] = bool(pre.simplifyLayout)
        # Mesh: the preset is 20 cells per wavelength, edge mesh off. Final runs use cpw=120, edge=Automatic.
        mm = opts.momMeshSettings
        if mesh and "cpw" in mesh:
            mm.meshGranularity = f"{mesh['cpw']} cpw"
        if mesh and "edge" in mesh:
            mm.edgeMesh = mesh["edge"]
        report["mesh"] = {k: str(getattr(mm, k)) for k in ("meshGranularity", "edgeMesh")}
        plans_ = opts.femFrequencyPlanList()
        plans_.clear()
        for a, b, n in (plans or [(f_start, f_stop, max_samples)]):
            plan = empro.simulation.FrequencyPlan()
            plan.type = "Adaptive"
            plan.startFrequency = a
            plan.stopFrequency = b
            plan.samplePointsLimit = n
            plan.enabled = True
            plans_.append(plan)
        report["plans"] = [tuple(map(str, x)) for x in (plans or [(f_start, f_stop, max_samples)])]
        if farfield_at:
            # Adaptive sweeps cannot carry fields; add a single point that does.
            ff = empro.simulation.FrequencyPlan.createSinglePlan(farfield_at)
            ff.farFieldType = "AllFarFields"
            plans_.append(ff)
            opts.farFieldEnabled = True
            opts.farFieldsSaveFor = "AsDefinedByFrequencyPlans"
            report["farfield_plan_warning"] = str(ff.warning)
        if dataset:
            # Ask RFPro for an ADS dataset (<wrk>/data/<dataset>.ds), as the GUI run makes.
            opts.dataSetAdsPath = wrk
            opts.dataSetFileName = dataset
        report["preset"] = opts.preset.name if opts.preset else None
        report["valid"] = bool(analysis.isValid) if hasattr(analysis, "isValid") else None
        report["dataset"] = (str(opts.dataSetAdsPath), str(opts.dataSetFileName))

    analysis = next(a for a in proj.analyses if a.name == ANALYSIS)
    xa.runAnalysis(analysis, waitForConfirmation=False, saveProject=True)
    proj.simulations.isQueueHeld = False
    sim = xa.getSimulation(analysis)
    xs.wait(sim)
    report["status"] = str(sim.status)
    report["simulation_path"] = str(analysis.simulationPath) if hasattr(analysis, "simulationPath") else None
    proj.saveActiveProject()
    # locate every dataset written under the workspace
    report["datasets"] = sorted(str(p) for p in Path(wrk).rglob("*.ds"))
    report["cwd"] = os.getcwd()
    return report

