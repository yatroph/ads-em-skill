"""Drive the running ADS GUI through Keysight's own MCP server (<ADS>/bin/ads-mcp.exe, ADS 2027 and later).

Opens designs and Data Displays on the user's screen and captures them as images, so a result can be
looked at before it is called ready. Plain Python, no ADS imports; the code in GUI below runs inside the
ADS process. Captures grab only ADS's own windows, never the desktop. Pictures land in ./snap/
(or ADS_SNAP_DIR).

    python ads_show.py open my_lib:board:layout [x1 y1 x2 y2]   open, zoom to mm box
    python ads_show.py zoom x1 y1 x2 y2        zoom the active layout window (mm)
    python ads_show.py snap [title filter]     capture open ADS windows (only ADS)
    python ads_show.py capture lib:cell:view [x1 y1 x2 y2]   open, capture, close again
    python ads_show.py plot <file.dds> [page]  render a Data Display to PNG, no window
    python ads_show.py py "<python code>"      run Python inside the GUI
    python ads_show.py search "<words>"        search the ADS Python API docs
    python ads_show.py docs <path>             read one docs page ("" = index)
    python ads_show.py crawl <dir>             save every docs page to <dir> for grep
    python ads_show.py tools | sessions        the MCP server's tools / running ADS

From Python: `with Show() as s: s.open(...); s.snap("board")` returns the PNG paths.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

def _newest(pattern: str, default: str, must: str = "") -> Path:
    """HPEESOF_DIR-style folder: the newest install matching pattern (as run_ads.ps1 finds it), else default."""
    hits = sorted((p for base in (Path(r"C:\Program Files\Keysight"), Path("D:\\")) for p in base.glob(pattern)
                   if p.is_dir() and (not must or (p / must).exists())), key=lambda p: p.name, reverse=True)
    return hits[0] if hits else Path(default)


EXE = str(Path(os.environ.get("HPEESOF_DIR") or _newest("ADS*", r"C:\Program Files\Keysight\ADS2027", "bin/ads-mcp.exe"))
          / "bin" / "ads-mcp.exe")
SNAP = Path(os.environ.get("ADS_SNAP_DIR", "snap")).resolve()

# Runs inside ADS. Window capture uses Qt's grab() on the window's own widget, so the
# rest of the desktop is never captured and covered windows still render. QPixmap.save
# to a path returns False in ADS's Qt build; saving through a QBuffer works.
GUI = r'''
import os, re
from keysight.ads import ael
from keysight.ads.de import app
from PySide6.QtCore import QBuffer, QByteArray, QIODevice

def _png(pixmap_or_image, path):
    ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.WriteOnly)
    pixmap_or_image.save(buf, "PNG")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(bytes(ba))
    return path

def _snap(out, filt=""):
    paths = []
    for t in app.WindowType.__members__.values():
        for w in app.find_windows_by_type(t):
            if filt in w.title:
                name = re.sub(r"\W+", "_", w.title).strip("_")[:60]
                paths.append(_png(w.qwidget.grab(), os.path.join(out, name + ".png")))
    return paths

def _open(name, box=None):
    ctx = ael.call.de_get_design_context_from_name(name)
    ael.call.de_bring_context_to_top_or_open_new_window(ctx)
    if box:
        ael.call.de_zoom_window(*box)

def _titles():
    return {w.title for t in app.WindowType.__members__.values() for w in app.find_windows_by_type(t)}

def _close_new(before):
    """Close design windows that were not open before (leave the user's own windows alone)."""
    for t in app.WindowType.__members__.values():
        if t == app.WindowType.MAIN_WINDOW:
            continue
        for w in app.find_windows_by_type(t):
            if w.title not in before:
                w.qwidget.close()

def _capture(name, out, box=None):
    """Open a design, capture its window, and close it again if it was not already open."""
    before = _titles()
    _open(name, box)
    lib, cell, view = name.split(":")
    paths = _snap(out, f"[{lib}:{cell}:{view}]")
    _close_new(before)
    return paths

def _plot(dds_path, out, page=None, size=(1800, 1300)):
    from keysight.ads import dds
    from keysight.ads.dds.experimental import DDSQtWidget
    from PySide6.QtGui import QColor, QImage, QPainter
    was_open = {str(x) for x in dds.get_dds_files()}
    f = dds.open_dds_file(dds_path)
    keep = str(f) in was_open  # close it after, or it holds its dataset open (simulator can't write)
    pages = [p for p in f.pages if page in (None, p.name)]
    paths = []
    for p in pages:
        w = DDSQtWidget(ddsfile=f); w.resize(*size); w.set_page(p); w.zoom_all()
        img = QImage(size[0], size[1], QImage.Format_ARGB32); img.fill(QColor("white"))
        painter = QPainter(img); w.render_dds_widget(painter); painter.end()
        stem = os.path.splitext(os.path.basename(dds_path))[0]
        suffix = "" if len(f.pages) == 1 else "_" + re.sub(r"\W+", "_", p.name)
        paths.append(_png(img, os.path.join(out, "dds_" + stem + suffix + ".png")))
    if not keep:
        dds.close_dds_file(f)
    return paths
'''


class Client:
    def __init__(self) -> None:
        self.p = subprocess.Popen([EXE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                  encoding="utf-8", bufsize=1)
        self.n = 0
        self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                "clientInfo": {"name": "ads-em-skill", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, msg: dict) -> None:
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def rpc(self, method: str, params: dict | None = None) -> dict:
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("ads-mcp closed")
            msg = json.loads(line)
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg["result"]

    def tool(self, name: str, **args) -> str:
        r = self.rpc("tools/call", {"name": name, "arguments": args})
        return "\n".join(c.get("text", "") for c in r.get("content", []))

    def connect(self) -> int:
        """Connect to the first running ADS session."""
        sessions = json.loads(self.tool("list_sessions"))
        items = sessions if isinstance(sessions, list) else sessions.get("sessions", [])
        if not items:
            raise RuntimeError("no running ADS session; start ADS first")
        sid = int(items[0].get("session_id", items[0].get("pid")))
        self.tool("connect_session", session_id=sid)
        return sid

    def py(self, code: str) -> str:
        return self.tool("execute_python", code=code)

    def run(self, code: str) -> str:
        """Run code in ADS; return its stdout, raise with ADS's error if it failed."""
        r = json.loads(self.py(code))
        if not r.get("success", r.get("ok")):
            raise RuntimeError(r.get("error") or r.get("stderr") or r)
        return r.get("stdout", "")


class Show(Client):
    """Connected client with the GUI helpers loaded."""

    def __enter__(self) -> "Show":
        self.connect()
        self.run(GUI)
        return self

    def __exit__(self, *exc) -> None:
        self.p.terminate()

    def open(self, name: str, box: tuple | None = None) -> None:
        self.run(f"_open({name!r}, {tuple(box) if box else None!r})")

    def zoom(self, *box: float) -> None:
        self.run(f"ael.call.de_zoom_window(*{tuple(float(v) for v in box)!r})")

    def snap(self, filt: str = "") -> list[str]:
        return json.loads(self.run(f"import json; print(json.dumps(_snap({str(SNAP)!r}, {filt!r})))"))

    def capture(self, name: str, box: tuple | None = None) -> list[str]:
        """Open, capture and close again (unless it was already open): no windows left behind."""
        box = tuple(box) if box else None
        return json.loads(self.run(f"import json; print(json.dumps(_capture({name!r}, {str(SNAP)!r}, {box!r})))"))

    def plot(self, dds_file: str, page: str | None = None) -> list[str]:
        return json.loads(self.run(f"import json; print(json.dumps(_plot({dds_file!r}, {str(SNAP)!r}, {page!r})))"))


def crawl(c: Client, out: Path) -> int:
    """Save every page of the ADS API docs as text (member pages have spaces in their paths)."""
    out.mkdir(parents=True, exist_ok=True)
    seen, todo = set(), [""]
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p)
        raw = c.tool("get_docs", path=p)
        (out / ((re.sub(r"[^\w.-]", "_", p) or "index") + ".txt")).write_text(raw, encoding="utf-8")
        refs = re.findall(r"`docs:([^`]+)`", raw) + re.findall(r"docs:([\w./-]+)", raw)
        refs += re.findall(r'"path": "([^"]+)"', raw)
        todo += [q.strip() for q in refs if q.strip() not in seen]
    return len(seen)


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    cmd, *rest = sys.argv[1:]
    if cmd in ("tools", "sessions", "search", "docs", "crawl"):
        c = Client()
        if cmd == "tools":
            for t in c.rpc("tools/list")["tools"]:
                print(t["name"], "-", t.get("description", "")[:200].replace("\n", " "))
        elif cmd == "sessions":
            print(c.tool("list_sessions"))
        elif cmd == "search":
            for r in json.loads(c.tool("search_docs", query=rest[0]))[:15]:
                print(r.get("score"), r.get("path"))
        elif cmd == "docs":
            print(c.tool("get_docs", path=rest[0] if rest else ""))
        else:
            print(crawl(c, Path(rest[0])), "pages")
        return
    with Show() as s:
        if cmd == "py":
            print(s.run(rest[0]), end="")
        elif cmd == "open":
            s.open(rest[0], tuple(map(float, rest[1:5])) if len(rest) >= 5 else None)
        elif cmd == "zoom":
            s.zoom(*map(float, rest[:4]))
        elif cmd == "snap":
            print("\n".join(s.snap(rest[0] if rest else "")))
        elif cmd == "capture":
            print("\n".join(s.capture(rest[0], tuple(map(float, rest[1:5])) if len(rest) >= 5 else None)))
        elif cmd == "plot":
            print("\n".join(s.plot(rest[0], rest[1] if len(rest) > 1 else None)))
        else:
            raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
