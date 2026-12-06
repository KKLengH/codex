"""截取报告里某张图表的实际渲染结果，用于肉眼确认渲染是否正确。

用法：
    python tests/shot_chart.py outputs/xxx.html fx-chart-4 out.png
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

CHROME = None
for c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
    if Path(c).exists():
        CHROME = c
        break

JS = "(function(){var el=document.getElementById(%r);if(!el)return JSON.stringify({err:'no element'});" \
     "var r=el.getBoundingClientRect();" \
     "return JSON.stringify({w:Math.ceil(r.width),h:Math.ceil(r.height)});})()"

SHOT = "(function(){var el=document.getElementById(%r);var r=el.getBoundingClientRect();" \
       "return JSON.stringify({x:r.left,y:r.top,w:r.width,h:r.height});})()"


def main() -> int:
    html = Path(sys.argv[1]).resolve()
    sel = sys.argv[2]
    out = Path(sys.argv[3])
    port = 9333
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--disable-gpu", "--no-sandbox",
         f"--remote-debugging-port={port}", "--window-size=1280,7000",
         "--remote-allow-origins=*", "--hide-scrollbars", "about:blank"])
    try:
        ws = None
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2) as r:
                    pages = json.load(r)
                ws = next(p["webSocketDebuggerUrl"] for p in pages if p["type"] == "page")
                break
            except Exception:
                time.sleep(0.4)
        import websocket  # noqa
        conn = websocket.create_connection(ws, timeout=30)

        def call(method, params=None):
            conn.send(json.dumps({"id": _ids(), "method": method, "params": params or {}}))
            while True:
                msg = json.loads(conn.recv())
                if msg.get("id") == _ids.cur:
                    return msg

        counter = {"n": 0}

        def _ids():
            counter["n"] += 1
            counter["cur"] = counter["n"]
            _ids.cur = counter["n"]
            return counter["n"]

        call("Page.enable")
        call("Page.navigate", {"url": html.as_uri()})
        time.sleep(4)
        call("Runtime.enable")
        r = call("Runtime.evaluate",
                 {"expression": JS % sel, "returnByValue": True, "awaitPromise": True})
        print(r["result"]["result"].get("value"))
        time.sleep(2)
        r = call("Runtime.evaluate",
                 {"expression": SHOT % sel, "returnByValue": True, "awaitPromise": True})
        box = json.loads(r["result"]["result"]["value"])
        print("clip box:", box)
        clip = None
        if box.get("w"):
            clip = {"x": max(0, box["x"]), "y": max(0, box["y"]),
                    "width": box["w"], "height": box["h"], "scale": 2}
        params = {"format": "png", "captureBeyondViewport": True}
        if clip:
            params["clip"] = clip
        shot = call("Page.captureScreenshot", params)
        out.write_bytes(base64.b64decode(shot["result"]["data"]))
        print("saved", out, out.stat().st_size, "bytes")
        return 0
    finally:
        proc.terminate()


if __name__ == "__main__":
    sys.exit(main())
