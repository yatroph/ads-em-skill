---
name: ads-em
description: Run Keysight ADS Momentum and RFPro EM simulations of antennas, feeds and RF boards from scripts, without the GUI, and check every result against physics before quoting it. Use when asked to simulate, solve, mesh, port, sweep or get far fields, gain, axial ratio or S-parameters from ADS, Momentum, RFPro or EMPro, or when ADS automation fails (licence, ports, non-passive data, missing far fields). Also for designing a feed network or RF board to fabrication files, and for checking and using an antenna model or S-parameter file from another solver.
---

# ADS EM: headless runs that check their own physics

Scripts are in `scripts/`. Tested on Windows with ADS 2027 and EMPro 2026; other versions are untested.
You need your own ADS install and licence; nothing from Keysight is included.

## Running anything

- Run ADS-side scripts with ADS's own Python through `scripts/run_ads.ps1`:
  `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run_ads.ps1 <script.py> <args>`.
  It sets `HPEESOF_DIR`, `PATH` and the licence variables. Pass absolute paths: it changes directory.
- The RFPro (xxPro) engine ignores `ADS_LICENSE_FILE` and reads `EMPRO_LICENSE_FILE`. Without it you get a
  "License path: (not set)" dialog that hangs a headless run. `run_ads.ps1` sets both.
- Before deciding ADS cannot do something, generate the API index and grep it:
  `py scripts/ads_api.py` writes `ads_api.txt` (every public class and method of `keysight.ads`,
  `edatoolbox`, the `empro` engine and every AEL function, read from the installed code). The help pages
  leave things out. Keep the file local: it quotes Keysight's docs.
- To look at a design or a Data Display in the running GUI, use `scripts/ads_show.py` (it talks to
  Keysight's own `ads-mcp.exe`): `open`, `capture`, `plot` (renders a .dds to PNG), `py` (runs code
  inside ADS). It grabs only ADS's windows, never the desktop.
- Licence seats: count them before starting parallel solves
  (`lmutil lmstat -a -c 27009@localhost`). A job that cannot get a seat waits at "Waiting for license"
  forever while holding other resources: kill it (`taskkill /T`) rather than wait. The GUI holds a seat.
  If `lmstat` says connection refused, the licence server itself is down.

## A Momentum run (`scripts/rfpro_run.py`)

1. `make_view(wrk, lib, cell, subst)` once per cell. After changing a substrate, delete
   `<lib>/<cell>/rfpro` and `simulation/<lib>/<cell>` first: an RFPro view keeps the substrate it was
   created with, and a rerun silently uses the old one. Confirm the stack in `work/proj.ltd`.
2. `simulate(wrk, lib, cell, subst, "1 GHz", "2 GHz", 50, mesh={"cpw": 120, "edge": "Automatic"})`.
   The "Momentum Microwave" preset is 20 cells per wavelength with edge mesh off; that can give
   non-passive data that looks like a port bug. Use 120 cpw and Automatic edge mesh for anything you quote.
3. Results: `<simulation_path>/work/proj.afs` (CITIfile), with `simulation_path` from the report;
   the first run of a cell is `<wrk>/simulation/<lib>/<cell>/rfpro/000001/000002`, and reruns can land
   elsewhere. Read with `rfio.cti_s(path, n)` -> (f, S[freq, n, n]). A rerun of the same view can
   overwrite that folder, so read or copy what you need from a run before starting the next.
4. `simulate` runs inside the RFPro engine's own Python: call it through
   `keysight.edatoolbox.multi_python.xxpro_context()` (see `example_patch.py`). Any script that does this
   needs an `if __name__ == "__main__":` guard. Without it the engine re-imports the script, starts a
   second context, and the parent waits forever with no solver running and no licence checked out.

Port rules:
- `simulate()` numbers default ports in natural pin order (`P1`, `P2` ... `P10`). Ports made elsewhere
  (the RFPro GUI) can follow text order, where `P10` lands between `P1` and `P2`: name pins `P01`,
  `P02` ... to be safe (`py scripts/checks.py ports <names>` warns).
- A saved RFPro view keeps its ports. `simulate(..., ports=...)` replaces them when they differ and
  lists the old ones under `ports_replaced` in its report.
- Point ports leave out the probe's own inductance. A 10 mm probe through an air gap is about 8 nH
  (+j80 ohm at 1.6 GHz). Add the series L yourself, or cross-check with an FDTD or FEM solve.
