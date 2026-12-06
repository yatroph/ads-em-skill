"""Feed network tools on N-port data, in plain numpy: no ADS needed.

    py feednet.py health <file.sNp> [write=<out.sNp>]
        reciprocity and passivity of a supplied N-port (a vendor's or another solver's export) over frequency;
        write= saves the reciprocal part (S + S^T)/2 to design on. Exit 1 if either check fails.
    py feednet.py activez <file.sNp> pins=1,2,3,4 f=<GHz> [sense=-1]
        active impedance of each pin of a sequentially rotated group, both numbering directions.

Library use (see feed-board.md for the process these serve):
    health, symmetrize            check and repair a supplied antenna file before designing on it
    interp_z                      interpolate an N-port between its points through Z, not S (high-Q pins)
    close                         terminate an EM solve's internal ports (part pads, antenna pins) and keep the rest
    series_s, part_z, add_series_l  two-ports and simple part models to close with
    modes, check_sense            co/cross-polarized content of a rotated drive, and the RHCP/LHCP check on pin phases
    active_z, mappings            active impedance per pin; both directions of an unknown port numbering
    descend, monte_carlo          tune on orderable values; tolerance spread
    planted                       prove a set of checks catches the faults it exists for
    one_thread_env                environment for parallel numpy jobs (one BLAS thread each)

Convention for polarization: pins 1..N go counter-clockwise seen from the side the antenna radiates to.
sense = -1: each pin lags the previous one by 360/N degrees, which is RHCP toward that side (IEEE);
sense = +1 is LHCP. A drive's sense sets the polarization on the axis of a rotationally symmetric antenna.
"""

from __future__ import annotations

import itertools
import os
import sys
from pathlib import Path

import numpy as np

Z0 = 50.0


# ----------------------------------------------------------------------------- conversions
def z_from_s(S, z0=Z0):
    S = np.asarray(S, complex)
    eye = np.eye(S.shape[-1])
    return z0 * (eye + S) @ np.linalg.inv(eye - S)


def s_from_z(Z, z0=Z0):
    Z = np.asarray(Z, complex)
    eye = np.eye(Z.shape[-1])
    return (Z - z0 * eye) @ np.linalg.inv(Z + z0 * eye)


# ----------------------------------------------------------------------------- supplied N-port files
def health(f, S, tol=1e-3, recip_tol=0.01):
    """Reciprocity and passivity of S (F x n x n) over frequency.

    A passive antenna or board is reciprocal (S = S^T) and passive (largest singular value <= 1). An exported
    file that fails either was solved on too coarse a mesh, or was fitted or interpolated outside its data.
    Returns a dict; 'ok' is False when the largest singular value exceeds 1 + tol or max |S - S^T| exceeds
    recip_tol (an export rounded to four digits shows a few 1e-3 of asymmetry on a sound solve)."""
    f, S = np.asarray(f, float), np.asarray(S, complex)
    asym = np.abs(S - S.transpose(0, 2, 1)).max(axis=(1, 2))
    sv = np.linalg.svd(S, compute_uv=False)[:, 0]
    sv_sym = np.linalg.svd(symmetrize(S), compute_uv=False)[:, 0]
    ka, ks = int(np.argmax(asym)), int(np.argmax(sv))
    bad = f[sv > 1 + tol]
    return {
        "reciprocity_max": float(asym[ka]), "reciprocity_at_Hz": float(f[ka]),
        "sigma_max": float(sv[ks]), "sigma_at_Hz": float(f[ks]),
        "sigma_max_symmetrized": float(sv_sym.max()),
        "non_passive_Hz": [float(x) for x in bad],
        "reciprocal": bool(asym[ka] <= recip_tol), "passive": bool(sv[ks] <= 1 + tol),
        "ok": bool(asym[ka] <= recip_tol and sv[ks] <= 1 + tol),
    }


def symmetrize(S):
    """The reciprocal part (S + S^T)/2. Design on it when a supplied file is not reciprocal, and report every
    result on the raw file too. It does not make a non-passive file passive: check health() again."""
    S = np.asarray(S, complex)
    return (S + np.swapaxes(S, -1, -2)) / 2


def interp_z(f, S, fq, z0=Z0):
    """N-port at frequencies fq through a cubic spline of Z = z0 (I + S)(I - S)^-1.

    A pin with small R and a steep reactance (a short monopole or arm well off its own resonance) moves fast
    around the edge of the Smith chart; a straight line in S between two file points cuts inside that circle
    and reads the resistance wrong, by tens of percent on high-Q pins, where the Z spline stays within a
    fraction of a percent. Near a sharp parallel resonance it is the other way round, so measure it on the
    file: loo_error(). Needs scipy."""
    from scipy.interpolate import CubicSpline

    Zq = CubicSpline(np.asarray(f, float), z_from_s(S, z0), axis=0)(np.atleast_1d(fq))
    return s_from_z(Zq, z0)


