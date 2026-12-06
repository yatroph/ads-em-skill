"""Offline tests: file readers, writers and checks, no ADS needed.

    py tests/test_offline.py        (or: python -m pytest tests)
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ads-em" / "scripts"))

from checks import largest_singular, ports, read_touchstone  # noqa: E402
from rfio import read_lna_s2p, read_s1p, write_touchstone  # noqa: E402
from farfield import hand  # noqa: E402
from rfpro_run import natural_key  # noqa: E402

TMP = Path(tempfile.mkdtemp())
F = np.linspace(1e9, 2e9, 7)


def random_s(n, seed=1):
    rng = np.random.default_rng(seed)
    return (rng.normal(size=(7, n, n)) + 1j * rng.normal(size=(7, n, n))) * 0.2


def test_touchstone_round_trip():
    for n in (1, 2, 3, 5):
        S = random_s(n)
        p = TMP / f"t.s{n}p"
        write_touchstone(p, F, S, "round trip")
        f2, S2 = read_touchstone(p, n)
        assert np.allclose(F, f2) and np.allclose(S, S2, atol=1e-8), n
        _, s11 = read_s1p(p)
        assert np.allclose(s11, S[:, 0, 0], atol=1e-8), n


def test_two_port_order():
    S = np.zeros((7, 2, 2), complex)
    S[:, 1, 0], S[:, 0, 1] = 0.9, 0.01  # S21 large, S12 small: a swap would show
    p = TMP / "asym.s2p"
    write_touchstone(p, F, S, "asymmetric")
    _, S2 = read_touchstone(p, 2)
    assert np.allclose(S2[:, 1, 0], 0.9) and np.allclose(S2[:, 0, 1], 0.01)


def amplifier_s2p(path):
    """A vendor-style amplifier .s2p in dB/deg (S11 S21 S12 S22) with a trailing noise block."""
    lines = ["# GHz S DB R 50"]
    for f in (0.5, 1.0, 1.5, 2.0):
        lines.append(f"{f} -10 170 20 90 -30 10 -12 -60")
    lines += ["! Noise parameters", "0.5 0.8 0.1 10 0.2", "1.0 0.9 0.1 20 0.2"]
    path.write_text("\n".join(lines) + "\n")


def test_noise_block_is_not_s_data():
    p = TMP / "amp.s2p"
    amplifier_s2p(p)
    fa, Sa, nf = read_lna_s2p(p)
    fb, s11 = read_s1p(p)
    fc, Sc = read_touchstone(p, 2)
    assert len(fa) == len(fb) == len(fc) == 4 and len(nf) == 2
    assert np.allclose(s11, Sa[:, 0, 0]) and np.allclose(Sc, Sa)
    assert np.allclose(abs(Sc[:, 1, 0]), 10.0)  # S21 = +20 dB lands in S21, not S12


def test_passivity_flags_gain():
    p = TMP / "amp.s2p"
    amplifier_s2p(p)
    _, S = read_touchstone(p, 2)
    assert largest_singular(S).max() > 1  # an amplifier is active by design
    assert largest_singular(np.eye(3)[None] * 0.5).max() <= 1


def test_port_order():
    assert not ports(["P1", "P2", "P10"])
    assert ports(["P01", "P02", "P10"])
    assert sorted(["P10", "P2", "P1", "P9"], key=natural_key) == ["P1", "P2", "P9", "P10"]


def test_polarization_label():
    assert hand(1.0, 0.98, 38.0) == "linear"  # equal hands: not RHCP just because it is 0.2 dB bigger
    assert hand(1.0, 0.1, 1.7) == "RHCP"
    assert hand(0.1, 1.0, 1.7) == "LHCP"
    assert hand(1.0, 0.5, 9.5).startswith("elliptical")


def test_touchstone_renormalises_to_50_ohm():
    p = TMP / "r75.s1p"
    p.write_text("# GHz S RI R 75\n1.0 0 0\n2.0 0.2 0\n")       # matched to 75 ohm, then 75 * 1.5 ohm
    _, S = read_touchstone(p, 1)
    assert np.allclose(S[:, 0, 0], [(75 - 50) / 125, (112.5 - 50) / 162.5])


# ----------------------------------------------------------------------------- feednet
import feednet as fn_  # noqa: E402


def circulant(c):
    n = len(c)
    return np.array([[c[(j - i) % n] for j in range(n)] for i in range(n)], complex)


def test_health_and_symmetrize():
    f = np.linspace(1e9, 2e9, 5)
    S = np.repeat(circulant([0.3, 0.2j, 0.1, 0.2j])[None], 5, 0)
    assert fn_.health(f, S)["ok"]
    bad = S.copy()
    assert fn_.health(f, S + np.array([[0, 0.003, 0, 0]] + [[0] * 4] * 3))["reciprocal"]  # export rounding passes
    bad[:, 0, 1] += 0.3                       # planted: one transfer term not reciprocal
    h = fn_.health(f, bad)
    assert not h["reciprocal"] and abs(h["reciprocity_max"] - 0.3) < 1e-12
    assert fn_.health(f, fn_.symmetrize(bad))["reciprocal"]
    gain = S * 4                              # planted: data that makes power
    h = fn_.health(f, gain)
    assert h["reciprocal"] and not h["passive"] and len(h["non_passive_Hz"]) == 5


def s1(zf):
    return lambda f: ((zf(f) - 50) / (zf(f) + 50))[:, None, None]


W0 = 2 * np.pi * 1.575e9
# a high-Q series pin: small R, large inductive reactance at 1.575 GHz, steep slope (series L 50 nH and its C)
SERIES_PIN = s1(lambda f: 5.0 + 1j * (2 * np.pi * f * 50e-9 - 1 / (2 * np.pi * f / (W0 * (W0 * 50e-9 - 150)))))


def parallel_pin(f, q=40.0, rp=2000.0, f0=1.6e9):
    w, w0 = 2 * np.pi * f, 2 * np.pi * f0
    L = rp / (q * w0)
    return 1 / (1 / rp + 1 / (1j * w * L) + 1j * w * w0 ** -2 / L)


def test_interp_z_holds_a_steep_series_pin():
    f = np.arange(1.40e9, 1.76e9, 20e6)
    fq = f[:-1] + 10e6
    r_true = fn_.z_from_s(SERIES_PIN(fq))[:, 0, 0].real
    r_spline = fn_.z_from_s(fn_.interp_z(f, SERIES_PIN(f), fq))[:, 0, 0].real
    r_lin = fn_.z_from_s(fn_.interp_s_linear(f, SERIES_PIN(f), fq))[:, 0, 0].real
    err_spline = np.max(np.abs(r_spline / r_true - 1))
    err_lin = np.max(np.abs(r_lin / r_true - 1))
    assert err_spline < 1e-3 and err_lin > 0.05, (err_spline, err_lin)


def test_loo_error_picks_the_method_per_file():
    f = np.arange(1.40e9, 1.76e9, 20e6)
    e = fn_.loo_error(f, SERIES_PIN(f))
    assert e["z_spline"] < e["s_linear"], e
    e = fn_.loo_error(f, s1(parallel_pin)(f))          # a sharp antiresonance: here S is the smoother one
    assert e["s_linear"] < e["z_spline"], e


def test_close_reproduces_a_series_part():
    # copper: output 0 wired to pad 1, pad 2 wired to output 3; a part across pads 1 and 2
    f = np.array([1e9, 2e9])
    S = np.zeros((2, 4, 4), complex)
    S[:, 0, 1] = S[:, 1, 0] = S[:, 2, 3] = S[:, 3, 2] = 1
    z = fn_.part_z("C", 1e-12, f, esl=0.3e-9, esr=0.15)
    Sx, inc, ref, internal = fn_.close(S, [0, 3], [([1, 2], fn_.series_s(z))])
    assert np.allclose(Sx, fn_.series_s(z))
    assert internal == [1, 2]
    try:
        fn_.close(S, [0, 3], [([1], np.zeros((2, 1, 1)))])  # planted: pad 2 left unterminated
        raise AssertionError("an unterminated port was accepted")
    except ValueError:
        pass


def test_close_power_into_an_antenna():
    # output 0 wired to pin 1; a matched 1-port antenna accepts all of it, an open accepts none
    S = np.array([[[0, 1], [1, 0]]], complex)
    for SL, want in ((np.zeros((1, 1, 1)), 1.0), (np.ones((1, 1, 1)), 0.0)):
        _, inc, ref, _ = fn_.close(S, [0], [([1], SL)])
        acc = float(np.abs(inc[0, 0, 0]) ** 2 - np.abs(ref[0, 0, 0]) ** 2)
        assert abs(acc - want) < 1e-12


def test_sense_and_mirror():
    rhcp = np.exp(-1j * np.pi / 2 * np.arange(4))           # each pin lags 90 deg counter-clockwise
    co, cx = fn_.modes(rhcp, -1)
    assert abs(abs(co) - 1) < 1e-12 and abs(cx) < 1e-12
    ph = np.degrees(np.angle(rhcp))
    assert fn_.check_sense(ph, "RHCP")[0]
    assert not fn_.check_sense(ph, "LHCP")[0]
    mirrored = ph[fn_.mappings(4)["rev"]]                   # planted: the same drive with the pins numbered the other way
    assert not fn_.check_sense(mirrored, "RHCP")[0] and fn_.check_sense(mirrored, "LHCP")[0]
    assert not fn_.check_sense(ph + np.array([0, 0, 40, 0]), "RHCP")[0]  # planted: one section 40 deg off
    x = fn_.xpd_db(rhcp * np.array([1, 1, 1, 0.9]), -1)       # one pin 10 % low: about 32 dB, in the wanted hand
    assert 30 < x < 34 and fn_.xpd_db(rhcp * np.array([1, 1, 1, 0.9]), +1) < -30


def test_sense_matches_the_field_rotation():
    # independent of the code's sign rule: four radial currents at 0/90/180/270 deg; on the axis the field
    # follows sum a_k u_k. Counter-clockwise rotation seen from +z (the wave comes toward that viewer) is RHCP.
    u = np.array([[1, 0], [0, 1], [-1, 0], [0, -1]], float)
    for a in (np.exp(-1j * np.pi / 2 * np.arange(4)), np.exp(1j * np.pi / 2 * np.arange(4))):
        E = a @ u
        t = np.linspace(0, 1, 9)[:-1]
        e = np.real(E[None, :] * np.exp(2j * np.pi * t)[:, None])
        de = np.real(2j * np.pi * E[None, :] * np.exp(2j * np.pi * t)[:, None])
        ccw = np.all(e[:, 0] * de[:, 1] - e[:, 1] * de[:, 0] > 0)
        want = "RHCP" if ccw else "LHCP"
        assert fn_.check_sense(np.degrees(np.angle(a)), want)[0], want


def test_close_matches_a_full_wave_solve():
    # random reciprocal 6-port copper, loads given out of order, outputs not first: compare with solving all
    # waves of all ports at once (b = S a, a = S_load b on terminated ports, unit wave into one output)
    rng = np.random.default_rng(7)
    A = (rng.normal(size=(6, 6)) + 1j * rng.normal(size=(6, 6))) * 0.15
    S = ((A + A.T) / 2)[None]
    S1 = ((lambda B: (B + B.T) / 2)((rng.normal(size=(2, 2)) + 1j * rng.normal(size=(2, 2))) * 0.3))[None]
    S2 = ((lambda B: (B + B.T) / 2)((rng.normal(size=(2, 2)) + 1j * rng.normal(size=(2, 2))) * 0.3))[None]
    ext, loads = [5, 0], [([3, 1], S1), ([4, 2], S2)]
    Sx, inc, ref, internal = fn_.close(S, ext, loads)
    for d, e in enumerate(ext):
        M = np.zeros((12, 12), complex)
        rhs = np.zeros(12, complex)
        M[:6, :6] = -S[0]; M[:6, 6:] = np.eye(6)          # b - S a = 0
        row = 6
        for idx, SL in loads:                              # a_i - S_load b_i = 0
            for r, i in enumerate(idx):
                M[row, i] = 1
                for c, j in enumerate(idx):
                    M[row, 6 + j] = -SL[0, r, c]
                row += 1
        for k in ext:                                      # a_e = drive
            M[row, k] = 1; rhs[row] = 1.0 if k == e else 0.0; row += 1
        x = np.linalg.solve(M, rhs)
        a, b = x[:6], x[6:]
        assert np.allclose(Sx[0, :, d], b[ext])
        assert np.allclose(inc[0, :, d], b[internal]) and np.allclose(ref[0, :, d], a[internal])


def test_active_z_is_the_mode_eigenvalue():
    c = [0.2 + 0.1j, 0.15j, -0.05, 0.15j]
    S = circulant(c)[None]
    for sense in (-1, 1):
        g = sum(c[m] * np.exp(sense * 2j * np.pi * m / 4) for m in range(4))
        z = fn_.active_z(S, [0, 1, 2, 3], sense)[0]
        assert np.allclose(z, 50 * (1 + g) / (1 - g))


def test_descend_finds_the_grid_optimum():
    grid = [round(0.1 * k, 1) for k in range(1, 101)]

    def opts(k, cur):
        i = grid.index(cur)
        return grid[max(i - 3, 0): i + 4]

    def score(v):  # a coupled bowl
        return -((v["a"] - 3.3) ** 2 + (v["b"] - 5.1) ** 2 + (v["a"] - v["b"] + 1.8) ** 2)

    best, s = fn_.descend({"a": 1.0, "b": 9.0}, opts, score, pairs=[("a", "b")], rounds=50)
    exhaustive = max((score({"a": a, "b": b}), a, b) for a in grid for b in grid)
    assert abs(s - exhaustive[0]) < 1e-12, (best, exhaustive)


def test_monte_carlo_zero_tolerance_and_spread():
    nominal = {"C1": 1.0e-12, "L1": 5.6e-9}
    metric = lambda v: v["C1"] * 1e12 + v["L1"] * 1e9      # noqa: E731
    flat = fn_.monte_carlo(nominal, {}, metric, n=20)
    assert np.allclose(flat, metric(nominal))
    spread = fn_.monte_carlo(nominal, {"C1": 0.05e-12}, metric, n=200)
    assert 0.04 < max(spread) - metric(nominal) <= 0.05 and np.std(spread) > 0


def test_planted_reports_an_uncaught_fault():
    checks = {"has R1": lambda d: "R1" in d, "R1 is 100": lambda d: d.get("R1") == 100}
    good = {"R1": 100, "C1": 1}
    res = fn_.planted(checks, good, {"R1 wrong": lambda d: dict(d, R1=10), "R1 gone": lambda d: {"C1": 1}})
    assert res["ok"] and res["faults"]["R1 gone"] == ["has R1", "R1 is 100"]
    res = fn_.planted(checks, good, {"C1 wrong": lambda d: dict(d, C1=2)})   # no check looks at C1
    assert not res["ok"] and res["faults"]["C1 wrong"] == []


def test_health_cli_round_trip():
    f = np.linspace(1e9, 2e9, 5)
    S = np.repeat(circulant([0.3, 0.2j, 0.1, 0.2j])[None], 5, 0)
    S[:, 0, 1] += 0.2
    p, q = TMP / "bad.s4p", TMP / "sym.s4p"
    write_touchstone(p, f, S, "planted non-reciprocal")
    assert fn_.main(["health", str(p), f"write={q}"]) == 1
    assert fn_.main(["health", str(q)]) == 0
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert fn_.main(["activez", str(q), "pins=1,2,3,4", "f=1.5"]) == 0
    first = buf.getvalue().splitlines()[0].split(": ")[1].split(", ")[0]
    z = fn_.active_z(fn_.interp_z(*read_touchstone(q, 4), [1.5e9]), [0, 1, 2, 3], -1)[0, 0]
    assert first == f"{z.real:.1f}{z.imag:+.1f}j", (first, z)
    assert fn_.main(["activez", str(q), "pins=1,2,3,4", "f=3.0"]) == 2    # outside the file: refused
    assert fn_.main(["activez", str(q), "f=1.5"]) == 2                     # no pins: usage, not a KeyError


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
