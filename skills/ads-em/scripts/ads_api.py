"""Index of everything ADS can be driven to do from scripts, generated from the installed code.

The help pages are not complete (ADS 2027's Python reference leaves out Design.merge_selected_union,
_intersection and _difference, which the package has), so this reads the packages themselves: every
public class, function and method with its signature and the first line of its docstring, parsed
from the .py and .pyi files (no ADS import, no licence). It also lists the AEL functions (one help
page each) and the tools of ADS's MCP server.

    python ads_api.py [out.txt]          -> ./ads_api.txt by default

Plain Python: no ADS import, no licence. HPEESOF_DIR names the ADS install; EMPRO_DIR an optional
standalone EMPro. Search the output before deciding ADS cannot do something, e.g.
grep -n "merge_selected" ads_api.txt. Rerun after an ADS or EMPro update. The output quotes Keysight's
docstrings and help pages, so keep it on your machine; do not commit or publish it.
"""

from __future__ import annotations

import ast
import html
import os
import re
import sys
import warnings
from pathlib import Path


def _newest(pattern: str, default: str, must: str = "") -> Path:
    """HPEESOF_DIR-style folder: the newest install matching pattern (as run_ads.ps1 finds it), else default."""
    hits = sorted((p for base in (Path(r"C:\Program Files\Keysight"), Path("D:\\")) for p in base.glob(pattern)
                   if p.is_dir() and (not must or (p / must).exists())), key=lambda p: p.name, reverse=True)
    return hits[0] if hits else Path(default)


OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "ads_api.txt").resolve()
ADS = Path(os.environ.get("HPEESOF_DIR") or _newest("ADS*", r"C:\Program Files\Keysight\ADS2027", "tools/python"))
EMPRO = Path(os.environ.get("EMPRO_DIR") or _newest("EMPro*", r"C:\Program Files\Keysight\EMPro2026"))
VERSION = (re.findall(r"20\d\d", ADS.name) or ["2027"])[0]
FEM = next(iter(sorted((ADS / "fem").glob("*/win32_64/bin/empro"), reverse=True)), ADS / "fem")

# (heading, package root, the dotted name of that root)
ROOTS = [
    ("ADS Python: keysight.ads (design environment, layout, schematic, substrates, Data Display, EM tools)",
     ADS / "tools/python/packages/keysight", "keysight"),
    ("ADS Python: keysight.edatoolbox, datatools, cdm (simulators, datasets, multi-Python bridge)",
     ADS / "tools/python/Lib/site-packages/keysight", "keysight"),
    ("RFPro / xxPro engine inside ADS: empro (Momentum and FEM analyses, ports, far fields)",
     FEM, "empro"),
    ("EMPro standalone: empro (FDTD, the independent cross-check)",
     EMPRO / "win32_64/bin/empro", "empro"),
]
SKIP_DIRS = {"__pycache__", "tests", "test", "examples", "bitmaps", "ui", "resources"}
SKIP_FILES = re.compile(r"(_rc\.py|^test_.*\.py)$")
MCP_TOOLS = ("list_sessions, connect_session, execute_python, workspace_summary, get_docs, search_docs, "
             f"start_local_session ({ADS / 'bin' / 'ads-mcp.exe'}; client: ads_show.py)")


def first_line(node) -> str:
    doc = ast.get_docstring(node)
    if not doc:
        return ""
    line = doc.strip().splitlines()[0].strip()
    return line[:140]


def signature(fn) -> str:
    try:
        args = ast.unparse(fn.args)
    except Exception:
        args = "..."
    ret = f" -> {ast.unparse(fn.returns)}" if fn.returns is not None else ""
    return f"({args}){ret}"


def public(name: str) -> bool:
    return not name.startswith("_") or name == "__init__"


def module_name(path: Path, root: Path, dotted: str) -> str:
    rel = path.relative_to(root).with_suffix("")
    parts = [dotted] + [p for p in rel.parts if p != "__init__"]
    return ".".join(parts)