def interp_s_linear(f, S, fq):
    """Linear interpolation of S itself, element by element."""
    f, S, fq = np.asarray(f, float), np.asarray(S, complex), np.atleast_1d(fq)
    out = np.empty((len(fq),) + S.shape[1:], complex)
    for i, j in itertools.product(range(S.shape[1]), range(S.shape[2])):
        out[:, i, j] = np.interp(fq, f, S[:, i, j].real) + 1j * np.interp(fq, f, S[:, i, j].imag)
    return out


def loo_error(f, S, band=None, z0=Z0):
    """Which interpolation holds this file? Leave out every other point, rebuild those points from the rest with
    each method, and return {method: worst relative error of each pin's resistance} inside band (Hz, Hz).
    The error at the full grid is smaller than this (half the spacing), but the ranking carries over."""
    f, S = np.asarray(f, float), np.asarray(S, complex)
    keep, test = np.arange(0, len(f), 2), np.arange(1, len(f) - 1, 2)
    if band:
        test = test[(f[test] >= band[0]) & (f[test] <= band[1])]
    if len(test) == 0:
        raise ValueError("no left-out point inside the band: widen it or use a finer file")
    R = np.diagonal(z_from_s(S[test], z0), axis1=1, axis2=2).real
    out = {}
    for name, fn in (("z_spline", interp_z), ("s_linear", interp_s_linear)):
        Ri = np.diagonal(z_from_s(fn(f[keep], S[keep], f[test]), z0), axis1=1, axis2=2).real
        out[name] = float(np.max(np.abs(Ri - R) / np.maximum(np.abs(R), 1e-3)))
    return out


# ----------------------------------------------------------------------------- parts and closing
def series_s(z, z0=Z0):
    """2-port S of an impedance z in series between two ground-referenced ports (a part across two pad ports)."""
    z = np.asarray(z, complex)
    d = z + 2 * z0
    return np.stack([np.stack([z / d, 2 * z0 / d], -1), np.stack([2 * z0 / d, z / d], -1)], -2)


def part_z(kind, value, f, esl=0.0, esr=0.0, q=None, q_at=None, srf=None, cpar=0.0):
    """Impedance of a two-terminal part at f (Hz). kind 'L', 'C' or 'R'; value in H, F or ohm.

    esl, esr: series parasitics (a capacitor's are about 0.3 nH and 0.1-0.2 ohm in 0402; take them from the
    vendor's model when there is one). q, q_at: an inductor's Q at q_at Hz, scaled as sqrt(f) away from it (an
    assumption; use the vendor's measured Q(f) when it matters). srf: self-resonance (Hz) as a parallel C.
    cpar: parallel capacitance of a resistor. 'open' and 'short' give a DNP footprint and a jumper."""
    f = np.asarray(f, float)
    w = 2 * np.pi * f
    if kind == "open":
        return np.full_like(w, 1e12, dtype=complex)
    if kind == "short":
        return np.full_like(w, 0.02, dtype=complex)
    if kind == "C":
        return 1 / (1j * w * value) + 1j * w * esl + esr
    if kind == "L":
        z = 1j * w * value + esr
        if q:
            z = z + w * value / (q * np.sqrt(f / (q_at or f)))
        if srf:
            z = 1 / (1 / z + 1j * w / ((2 * np.pi * srf) ** 2 * value))
        return z
    if kind == "R":
        z = value + 1j * w * esl
        return z if not cpar else 1 / (1 / z + 1j * w * cpar)
    raise ValueError(kind)


def add_series_l(S, f, L, z0=Z0):
    """Every port of S seen through a series inductance L (H): a wire or pin the solve left out."""
    Z = z_from_s(S, z0)
    n = Z.shape[-1]
    return s_from_z(Z + (1j * 2 * np.pi * np.asarray(f, float))[:, None, None] * L * np.eye(n), z0)