- Ports across a part's two pads (`createPortFromPins([pad1], [pad2])`) go non-passive with frequency on
  a dense cluster of pads. Port each pad to the cover instead, and close the parts in numpy afterwards.
  To find such a fault, cut out one cell and solve it in minutes instead of rerunning the whole board.

Sweep rules:
- Adaptive sweeps can stop at their sample limit: check `proj.log` for "frequency range not completely
  covered" (`py scripts/checks.py coverage <work dir>`).
- For several bands, pass `plans=[("1.10 GHz", "2.45 GHz", 30), ("1.54 GHz", "1.61 GHz", 12), ...]`: a coarse
  sweep over the whole range plus a dense one per band, so a sharp resonance between the bands cannot use
  up the samples the bands need.
- Momentum meshes at the highest frequency it solves. A narrow rerun gets a different mesh unless it
  includes a point at the original top frequency.
- A linear frequency plan writes only `proj.cti`, no `proj.afs`.
- Check mesh convergence on the model you quote, not on a simpler one. A board that converged at a
  coarse mesh over an infinite ground kept moving its resonance with each refinement once its finite
  ground plate was in the model.

Ground and references:
- When the board's copper is the antenna's own ground plate, model that plate (its size, a clearance hole
  per pin, the pin wire as a via through the board) instead of an infinite ground. An infinite ground
  overstates each pin pad's capacitance, and on high-Q pins that is enough to put the match far off.
- RFPro refuses slot layers. Put the plate in as a second conductor layer (a conductor sheet on the lower
  interface of the stack, open air both sides) and give every port an explicit reference pin on the plate
  right under it; the antenna ports go across the annular gap at plate level, where the antenna
  solver put its ports.

## Far fields (`scripts/farfield.py`)

RFPro does not keep surface currents, so far fields need a re-solve. `farfield.py` copies the work
directory, turns on current saving, re-solves at the frequency you ask for, and runs Momentum's far-field
step (`adsMomWrapper -O -3D proj proj`, then `-FF` with a generated `.vpl`), one driven port at a time
with the others in 50 ohm. It splits the field into RHCP and LHCP (IEEE convention) and reports axial
ratio, XPD, gain and pattern cuts.

The `.fff` field carries an unknown real scale factor. The script scales the pattern so its peak equals
the solver's own gain from `proj.ant` (4 pi U_max / P_injected, mismatch excluded, losses included). Any
dBic number read straight from `.fff` without that step is wrong.

```
run_ads.ps1 farfield.py <workspace> lib=<lib> cell=<cell> 2 f=1.57542 [work=<simulation_path>] [out=<dir>]
```

Without `work=` it uses the newest run of the cell and prints which one. Results and the re-solve
copies go to `out=`, by default the folder you ran the command from. A failed Momentum step comes back
as an `error` entry with the solver log, never as old results.

## Checks before quoting any number

