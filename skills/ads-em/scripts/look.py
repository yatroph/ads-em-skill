"""Pictures to look at before reporting a result: the layout as solved, the S-parameters, the pattern.

Numbers can pass every check while the model is wrong: a pin on the wrong layer, a patch drawn in the
wrong units, a feed on the wrong edge, a beam pointing into the ground. These render without the GUI;
open each PNG and look at it (see SKILL.md, "Look before you report").

    run_ads.ps1 look.py layout <workspace> <lib> <cell> [subst=<file>.subst] [out.png]
                                                    every shape by layer, pins named, the stack
    python look.py sparams <proj.afs | file.sNp> [n_ports] [out.png]   |S| in dB, minima marked, passivity
    python look.py pattern <farfield_*.json> [out.png]              RHCP and LHCP cuts per port

layout needs ADS's Python (run_ads.ps1); the other two run in any Python with numpy and matplotlib.
Each also prints a short text summary of what the picture should show, so the two can be compared.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np


def caller_path(p: str) -> Path:
    return (Path(os.environ.get("RUN_ADS_CWD", ".")) / p).resolve()


def _plt():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    return plt


def stack(subst: Path) -> list[str]:
    """The substrate stack, top to bottom, from a .subst file: what the picture of the metal cannot show."""
    import re

    text = subst.read_text(errors="ignore")
    body = text[text.find("<stack"):text.find("</stack>")]
    rows = []
    for tag in re.finditer(r"<(material|interface)\b([^>]*)/>", body):
        attrs = dict(re.findall(r'(\w+)="([^"]*)"', tag.group(2)))
        name, thick, unit = attrs.get("materialname", ""), attrs.get("thick", ""), attrs.get("thickunit", "")
        if tag.group(1) == "material":
            rows.append(f"{name or '?'}" + (f"  {thick} {unit}" if thick else "  (open)"))
        elif attrs.get("groundplane") == "1":
            rows.append(f"--- ground plane ({name}), infinite ---")
        else:
            rows.append("--- interface ---")
    layers = re.findall(r'<layer\b[^>]*layer="(\d+)"[^>]*index="(\d+)"[^>]*materialname="([^"]*)"', text)
    metal = "metal: " + ", ".join(f"layer {l} on interface {i} ({m})" for l, i, m in layers)
    return (rows[::-1] if rows else ["(no stack found)"]) + [metal, "interfaces count from 0 at the bottom"]


def layout(wrk: Path, lib: str, cell: str, out: Path, subst: str | None = None) -> dict:
    """Draw the layout cell as Momentum will see it: polygons and circles per layer, pins as crosses,
    and the substrate stack as text when subst (a .subst file name in the library) is given."""
    import keysight.ads.de as de
    from keysight.ads import ael
    from keysight.ads.de import db_uu as db

    plt = _plt()
    from matplotlib.patches import Polygon as MplPolygon

    ws = de.open_workspace(str(wrk))
    try:
        d = db.open_design(f"{lib}:{cell}:layout")
        box = d.bbox
        layers, pins, unknown = {}, [], []

        def name_of(layer: int) -> str:
            try:
                return str(ael.call.tech_get_layer_name(lib, layer))
            except Exception:
                return f"layer {layer}"

        fig, ax = plt.subplots(figsize=(8, 8))
        colours = plt.rcParams["axes.prop_cycle"].by_key()["color"]
        for s in d.shapes:
            kind = type(s).__name__
            lname = name_of(s.layer)
            colour = colours[sorted(set(layers) | {lname}).index(lname) % len(colours)]
            if kind == "Dot":
                pin = s.pin
                p = s.location
                label = pin.term_name if pin is not None else "dot (no pin)"
                pins.append({"name": label, "x_mm": round(float(p.x), 4), "y_mm": round(float(p.y), 4), "layer": lname})
                ax.plot(p.x, p.y, "x", color="red", ms=12, mew=2)
                ax.annotate(f"{label}\n({p.x:g}, {p.y:g}) {lname}", (p.x, p.y), xytext=(6, 6),
                            textcoords="offset points", fontsize=8, color="red")
                continue
            try:
                g = s.get_gen_polygon_without_arcs()
            except RuntimeError:
                unknown.append(kind)
                continue
            pts = [(float(q.x), float(q.y)) for q in g.outer_boundary.points]
            layers.setdefault(lname, 0)
            layers[lname] += 1
            ax.add_patch(MplPolygon(pts, closed=True, alpha=0.35, fc=colour, ec=colour, lw=1.5,
                                    label=lname if layers[lname] == 1 else None))
            for h in g.holes:
                ax.add_patch(MplPolygon([(float(q.x), float(q.y)) for q in h.points], closed=True, fc="white", ec=colour))
        w, h = box.upper_right.x - box.lower_left.x, box.upper_right.y - box.lower_left.y
        pad = 0.08 * max(w, h)
        ax.set_xlim(box.lower_left.x - pad, box.upper_right.x + pad)
        ax.set_ylim(box.lower_left.y - pad, box.upper_right.y + pad)
        ax.set_aspect("equal")
        ax.axhline(0, color="0.8", lw=0.5)
        ax.axvline(0, color="0.8", lw=0.5)
        ax.set_xlabel("x (layout units)")
        ax.set_ylabel("y (layout units)")
        ax.set_title(f"{lib}:{cell}  extent {w:g} x {h:g}  ({len(pins)} pins)")
        ax.legend(loc="upper right", fontsize=8)
        stack_rows = stack(wrk / lib / subst) if subst else ["substrate not given: pass subst=<file>.subst"]
        ax.text(1.02, 0.0, "stack, top to bottom:\n" + "\n".join(stack_rows), transform=ax.transAxes,
                fontsize=7, family="monospace", va="bottom", ha="left", bbox=dict(fc="white", ec="0.7"))
        fig.savefig(out, dpi=110, bbox_inches="tight")
        plt.close(fig)
    finally:
        ws.close()
    summary = {"png": str(out), "extent": [round(float(w), 4), round(float(h), 4)], "layers": layers,
               "stack_top_to_bottom": stack_rows,
               "pins": pins, "shapes_not_drawn": unknown}
    print(json.dumps(summary, indent=1))
    return summary


def sparams(path: Path, n: int | None, out: Path) -> dict:
    plt = _plt()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from checks import largest_singular, read_touchstone

    if path.suffix.lower() in (".afs", ".cti"):
        from rfio import read_cti

        f, Sd = read_cti(path)
        n = n or max(i for i, _ in Sd)
        S = np.array([[Sd[(i, j)] for j in range(1, n + 1)] for i in range(1, n + 1)]).transpose(2, 0, 1)
    else:
        import re

        n = n or int(re.search(r"s(\d+)p$", path.suffix.lower()).group(1))
        f, S = read_touchstone(path, n)
    db = 20 * np.log10(np.abs(S) + 1e-30)
    fg = f / 1e9
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(9, 7), sharex=True, height_ratios=[3, 1])
    minima = {}
    for i in range(n):
        line, = a1.plot(fg, db[:, i, i], lw=1.8, label=f"S{i + 1}{i + 1}")
        k = int(np.argmin(db[:, i, i]))
        minima[f"S{i + 1}{i + 1}"] = {"f_GHz": round(float(fg[k]), 4), "dB": round(float(db[k, i, i]), 2)}
        if n <= 8:
            a1.annotate(f"{fg[k]:.4f} GHz\n{db[k, i, i]:.1f} dB", (fg[k], db[k, i, i]), fontsize=7,
                        color=line.get_color(), xytext=(4, -14), textcoords="offset points")
    if n <= 4:
        for i in range(n):
            for j in range(i):
                a1.plot(fg, db[:, i, j], "--", lw=1, label=f"S{i + 1}{j + 1}")
    a1.axhline(-10, color="0.6", lw=0.6, ls=":")
    a1.set_ylabel("|S| (dB)")
    a1.legend(fontsize=7, ncol=4)
    a1.set_title(f"{path.name}: {n} ports, {len(f)} frequencies")
    sv = largest_singular(S)
    a2.plot(fg, sv, color="k", lw=1.2)
    a2.axhline(1, color="red", lw=0.8)
    a2.set_ylabel("largest\nsingular value")
    a2.set_xlabel("frequency (GHz)")
    fig.savefig(out, dpi=110, bbox_inches="tight")
    plt.close(fig)
    summary = {"png": str(out), "band_GHz": [round(float(fg[0]), 4), round(float(fg[-1]), 4)],
               "minima": minima, "largest_singular_value": round(float(sv.max()), 5)}
    print(json.dumps(summary, indent=1))
    return summary


def pattern(path: Path, out: Path) -> dict:
    plt = _plt()
    ports = json.loads(path.read_text())
    ports = [p for p in ports if "cuts" in p]
    if not ports:
        raise SystemExit(f"{path}: no cuts (run farfield.py, which writes them)")
    fig, axes = plt.subplots(len(ports), 2, figsize=(10, 3.6 * len(ports)), squeeze=False)
    summary = []
    for row, p in zip(axes, ports):
        peaks = {}
        for ax, plane in zip(row, ("phi0", "phi90")):
            c = p["cuts"][plane]
            th = np.array(c["theta_deg"])
            r, l = np.array(c["RHCP_dBic"]), np.array(c["LHCP_dBic"])
            total = 10 * np.log10(10 ** (r / 10) + 10 ** (l / 10))  # the two hands add in power
            for name, g, style in (("RHCP", r, "-"), ("LHCP", l, "--"), ("total", total, ":")):
                ax.plot(th, g, style, lw=1.6 if name != "total" else 1.2, color="k" if name == "total" else None,
                        label=name if name != "total" else "total (RHCP + LHCP)")
                k = int(np.argmax(g))
                peaks[f"{plane} {name}"] = [round(float(th[k]), 1), round(float(g[k]), 2)]
            ax.set_ylim(max(-40, min(ax.get_ylim()[0], -30)), p["gain_dB"] + 3)
            ax.axhline(p["gain_dB"], color="red", lw=0.6, ls=":", label="solver gain (peak of total)")
            ax.set_xlabel("theta (deg); negative = phi + 180 side")
            ax.set_ylabel("gain (dBic)")
            ax.set_title(f"port {p['port']} ({p.get('boresight_hand', '?')}), {p['f_GHz']} GHz, "
                         f"{plane.replace('phi', 'phi = ')} deg; gain {p['gain_dB']:.2f} dBi")
            ax.legend(fontsize=8)
            ax.grid(alpha=0.3)
        summary.append({"port": p["port"], "f_GHz": p["f_GHz"], "gain_dB": round(p["gain_dB"], 2),
                        "polarization": p.get("boresight_hand"),
                        "peaks_[theta_deg, dBic]": peaks})
    fig.tight_layout()
    fig.savefig(out, dpi=110, bbox_inches="tight")
    plt.close(fig)
    print(json.dumps({"png": str(out), "ports": summary}, indent=1))
    return {"png": str(out), "ports": summary}


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    cmd, *a = sys.argv[1:]
    if cmd == "layout" and len(a) >= 3:
        opt = dict(x.split("=", 1) for x in a[3:] if "=" in x)
        pngs = [x for x in a[3:] if x.endswith(".png")]
        out = caller_path(pngs[0]) if pngs else caller_path(f"layout_{a[1]}_{a[2]}.png")
        layout(caller_path(a[0]), a[1], a[2], out, opt.get("subst"))
    elif cmd == "sparams":
        p = caller_path(a[0])
        n = int(a[1]) if len(a) > 1 and a[1].isdigit() else None
        out = caller_path(a[-1]) if a[-1].endswith(".png") else p.with_name(f"sparams_{p.parent.name}_{p.stem}.png")
        sparams(p, n, out)
    elif cmd == "pattern":
        p = caller_path(a[0])
        out = caller_path(a[1]) if len(a) > 1 else p.with_suffix(".png")
        pattern(p, out)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