def close(S, ext, loads):
    """Terminate the internal ports of an EM solve and keep the external ones.

    S: F x n x n, every port of the drawn copper (each part pad to ground, each antenna pin, each output).
    ext: indices of the ports left as outputs. loads: list of (port indices, S_load F x k x k) that together
    terminate every other port exactly once: series_s(part_z(...)) across a part's two pad ports, the antenna's
    N-port on its pins, a 1-port on a single pad.

    Returns (Sx F x e x e, inc, ref, internal): inc[f, :, d] are the waves going into the loads and ref[f, :, d]
    the waves coming back, for a unit wave into output d, rows in the order of `internal`. The power an
    antenna accepts from output d is sum(|inc|^2 - |ref|^2) over its pin rows."""
    S = np.asarray(S, complex)
    F, n, _ = S.shape
    ext = list(ext)
    internal = [i for i in range(n) if i not in ext]
    pos = {p: k for k, p in enumerate(internal)}
    M = len(internal)
    ST = np.zeros((F, M, M), complex)
    seen = []
    for idx, SL in loads:
        k = [pos[i] for i in idx]
        SL = np.broadcast_to(np.asarray(SL, complex), (F, len(k), len(k)))
        ST[:, np.ix_(k, k)[0], np.ix_(k, k)[1]] = SL
        seen += list(idx)
    if sorted(seen) != internal:
        missing = sorted(set(internal) - set(seen))
        twice = sorted({i for i in seen if seen.count(i) > 1})
        raise ValueError(f"loads must terminate each internal port once: missing {missing}, twice {twice}")
    Sii = S[:, internal][:, :, internal]
    Sie = S[:, internal][:, :, ext]
    Sei = S[:, ext][:, :, internal]
    See = S[:, ext][:, :, ext]
    ref = np.linalg.solve(np.eye(M) - ST @ Sii, ST @ Sie)   # waves from the loads back into the copper
    inc = Sii @ ref + Sie                                    # waves from the copper into the loads
    return See + Sei @ ref, inc, ref, internal


# ----------------------------------------------------------------------------- rotated groups
def modes(a, sense=-1):
    """Co- and cross-sense content of a drive a (N pins, counter-clockwise): complex amplitudes whose squared
    magnitudes are the power fractions in the wanted rotation and the opposite one."""
    a = np.asarray(a, complex)
    N = a.shape[-1]
    k = np.arange(N)
    co = (a * np.exp(-sense * 2j * np.pi * k / N)).sum(-1) / N
    cx = (a * np.exp(sense * 2j * np.pi * k / N)).sum(-1) / N
    return co, cx


def xpd_db(a, sense=-1):
    """Cross-polar discrimination of the drive itself, in dB (the antenna adds its own)."""
    co, cx = modes(a, sense)
    return 20 * np.log10(np.abs(co) / np.maximum(np.abs(cx), 1e-15))


def check_sense(phase_deg, want, tol_deg=20.0):
    """Do the pin phases (deg, pins counter-clockwise from the radiating side) give the wanted hand?

    want: 'RHCP' or 'LHCP'. Returns (ok, text). Run it on the solved pin waves of the finished board, every band,
    both numbering directions, and plant a mirrored board to show it fails: a feed in the wrong sense passes
    every match and loss check."""
    ph = np.asarray(phase_deg, float)
    N = len(ph)
    ideal = (-360.0 / N if want == "RHCP" else 360.0 / N) * np.arange(N)
    err = (ph - ph[0] - ideal + 180) % 360 - 180
    steps = (np.diff(ph) + 180) % 360 - 180
    got = "RHCP" if np.mean(steps) < 0 else "LHCP"
    ok = got == want and float(np.max(np.abs(err))) <= tol_deg
    return bool(ok), f"steps {np.round(steps).astype(int).tolist()} deg ({got}), worst error {np.max(np.abs(err)):.0f} deg"


def mappings(N):
    """Both directions of a numbering whose direction is unknown: forward [0..N-1] and reversed [0, N-1, ..., 1].
    Design for both and tune on the worse one; the reversed one swaps RHCP and LHCP for the same drive."""
    fwd = list(range(N))
    return {"fwd": fwd, "rev": [0] + fwd[:0:-1]}


def active_z(S, pins, sense=-1, z0=Z0):
    """Active impedance at each pin (F x N) for the rotated drive of the given sense, the others driven too."""
    S = np.asarray(S, complex)
    N = len(pins)
    a = np.exp(sense * 2j * np.pi * np.arange(N) / N)
    b = S[:, pins][:, :, pins] @ a
    g = b / a
    return z0 * (1 + g) / (1 - g)


# ----------------------------------------------------------------------------- tuning and tolerances
def descend(start, options, score, pairs=(), rounds=8, log=None):
    """Coordinate descent over orderable values: each key over options(key, current) in turn, then pairs of keys
    that act together (series and shunt of one match), until nothing improves. score(values) -> float, larger
    is better; make it the worst case over bands and numbering directions, with any floor (XPD) as a penalty,
    or the search trades the floor away. Returns (values, score)."""
    g = dict(start)
    best = score(g)
    if not np.isfinite(best):
        raise ValueError(f"score of the start values is {best}: fix the start or the score before tuning")
    for rnd in range(rounds):
        improved = False
        for k in list(g):
            for o in options(k, g[k]):
                t = dict(g, **{k: o})
                s = score(t)
                if s > best + 1e-9:
                    best, g, improved = s, t, True
        for a, b in pairs:
            for oa, ob in itertools.product(options(a, g[a]), options(b, g[b])):
                t = dict(g, **{a: oa, b: ob})
                s = score(t)
                if s > best + 1e-9:
                    best, g, improved = s, t, True
        if log:
            log(f"round {rnd}: {best:.4f}")
        if not improved:
            break
    return g, best