def index_file(path: Path, mod: str) -> list[str]:
    try:
        with warnings.catch_warnings():  # ADS's own sources carry invalid escapes in docstrings
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError):
        return []
    lines, seen = [], set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and public(node.name):
            key = f"{mod}.{node.name}"
            if key not in seen:  # @overload stubs repeat a name: keep the first
                seen.add(key)
                lines.append(f"{key}{signature(node)}  # {first_line(node)}".rstrip(" #"))
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            bases = ", ".join(ast.unparse(b) for b in node.bases)
            lines.append(f"{mod}.{node.name}({bases})  # class: {first_line(node)}".rstrip(" #:"))
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and public(item.name):
                    key = f"{mod}.{node.name}.{item.name}"
                    if key in seen:
                        continue
                    seen.add(key)
                    deco = {ast.unparse(d) for d in item.decorator_list}
                    kind = "property " if "property" in deco else ""
                    lines.append(f"{key}{'' if kind else signature(item)}  # {kind}{first_line(item)}".rstrip(" #"))
                elif isinstance(item, (ast.AnnAssign,)) and isinstance(item.target, ast.Name) and public(item.target.id):
                    lines.append(f"{mod}.{node.name}.{item.target.id}: {ast.unparse(item.annotation)}")
    return lines


def ael_functions() -> list[str]:
    """One AEL function per help page: its syntax line and the first sentence of its description."""
    def text(fragment: str) -> str:
        return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()

    out = []
    for page in sorted((ADS / f"doc/ads/Content/ads{VERSION}/ael").glob("*().html")):
        t = page.read_text(encoding="utf-8", errors="ignore")
        body = t[t.find("</h1>"):]
        para = re.search(r"<p>(.*?)</p>", body, flags=re.S)
        desc = text(para.group(1)).split(". ")[0][:160] if para else ""
        syn = re.search(r"Syntax\s*</h5>.*?<code>(.*?)</code>", body, flags=re.S)
        sig = text(syn.group(1)) if syn else page.stem
        out.append(f"{page.stem}  {sig}  # {desc}".rstrip(" #"))
    return out


def main() -> None:
    sections = []
    for heading, root, dotted in ROOTS:
        if not root.exists():
            sections.append((heading, [f"(not installed: {root})"]))
            continue
        lines = []
        files = sorted(p for p in root.rglob("*") if p.suffix in (".py", ".pyi")
                       and not (set(p.relative_to(root).parts[:-1]) & SKIP_DIRS) and not SKIP_FILES.search(p.name))
        stems = {p.with_suffix("") for p in files if p.suffix == ".pyi"}
        for p in files:
            if p.suffix == ".py" and p.with_suffix("") in stems:
                continue  # the .pyi stub describes the same module
            lines += index_file(p, module_name(p, root, dotted))
        sections.append((f"{heading}  [{root}]", lines))
    ael = ael_functions()
    sections.append((f"AEL functions (ael.call.<name>(...) from Python; one help page each under "
                     f"{ADS / f'doc/ads/Content/ads{VERSION}/ael'})", ael))
    sections.append(("ADS MCP server tools", [MCP_TOOLS]))
    total = sum(len(s) for _, s in sections)
    with OUT.open("w", encoding="utf-8") as f:
        f.write(f"# What {ADS.name} can be driven to do: generated by ads_api.py from the installed code.\n")
        f.write("# Do not edit; rerun after an ADS or EMPro update. Search it (grep) before deciding a feature\n")
        f.write("# does not exist: the help pages leave things out. One symbol per line: module.Class.method(args)\n")
        f.write(f"# with the first line of its docstring. {total} entries.\n")
        for heading, lines in sections:
            f.write(f"\n## {heading}: {len(lines)} entries\n")
            f.write("\n".join(lines) + "\n")
    print(f"wrote {OUT} ({total} entries, {OUT.stat().st_size / 1e6:.1f} MB)")
    for heading, lines in sections:
        print(f"  {len(lines):6d}  {heading[:90]}")


if __name__ == "__main__":
    sys.exit(main())
