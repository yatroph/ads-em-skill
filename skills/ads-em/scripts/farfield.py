"""Far field and axial ratio of a finished Momentum run, per RF port.

For each RF port, excites that port (1 V) with the other ports terminated in
50 ohm, runs Momentum's far-field step (`adsMomWrapper -FF proj proj`) on a
copy of the run's work directory, and splits the field into RHCP and LHCP.

The .vpl input and .fff output formats follow the ADS 2027 help page
em/Computing_Radiation_Patterns.html. Polarization convention: IEEE, e^{jwt},
wave travelling along r = theta x phi, so RHCP = (theta - j phi)/sqrt(2) and
E_R = (E_theta + j E_phi)/sqrt(2), E_L = (E_theta - j E_phi)/sqrt(2).

Normalisation: the .fff field carries an unknown real scale factor, so the pattern is scaled to put its
maximum total |E|^2 at the solver's own Gain from proj.ant (4 pi U_max / P_injected: mismatch excluded,
every loss included). Without that step the dBic numbers mean nothing.

    run_ads.ps1 farfield.py <workspace_dir> lib=<lib> cell=<cell> f=<GHz> [n_ports] [sweep=a:b:step]
                            [sweep_ports=1,2] [mesh_f=GHz] [tag=name] [out=dir] [work=dir]

work= names the run to use: rfpro_run.simulate()'s simulation_path, or its work folder. Without it the
newest run of the cell under <workspace>/simulation/<lib>/<cell>/rfpro is used, and its path is printed.
out= defaults to the folder you ran the command from.

Writes farfield_<tag>.json: per port the hand, axial ratio and XPD at boresight, gain, directivity, and
RHCP/LHCP gain cuts in the phi = 0 and 90 degree planes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

F0_GHZ = 1.57542  # default for library calls only; the command line requires f=<GHz>


def caller_path(p: str) -> Path:
    """A path from the command line, relative to where the user ran run_ads.ps1 (which moves into the
    scripts folder before starting Python and passes the original folder in RUN_ADS_CWD)."""
    return (Path(os.environ.get("RUN_ADS_CWD", ".")) / p).resolve()


def write_vpl(path: Path, driven: int, n_ports: int, f_ghz: float = F0_GHZ) -> None:
    # VISUALIZATIONTYPE 1 is Momentum's 3D output, phi 0..360 in 1 degree steps. The PHI and THETA lines
    # must be there but are ignored for 3D output (ADS help, Computing_Radiation_Patterns). The theta
    # range follows the substrate: over an infinite ground plane only the upper half space radiates, and
    # a real proj.fff holds theta 0..90 (91 x 361 = 32851 directions, checked on ADS 2027); without a
    # ground plane it covers theta 0..180.
    ports = []
    for k in range(1, n_ports + 1):
        amp = 1 if k == driven else 0
        ports.append(
            f"PORT {k},\nUNITS VOLT, UNITS DEG, AMPLITUDE {amp} PHASE 0,\n"
            f"UNITS OHM, UNITS RAD, AMPLITUDE 50 PHASE 0"
        )
    path.write_text(
        "VISUALIZATIONTYPE 1;\n"
        f"PARAMETER FREQUENCY, UNITS GHz,\nPT {f_ghz};\n"
        "PARAMETER PHI, UNITS DEG, PT 0;\n"
        "VAR THETA, UNITS DEG, PT 0;\n" + ";\n".join(ports) + ";\n"
    )


def read_fff(path: Path) -> np.ndarray:
    """Rows of (theta_deg, phi_deg, E_theta complex, E_phi complex) for the first excitation."""
    rows = []
    for line in path.read_text().splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        v = [float(x) for x in s.split()]
        if len(v) == 6:
            rows.append((v[0], v[1], complex(v[2], v[3]), complex(v[4], v[5])))
    return np.array(rows, dtype=object)


def hand(er: float, el: float, ar_db: float) -> str:
    """Name the polarization from the axial ratio, not just the bigger hand: a linear antenna has equal
    RHCP and LHCP, and calling it by whichever is 0.1 dB larger misleads (found by looking at a plot)."""
    big = "RHCP" if er > el else "LHCP"
    if ar_db <= 3:
        return big
    if ar_db >= 15:
        return "linear"
    return f"elliptical, mostly {big}"


def polarization(rows: np.ndarray) -> dict:
    th = rows[:, 0].astype(float)
    ph = rows[:, 1].astype(float)
    et = rows[:, 2].astype(complex)
    ep = rows[:, 3].astype(complex)
    er = (et + 1j * ep) / np.sqrt(2)
    el = (et - 1j * ep) / np.sqrt(2)
    ar = (np.abs(er) + np.abs(el)) / np.maximum(np.abs(np.abs(er) - np.abs(el)), 1e-30)
    b = int(np.argmin(np.abs(th)))  # boresight row (theta = 0)
    if not np.isclose(th[b], 0):
        raise ValueError(f"far field has no theta = 0 direction (closest {th[b]} deg)")
    cone = np.abs(th) <= 30
    return {
        "boresight_hand": hand(abs(er[b]), abs(el[b]), float(20 * np.log10(ar[b]))),
        "boresight_AR_dB": round(float(20 * np.log10(ar[b])), 2),
        "boresight_XPD_dB": round(float(20 * np.log10(max(abs(er[b]), abs(el[b])) / min(abs(er[b]), abs(el[b])))), 1),
        "worst_AR_within_30deg_dB": round(float(20 * np.log10(ar[cone].max())), 2),
        "n_directions": int(len(th)),
        "theta_range": (float(th.min()), float(th.max())),
        "phi_range": (float(ph.min()), float(ph.max())),
    }


def read_ant(path: Path) -> dict:
    """Solver antenna parameters from proj.ant. Gain is 4*pi*U_max / P_injected
    (ADS help, Computing_Radiation_Patterns): mismatch excluded, every loss included."""
    out = {}
    for line in path.read_text().splitlines():
        v = line.split()
        if line.startswith("Gain "):
            out["gain_dB"] = float(v[1])
        elif line.startswith("Directivity "):
            out["directivity_dB"] = float(v[1])
        elif line.startswith("Power radiated"):
            out["power_radiated_W"] = float(v[-1])
    return out


def gain_cuts(rows: np.ndarray, gain_db: float) -> dict:
    """RHCP and LHCP gain (dBic) against theta in the phi = 0 and 90 deg planes.

    The .fff field is normalised by an unknown real factor, so the pattern is scaled
    to put its maximum total |E|^2 over every direction in the file at the solver's own Gain.
    The 3D output has theta 0..180 at every phi (0..90 over an infinite ground plane), so a plane is
    the phi rows plus the phi + 180 rows; the latter are plotted at negative theta. A file without phi + 180 rows gives a
    one-sided cut, and one without the plane at all gives an empty cut."""
    th = rows[:, 0].astype(float)
    ph = rows[:, 1].astype(float)
    et = rows[:, 2].astype(complex)
    ep = rows[:, 3].astype(complex)
    tot = np.abs(et) ** 2 + np.abs(ep) ** 2
    g = 10 ** (gain_db / 10) / tot.max()
    gr = g * np.abs((et + 1j * ep) / np.sqrt(2)) ** 2
    gl = g * np.abs((et - 1j * ep) / np.sqrt(2)) ** 2
    cuts = {}
    for plane in (0, 90):
        fwd = np.where(np.isclose(ph, plane))[0]
        back = np.where(np.isclose(ph, plane + 180))[0]
        fwd = fwd[np.argsort(th[fwd])]
        back = back[np.argsort(th[back])][::-1]
        back = back[~np.isclose(th[back], 0)]  # theta = 0 is already in the forward half
        idx = np.concatenate([back, fwd]).astype(int)
        sign = np.concatenate([-np.ones(len(back)), np.ones(len(fwd))])
        cuts[f"phi{plane}"] = {
            "theta_deg": (sign * th[idx]).tolist(),
            "RHCP_dBic": (10 * np.log10(gr[idx] + 1e-30)).round(3).tolist(),
            "LHCP_dBic": (10 * np.log10(gl[idx] + 1e-30)).round(3).tolist(),
        }
    return cuts


def far_field(work: Path, driven: int, n_ports: int, scratch: Path, f_ghz: float = F0_GHZ,
              cuts: bool = False, cleanup: bool = False, mesh_f: float | None = None) -> dict:
    dst = scratch / f"ff_port{driven}_{f_ghz:g}"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(work, dst)
    # The source run may already hold far-field outputs (simulate(farfield_at=...), or an earlier
    # solve at another frequency). Remove them so a failed step cannot pass off the old ones as new.
    for name in ("proj.fff", "proj.ant", "proj.cvi", "proj.FFe"):
        (dst / name).unlink(missing_ok=True)
    # RFPro's run does not keep surface currents (proj.cvi), which the far-field
    # step needs. Re-solve at F0 only, with current saving on.
    # Switches (tokens confirmed in MomEngine.exe): save_fields_for, SAVECURRENTSINFILE.
    for name in ("proj.opt", "proj.opto", "proj_t3D.opt"):
        opt = dst / name
        if not opt.exists():
            continue
        lines = [ln for ln in opt.read_text().splitlines()
                 if not ln.strip().lower().startswith(("save_fields_for", "savecurrentsinfile"))]
        opt.write_text("\n".join(lines + ["save_fields_for allfrequencies;", "SAVECURRENTSINFILE 1;"]) + "\n")
    # Momentum meshes at the highest frequency it solves, so a lone point at f gets its own
    # mesh; mesh_f adds a fixed top point so every point of a sweep shares one mesh.
    pts = [f_ghz] + ([mesh_f] if mesh_f and mesh_f > f_ghz else [])
    (dst / "proj.sti").write_text("".join(f"PT {x},\n" for x in pts) + "END;\n")
    env = dict(os.environ)
    log = []
    for step in (["-O", "-3D"], ["-FF"]):
        if step == ["-FF"]:
            write_vpl(dst / "proj.vpl", driven, n_ports, f_ghz)
        p = subprocess.run(["cmd", "/c", "adsMomWrapper.bat", *step, "proj", "proj"], cwd=dst,
                           capture_output=True, text=True, env=env)
        log.append((step, p.returncode, (p.stdout + p.stderr)[-800:]))
        if p.returncode != 0:  # MomEngine exits 0 on success, 1 on error
            return {"port": driven, "f_GHz": f_ghz, "error": log}
    fff = dst / "proj.fff"
    if not fff.exists() or not (dst / "proj.ant").exists():
        return {"port": driven, "f_GHz": f_ghz, "error": log}
    rows = read_fff(fff)
    ant = read_ant(dst / "proj.ant")
    out = {"port": driven, "f_GHz": f_ghz, **polarization(rows), **ant}
    if cuts:
        out["cuts"] = gain_cuts(rows, ant["gain_dB"])
    if cleanup:
        shutil.rmtree(dst)
    return out


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    wrk = caller_path(sys.argv[1])
    rest = sys.argv[2:]
    plain = [a for a in rest if "=" not in a]
    n_ports = int(plain[0]) if plain else 2
    opt = dict(a.split("=", 1) for a in rest if "=" in a)
    if "lib" not in opt or "cell" not in opt or "f" not in opt:
        raise SystemExit(__doc__)
    lib, cell = opt["lib"], opt["cell"]
    f0 = float(opt["f"])
    if "work" in opt:
        work = caller_path(opt["work"])
        work = work if work.name == "work" else work / "work"
    else:
        # RFPro numbers its runs <analysis>/<simulation>; a rerun of the cell lands in a new folder.
        runs = sorted((wrk / "simulation" / lib / cell / "rfpro").glob("*/*/work/proj.log"),
                      key=lambda p: p.stat().st_mtime)
        if not runs:
            raise SystemExit(f"no RFPro run of {lib}/{cell} under {wrk / 'simulation'}; pass work=<dir>")
        work = runs[-1].parent
        print(f"using the newest run of {cell}: {work}" + (f" (of {len(runs)}; pass work= for another)"
                                                           if len(runs) > 1 else ""), file=sys.stderr)
    if not work.is_dir():
        raise SystemExit(f"{work}: no such run folder")
    out_dir = caller_path(opt.get("out", "."))
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = f"{wrk.name}_{cell}"  # one output per cell
    tag += f"_{opt['tag']}" if "tag" in opt else ""
    mesh_f = float(opt["mesh_f"]) if "mesh_f" in opt else None
    scratch = out_dir / f"ff_{tag}"  # re-solve copies stay out of the workspace
    scratch.mkdir(exist_ok=True)
    results = [far_field(work, k, n_ports, scratch, f_ghz=f0, cuts=True, mesh_f=mesh_f)
               for k in range(1, n_ports + 1)]
    (out_dir / f"farfield_{tag}.json").write_text(json.dumps(results, indent=1))
    print(json.dumps([{k: v for k, v in r.items() if k != "cuts"} for r in results], indent=1))
    if "sweep" in opt:
        # Boresight AR and gain against frequency; one re-solve per point and port.
        a, b, s = (float(x) for x in opt["sweep"].split(":"))
        sweep = []
        for f in np.round(np.arange(a, b + s / 2, s), 5):
            for k in [int(x) for x in opt.get("sweep_ports", ",".join(map(str, range(1, n_ports + 1)))).split(",")]:
                r = far_field(work, k, n_ports, scratch, f_ghz=float(f), cleanup=True, mesh_f=mesh_f)
                sweep.append(r)
                print(json.dumps({x: r.get(x) for x in ("port", "f_GHz", "boresight_hand", "boresight_AR_dB", "gain_dB")}), flush=True)
        (out_dir / f"farfield_{tag}_sweep.json").write_text(json.dumps(sweep, indent=1))
