"""Readers and writers for the files a Momentum run and a VNA produce.

Touchstone: read_lna_s2p (dB/deg S2P with a noise block), read_s1p (S11 of any .s1p or .s2p, RI/MA/DB,
any frequency unit), write_touchstone (RI). Momentum: read_cti reads proj.cti and proj.afs (CITIfile) into
{(i, j): S_ij}; cti_s returns the same as an array (frequency x n x n) in port order.

numpy is imported inside the functions, so ADS's own Python can import this file too.
"""

from __future__ import annotations

import re
from pathlib import Path


# ---------------------------------------------------------------- Touchstone

def read_lna_s2p(path):
    """Touchstone S2P in dB/deg with a trailing noise block, as amplifier vendors ship them.
    Returns (f, S frequency x 2 x 2, noise rows [f, NFmin ...])."""
    import numpy as np

    f, s, nf = [], [], []
    noise = False
    for ln in path.read_text().splitlines():
        t = ln.strip()
        if "Noise parameters" in t:
            noise = True
        if not t or t.startswith(("!", "#")):
            continue
        v = [float(x) for x in t.split()]
        if noise or len(v) == 5:
            nf.append(v[:2])
        elif len(v) == 9:
            f.append(v[0])
            c = lambda d, a: 10 ** (d / 20) * np.exp(1j * np.radians(a))
            s.append([[c(v[1], v[2]), c(v[5], v[6])], [c(v[3], v[4]), c(v[7], v[8])]])
    return np.array(f), np.array(s), np.array(nf)


def read_s1p(path: Path):
    """Touchstone frequency (Hz) and S11, from an .s1p or the S11 of any .snp (the port count comes from
    the extension). RI, MA and DB formats, any frequency unit, points spread over several lines; a trailing
    noise block is ignored and Touchstone 2.0 keyword lines are skipped."""
    import numpy as np

    path = Path(path)
    m = re.search(r"\.s(\d+)p$", path.name.lower())
    n = int(m.group(1)) if m else 1
    per = 1 + 2 * n * n  # values per frequency point, however many lines they are spread over
    unit, fmt, z0 = 1e9, "MA", 50.0
    nums = []
    for line in path.read_text().splitlines():
        line = line.split("!")[0].strip()
        if not line or line.startswith("["):
            continue
        if line.startswith("#"):
            tok = line[1:].upper().split()
            unit = {"HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9}.get(tok[0], 1e9) if tok else 1e9
            fmt = next((t for t in tok if t in ("RI", "MA", "DB")), "MA")
            if "R" in tok:
                z0 = float(tok[tok.index("R") + 1])
            continue
        nums += [float(x) for x in line.split()]
    f, s = [], []
    for k in range(0, len(nums) - per + 1, per):
        a = nums[k:k + 3]  # frequency, then S11 (first in every Touchstone order)
        if f and a[0] * unit <= f[-1]:
            break  # a noise-parameter block follows the S data: it restarts the frequency
        f.append(a[0] * unit)
        if fmt == "RI":
            s.append(complex(a[1], a[2]))
        elif fmt == "MA":
            s.append(a[1] * np.exp(1j * np.radians(a[2])))
        else:
            s.append(10 ** (a[1] / 20) * np.exp(1j * np.radians(a[2])))
    if z0 != 50.0:
        raise SystemExit(f"{path}: reference impedance {z0} ohm, expected 50")
    return np.array(f), np.array(s)


def write_touchstone(path, f, S, comment):
    """Touchstone v1, RI. Two-ports go on one line as S11 S21 S12 S22, as the format requires; every
    other size is row by row (S11 S12 ... S1n, then row 2 on a new line), at most four pairs a line."""
    n = S.shape[1]
    lines = [f"! {c}" for c in comment.splitlines()] + ["# HZ S RI R 50"]
    for q in range(len(f)):
        vals = [f"{f[q]:.6f}"]
        if n == 2:
            for i, j in ((0, 0), (1, 0), (0, 1), (1, 1)):
                vals += [f"{S[q, i, j].real:.9e}", f"{S[q, i, j].imag:.9e}"]
            lines.append(" ".join(vals))
            continue
        for i in range(n):
            for j in range(n):
                vals += [f"{S[q, i, j].real:.9e}", f"{S[q, i, j].imag:.9e}"]
        # Touchstone v1: at most four pairs per line after the first; ADS reads one row per matrix row
        row = [vals[0]]
        flat = vals[1:]
        for i in range(n):
            chunk = flat[2 * n * i:2 * n * (i + 1)]
            for c in range(0, len(chunk), 8):
                row.append(" ".join(chunk[c:c + 8]))
        lines.append(row[0] + " " + row[1])
        lines += ["  " + r for r in row[2:]]
    path.write_text("\n".join(lines) + "\n")


# ---------------------------------------------------------------- Momentum

def read_cti(path: Path):
    """Momentum proj.cti -> (freq Hz list, S as {(i,j): [complex]})."""
    import numpy as np

    txt = path.read_text().splitlines()
    names, blocks, cur, freq, in_var = [], [], None, [], False
    for ln in txt:
        s = ln.strip()
        if s.startswith("DATA"):
            names.append(s.split()[1])
        elif s == "VAR_LIST_BEGIN":
            in_var = True
        elif s == "VAR_LIST_END":
            in_var = False
        elif s == "BEGIN":
            cur = []
        elif s == "END":
            if cur is not None:
                blocks.append(cur)
            cur = None
        elif in_var:
            freq.append(float(s))
        elif cur is not None and s:
            re_, im = (float(x) for x in s.split(","))
            cur.append(complex(re_, im))
    S = {}
    for nm, blk in zip(names, blocks):
        m = re.match(r"S\[(\d+),(\d+)\]", nm)
        if m:
            S[(int(m.group(1)), int(m.group(2)))] = np.array(blk)
    return np.array(freq), S


def cti_s(path, n):
    """A Momentum proj.cti or proj.afs as (f Hz, S frequency x n x n) in port-id order."""
    import numpy as np

    f, Sd = read_cti(path)
    S = np.array([[Sd[(i, j)] for j in range(1, n + 1)] for i in range(1, n + 1)]).transpose(2, 0, 1)
    return np.asarray(f, float), S