def monte_carlo(nominal, tol, metric, n=500, seed=1):
    """metric(values) for n boards with each value drawn uniformly within +-tol[key] (absolute, same units).
    Run it once with every tolerance zero and require the nominal result back, and once with one part moved,
    and require a change, before trusting the spread. Returns the n results in draw order."""
    rng = np.random.default_rng(seed)
    keys = list(nominal)
    out = []
    for _ in range(n):
        v = {k: nominal[k] + rng.uniform(-1, 1) * tol.get(k, 0.0) for k in keys}
        out.append(metric(v))
    return out


def planted(checks, design, faults):
    """A set of checks is only as good as the faults it catches. checks: {name: fn(design) -> bool};
    faults: {name: fn(design) -> broken copy}. The design must pass every check and each fault must fail at
    least one. Returns {"clean": [failing check names], "faults": {fault: [checks that caught it]}, "ok": bool}."""
    clean = [c for c, fn in checks.items() if not fn(design)]
    caught = {}
    for fname, mutate in faults.items():
        bad = mutate(design)
        caught[fname] = [c for c, fn in checks.items() if not fn(bad)]
    return {"clean": clean, "faults": caught, "ok": not clean and all(caught.values())}


def one_thread_env(base=None):
    """Environment for a child numpy job when several run at once: one BLAS thread each. With the default
    threading two jobs on one machine ran 30 times slower than one. Set it before numpy is imported, so pass it
    to subprocess (env=one_thread_env()) rather than setting it inside a running script."""
    env = dict(os.environ if base is None else base)
    for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        env[k] = "1"
    return env


# ----------------------------------------------------------------------------- command line
def _snp(path):
    import re

    from checks import read_touchstone

    p = Path(path)
    n = int(re.search(r"s(\d+)p$", p.suffix.lower()).group(1))
    return (*read_touchstone(p, n), n)


def main(argv):
    if len(argv) < 2 or argv[0] not in ("health", "activez"):
        print(__doc__)
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    cmd, path, *rest = argv
    kw = dict(a.split("=", 1) for a in rest if "=" in a)
    f, S, n = _snp(path)
    if cmd == "health":
        h = health(f, S)
        print(f"{Path(path).name}: {n} ports, {len(f)} points, {f[0] / 1e9:.4f}-{f[-1] / 1e9:.4f} GHz")
        print(f"  reciprocity: max |S - S^T| {h['reciprocity_max']:.4f} at {h['reciprocity_at_Hz'] / 1e9:.4f} GHz"
              f" -> {'reciprocal' if h['reciprocal'] else 'NOT RECIPROCAL'}")
        print(f"  passivity: largest singular value {h['sigma_max']:.4f} at {h['sigma_at_Hz'] / 1e9:.4f} GHz"
              f" -> {'passive' if h['passive'] else 'NOT PASSIVE'}"
              + (f" at {len(h['non_passive_Hz'])} of {len(f)} points (first {h['non_passive_Hz'][0] / 1e9:.4f},"
                 f" last {h['non_passive_Hz'][-1] / 1e9:.4f} GHz)" if h["non_passive_Hz"] else ""))
        print(f"  (S + S^T)/2: largest singular value {h['sigma_max_symmetrized']:.4f}")
        if "write" in kw:
            from rfio import write_touchstone

            write_touchstone(Path(kw["write"]), f, symmetrize(S), f"(S + S^T)/2 of {Path(path).name}")
            print(f"  wrote {kw['write']}: design on it, and report results on the raw file too")
        return 0 if h["ok"] else 1
    if "pins" not in kw or "f" not in kw:
        print(__doc__)
        return 2
    pins = [int(x) - 1 for x in kw["pins"].split(",")]
    fq = float(kw["f"]) * 1e9
    if not f[0] <= fq <= f[-1]:
        print(f"f={kw['f']} GHz is outside the file ({f[0] / 1e9:.4f}-{f[-1] / 1e9:.4f} GHz)")
        return 2
    sense = int(kw.get("sense", -1))
    Sq = interp_z(f, S, [fq])
    for name, order in mappings(len(pins)).items():
        z = active_z(Sq, [pins[i] for i in order], sense)[0]
        print(f"{name} {[pins[i] + 1 for i in order]}: " + ", ".join(f"{x.real:.1f}{x.imag:+.1f}j" for x in z))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
