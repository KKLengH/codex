"""报告渲染验收：用无头 Chrome 检查每张图表是否真的绘制出像素。

用法：
    python tests/verify_report.py outputs/xxx.html [更多报告...]

依赖：pip install websocket-client，本机需有 Chrome。
用途：防止再次出现"报告结构完整但图表全空"的回归（曾因内联 JS 语法错误导致）。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
]

JS = r"""
(function(){
  // `.cloud-box` 是名单型文档的 canvas 词云 —— 它不走 ECharts，但同样是"画出来的"，
  // 不查的话词云全空也发现不了（正是这个脚本存在的理由）。
  var out = Array.prototype.slice.call(
    document.querySelectorAll('.chart, .cloud-box')).map(function(el){
    var cv = el.querySelector('canvas');
    var ink = 0, err = null;
    if(cv){
      try{
        var d = cv.getContext('2d').getImageData(0,0,cv.width,cv.height).data;
        var n = 0;
        for(var i=3;i<d.length;i+=4*17){ if(d[i] > 8) n++; }
        ink = +(n * 100.0 / (d.length/(4*17))).toFixed(2);
      }catch(e){ ink = -1; err = String(e).slice(0,120); }
    }
    return {id:el.id, canvas:!!cv, ink:ink, err:err};
  });
  /* 事实明细表（A-1）：只数 canvas 看不出表格有没有渲染出来，单独查。 */
  var fb = document.getElementById('facts-body');
  var facts = {rows: fb ? fb.children.length : -1,
               sets: (function(){
                 var s = document.getElementById('facts-set');
                 return s ? s.options.length : -1;
               })()};
  return JSON.stringify({charts: out, facts: facts});
})()
"""


def find_chrome() -> str | None:
    for c in CHROME_CANDIDATES:
        if Path(c).exists():
            return c
    return None


def check(html: Path, chrome: str, port: int) -> tuple[int, int]:
    url = html.resolve().as_uri()
    proc = subprocess.Popen(
        [chrome, "--headless=new", "--disable-gpu", "--no-sandbox",
         f"--remote-debugging-port={port}", "--remote-allow-origins=*", url],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        target = None
        for _ in range(40):
            time.sleep(0.5)
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as r:
                    tabs = json.load(r)
                target = next((t for t in tabs if t.get("type") == "page"
                               and t.get("webSocketDebuggerUrl")), None)
                if target:
                    break
            except Exception:
                pass
        if not target:
            print(f"  {html.name}: 无法连接浏览器调试端口")
            return 0, 0
        import websocket
        ws = websocket.create_connection(target["webSocketDebuggerUrl"], timeout=30)
        time.sleep(3)
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                            "params": {"expression": JS, "returnByValue": True}}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get("id") == 1:
                break
        ws.close()
        payload = json.loads(msg["result"]["result"]["value"])
        rows = payload["charts"]
        facts = payload.get("facts", {})
        bad = [r for r in rows if r["ink"] <= 0.3]
        for r in bad:
            print(f"    空白: {r['id']} canvas={r['canvas']} ink={r['ink']} {r['err'] or ''}")
        if facts.get("rows", 0) > 0:
            print(f"    事实明细表：{facts['rows']} 行 / {facts['sets']} 个记录集")
        elif facts.get("rows") == 0:
            print("    事实明细表：0 行（未渲染出表格）")
        return len(rows) - len(bad), len(rows)
    finally:
        proc.terminate()


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print("用法: python tests/verify_report.py <报告.html> [...]")
        return 2
    chrome = find_chrome()
    if not chrome:
        print("未找到 Chrome/Edge，无法验证")
        return 2
    total_ok = total = 0
    for i, a in enumerate(args):
        html = Path(a)
        if not html.exists():
            print(f"  跳过（不存在）: {a}")
            continue
        ok, n = check(html, chrome, 9400 + i)
        total_ok += ok
        total += n
        print(f"  {html.name}: {ok}/{n} 张图表已绘制")
    print(f"\n合计 {total_ok}/{total}")
    return 0 if total and total_ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