- **Passivity, every new run:** `py scripts/checks.py passive <proj.afs> [n]`. The largest singular value
  of S must stay at or below 1 at every frequency. Above it, the data creates power: fix the mesh or the
  ports before using it. (Active data such as an amplifier's .s2p fails by design.)
- **Coverage:** the adaptive sweep covered the band.
- **An independent solver** for anything that matters: EMPro FDTD or FEM on the same geometry. Momentum
  assumes infinite dielectric layers and point ports; the cross-check is how the 8 nH probe term and
  stack artefacts get found.
- **Read what a failed check measured.** Never loosen the mesh, a tolerance or a limit to make a check
  pass: that hides the fault the check exists to catch.

## Look before you report (`scripts/look.py`)

Every check above can pass on a model that is wrong. Render the pictures and open each one (Read the
PNG) before quoting a result, and say what you checked in each.

```
run_ads.ps1 look.py layout <workspace> <lib> <cell> subst=<file>.subst   -> layout_<lib>_<cell>.png
py scripts/look.py sparams <proj.afs> [n]                                  -> sparams_*.png
py scripts/look.py pattern <farfield_*.json>                               -> farfield_*.png
```

- **Layout:** the extent is the size you meant, in the units you meant; every pin sits where its feed
  is, on the metal it should touch, with the name you expect; nothing is missing or doubled; the stack
  (text at the right) has the dielectric, thickness and ground you meant, and the metal on the right
  interface.
- **S-parameters:** the resonance is where the design says, not at a band edge; the sweep covers it
  with room either side; coupling looks physical (no sharp spikes from a mesh or port fault); the
  singular-value trace stays under the red line everywhere, not only at the frequency you quote.
- **Pattern:** the beam points where the antenna should (boresight, horizon, tilt), not into the
  ground; the E- and H-plane shapes match the feed's orientation in the layout picture; the
  polarization in the title agrees with the curves (a linear antenna shows RHCP and LHCP on top of each
  other, 3 dB under the total); the total curve touches the red solver-gain line.
- **Port numbers belong to a run.** Port k is the k-th port of the run you read (`simulate()`'s report
  lists them), and a rerun with other ports changes what "port 1" means. Compare runs by pin name, and
  check the pattern planes against the layout picture, not against an earlier plot.

## Antennas from other tools (`scripts/feednet.py`)

When someone sends an antenna from another solver to design a feed for:

- **Geometry.** A STEP export can drop wire bodies (feed wires, wire radiators) and keep only solids;
  a Parasolid `.x_t` of the same model can hold them and is text (point, vertex and edge records you can
  decode).
  EMPro's `Part.importCad` and `importCadWithUnits` returned `(None, '')` headless for both formats:
  build the model from the decoded points, render it, and compare it with the sender's pictures.
- **Their S-parameters.** Run `py scripts/feednet.py health <file.sNp>` before designing on it. A field
  solve of a passive antenna is reciprocal and passive; an export that is not has a mesh or fitting
  problem. Design on `(S + S^T)/2` (`write=`), report every result on the raw file as well, and ask for
  a re-export.
- **Between their points.** Interpolate where the data is smooth: `feednet.loo_error(f, S, band)` leaves
  out every other point and tells you which of `interp_z` (spline of Z) and `interp_s_linear` rebuilds the
  pins' resistance. Small-R, steep-reactance pins need the Z spline (linear S can be off by tens of
  percent); sharp antiresonances can go the other way.
- **Port numbering.** If the sender does not know which way the ports run, design for both directions
  (`feednet.mappings`) and tune on the worse. The reverse direction swaps RHCP and LHCP for the same drive.
- **Polarization per band, from a source.** Find the system's polarization (a datasheet or the
  signal's own specification; GNSS signals are RHCP) before building. A feed driving the
  wrong hand passes every match and loss check; only a check on the solved pin phases catches it
  (`feednet.check_sense`).
- **Active impedance.** `py scripts/feednet.py activez <file> pins=1,2,3,4 f=<GHz> sense=-1` gives
  each pin's impedance with the whole group driven, which is what the network has to match.

## Parallel numpy jobs

Give each job one BLAS thread when several run at once (`env=feednet.one_thread_env()` for a
subprocess). With default threading, two tuning jobs on one machine ran 30 times slower than one.

## Designing a feed board

For a feed network or RF board (hybrids, splitters, amplifiers, phase steps) taken through to
fabrication files, follow [feed-board.md](feed-board.md): architecture from a cascade (multi-band
phasing and matching included), an ideal schematic on the antenna's real S-parameters, one description
that generates circuit, layout, EM model and Gerbers, pin and ground parasitics before the first EM, EM
of the drawn copper closed with the parts, tuning on orderable values, whole-board stability over the
amplifiers' full bandwidth, tolerances, fabrication files checked and proven with planted faults, the
note that goes with them, and a bring-up plan with pass rules.

## Before a long solve

Write down the expected result and the rule that kills the run. Within two minutes of meshing, read
`Estimated process size` in the run's `proj.sta`: above about 80 % of physical RAM, stop it, because a
solve that pages makes no progress and cannot be resumed.

## Driving the GUI and schematics headless (notes)

- Data Displays without a window: `from keysight.ads import dds` (import before `keysight.ads.dataset`),
  build pages and plots, `f.print_all_pages_to_pdf(pdf)`. `ads_show.py plot` renders a .dds to PNG.
- `db_uu.open_design` opens read-only by default; pass `DesignMode.APPEND` to redraw.
- A VAR block must always hold at least one variable: add yours, then delete the default.
- Hand-written netlists: sweeps need a `SweepPlan` with units on Start/Stop, or they silently run at 0 Hz.
- ADS writes `de_sim.cfg` and `hpeesofsim.cfg` into the working directory.
