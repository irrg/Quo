#!/usr/bin/env python3
"""Tabs out of sight that keep changing their title, address and icon.

Build first (`./build.sh`), then `python3 Tests/busy_tabs.py [N] [--rounds R]
[--seconds S] [--strip]`; PERF_APP=/path/Search.app times another build.

A hidden probe with N tabs (40), three of them open behind the one in front.
A local server pushes ten changes a second to those three, over one stream
each, so WebKit's slower timers in pages out of sight don't change the count.
Each round goes through nothing, the title, then title, address and icon, in
the same running app. Measures process CPU time and tab notifications
from the browser's test harness. Prints one JSON line per phase.
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import split_view as sv  # noqa: E402

sv.use("busy-tabs")
if os.environ.get("PERF_APP"):
    sv.APP = os.environ["PERF_APP"]

BUSY = 3
listeners = []
PAGE = """<!doctype html><meta charset=utf-8><title>%(name)s</title>
<link rel=icon href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg'><rect width='9' height='9'/></svg>">
<p>%(name)s</p><script>
window.n = 0
if (%(busy)s) new EventSource('/stream').onmessage = e => {
  n++
  document.title = `(${n}) Inbox`
  if (e.data == 'all') {
    history.replaceState(null, '', '?m=' + n)
    document.querySelector('link').href = "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg'><rect width='" + (n %% 9 + 1) + "' height='9'/></svg>"
  }
}
</script>"""


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/stream":
            mine = queue.Queue()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            listeners.append(mine)
            try:
                while True:
                    self.wfile.write(f"data: {mine.get()}\n\n".encode())
                    self.wfile.flush()
            except OSError:
                listeners.remove(mine)
            return
        name = self.path.split("?")[0].strip("/")
        body = (PAGE % {"name": name, "busy": "true" if name.startswith("busy") else "false"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a): pass


mode = "none"


def ticking():
    while True:
        time.sleep(0.1)
        if mode != "none":
            for each in list(listeners):
                each.put(mode)


def arg(name, default):
    return type(default)(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def cpu(pid):
    used = subprocess.check_output(["ps", "-o", "time=", "-p", str(pid)], text=True)
    seconds = 0
    for part in used.strip().replace("-", ":").split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def main():
    global mode
    n = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 40
    rounds, seconds = arg("--rounds", 3), arg("--seconds", 6.0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=ticking, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        sv.setup(sidebar="--strip" not in sys.argv)
        os.makedirs(sv.SUPPORT, exist_ok=True)
        # Beside the tab in front, so their rows are on screen; --away: at the
        # other end of the column, scrolled out of it.
        quiet = [f"quiet{i}" for i in range(n - BUSY)]
        names = [f"busy{i}" for i in range(BUSY)]
        names = names + quiet if "--away" in sys.argv else quiet[:-1] + names + quiet[-1:]
        busy = [i for i, name in enumerate(names) if name.startswith("busy")]
        json.dump({"tabs": [{"url": f"{base}/{name}", "title": name} for name in names], "active": n - 1},
                  open(f"{sv.SUPPORT}/session.json", "w"))
        sv.launch()
        sv.cmd({"do": "resize", "width": 1280, "height": 820, "steps": 1})
        time.sleep(2)
        tabs = sv.cmd({"do": "tabs"})["tabs"]
        assert len(tabs) == n, len(tabs)
        for i in busy + [n - 1]:
            sv.cmd({"do": "select", "id": tabs[i]["id"]})
            time.sleep(1.5)
        for _ in range(100):
            if len(listeners) == BUSY:
                break
            time.sleep(0.1)
        assert len(listeners) == BUSY, f"{len(listeners)} of {BUSY} pages are listening"
        pid = int(sv.pids()[0])
        time.sleep(3)
        if "--sample" in sys.argv:
            mode = arg("--mode", "title")
            time.sleep(1)
            subprocess.run(["sample", str(pid), "8", "1", "-file", arg("--sample", "")], stdout=subprocess.DEVNULL)
            mode = "none"
        for r in range(rounds):
            for mode in ("none", "title", "all"):
                time.sleep(1)
                before = cpu(pid)
                start = time.monotonic()
                passes = sv.cmd({"do": "passes", "seconds": seconds})
                elapsed = time.monotonic() - start
                used = cpu(pid) - before
                print(json.dumps({
                    "round": r, "mode": mode, "appCpuPct": round(used / elapsed * 100, 2),
                    "tabsToldPerSec": round(passes["tabsTold"] / elapsed, 1),
                    "windowTold": len(passes["browserTold"])}), flush=True)
        mode = "none"
    finally:
        sv.quit()
        sv.finish()


if __name__ == "__main__":
    main()
