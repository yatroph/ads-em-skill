"""Physics checks to run on every EM result before quoting a number from it.

    python checks.py passive <proj.afs|proj.cti|file.sNp> [n_ports] [tol]
        largest singular value of S over frequency; above 1 + tol the data creates power (not passive).
        For passive structures only (antennas, feeds, boards without their amplifiers): active data fails it.
    python checks.py coverage <work dir with proj.log>
        did the adaptive sweep cover the whole band, or stop at its sample limit?
    python checks.py ports <pin names...>
        warn when pins will sort as text into the wrong port order (P1, P10, P2 ...)

Exit status 1 when a check fails, so an agent or a script can gate on it.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path


def largest_singular(S):
    """S: frequency x n x n. Returns the largest singular value at each frequency."""
    import numpy as np

    return np.linalg.svd(np.asarray(S), compute_uv=False)[:, 0]


def read_touchstone(path: Path, n: int):
    """A Touchstone v1 .sNp (RI, MA or DB; any frequency unit; any reference R) as (f Hz, S frequency x n x n),
    renormalised to 50 ohm."""
    import numpy as np

    unit, fmt, ref, nums = 1e9, "MA", 50.0, []
    for line in path.read_text().splitlines():
        line = line.split("!")[0].strip()
        if not line or line.startswith("["):
            continue
        if line.startswith("#"):
            tok = line[1:].upper().split()
            unit = {"HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9}.get(tok[0], 1e9) if tok else 1e9
            fmt = next((t for t in tok if t in ("RI", "MA", "DB")), "MA")
            if "R" in tok[:-1]:
                ref = float(tok[tok.index("R") + 1])
            continue
        nums += [float(x) for x in line.split()]
    per = 1 + 2 * n * n
    rows = []
    for k in range(0, len(nums) - per + 1, per):
        if rows and nums[k] <= rows[-1][0]:
            break  # a noise-parameter block follows the S data: it restarts the frequency
        rows.append(nums[k:k + per])
    rows = np.array(rows)
    f = rows[:, 0] * unit
    a, b = rows[:, 1::2], rows[:, 2::2]
    if fmt == "RI":
        s = a + 1j * b
    elif fmt == "MA":
        s = a * np.exp(1j * np.radians(b))
    else:
        s = 10 ** (a / 20) * np.exp(1j * np.radians(b))
    S = s.reshape(-1, n, n)
    if n == 2:  # Touchstone v1 two-ports are written S11 S21 S12 S22
        S = S.transpose(0, 2, 1)
    if ref != 50.0:  # renormalise to 50 ohm, which everything else here assumes
        eye = np.eye(n)
        Z = ref * (eye + S) @ np.linalg.inv(eye - S)
        S = (Z - 50 * eye) @ np.linalg.inv(Z + 50 * eye)
    return f, S


def passive(path: Path, n: int | None = None, tol: float = 1e-3) -> bool:
    import numpy as np

    if path.suffix.lower() in (".afs", ".cti"):
        from rfio import read_cti

        f, Sd = read_cti(path)
        n = n or max(i for i, _ in Sd)
        S = np.array([[Sd[(i, j)] for j in range(1, n + 1)] for i in range(1, n + 1)]).transpose(2, 0, 1)
    else:
        n = n or int(re.search(r"s(\d+)p$", path.suffix.lower()).group(1))
        f, S = read_touchstone(path, n)
    sv = largest_singular(S)
    k = int(np.argmax(sv))
    ok = sv[k] <= 1 + tol
    print(f"{path.name}: {n} ports, {len(f)} frequencies; largest singular value {sv[k]:.5f} "
          f"at {f[k] / 1e9:.4f} GHz -> {'passive' if ok else 'NOT PASSIVE'}")
    if not ok:
        bad = f[sv > 1 + tol]
        print(f"  above 1 + {tol:g} from {bad.min() / 1e9:.4f} to {bad.max() / 1e9:.4f} GHz. Usual causes: coarse mesh "
              "(use 120 cpw, edge mesh Automatic), ports across a part's pads on a dense cluster (port each pad "
              "to the cover instead), or an adaptive fit outside its samples.")
    return ok


def coverage(work: Path) -> bool:
    log = (work / "proj.log") if work.is_dir() else work
    text = log.read_text(errors="ignore")
    short = "not completely covered" in text
    print(f"{log}: {'adaptive sweep stopped at its sample limit: raise it or narrow the band' if short else 'band covered'}")
    return not short


def ports(names: list[str]) -> bool:
    text_order = sorted(names)
    natural = sorted(names, key=lambda s: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)])
    ok = text_order == natural
    print("pin order ok" if ok else f"pins sort as text: {text_order} -> rename with zero padding (P01, P02 ...)")
    return ok


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    cmd, arg, *rest = sys.argv[1:]
    if cmd == "passive":
        ok = passive(Path(arg), int(rest[0]) if rest else None, float(rest[1]) if len(rest) > 1 else 1e-3)
    elif cmd == "coverage":
        ok = coverage(Path(arg))
    elif cmd == "ports":
        ok = ports([arg, *rest])
    else:
        print(__doc__)
        return 2
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
