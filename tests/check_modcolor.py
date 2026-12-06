"""验收「每图一个主色」：读真实渲染像素，而不是看 HTML 里有没有关键字。

为什么要有这个脚本：
    上一轮吃过亏——用"HTML 里是否含关键字"判定图表渲染成功，结果把 12 张全空的
    报告当成验收通过。颜色是同样的坑：CSS 变量写了、JS 里传了，
    但 canvas 里到底画的是不是那个色，只有读像素才知道。

检查三件事：
    1. 每张图卡片是否都拿到了自己的主色（--mc 非空，且不同视角不同色）；
    2. canvas 里出现最多的彩色像素，色相是否与 --mc 一致（同色系）；
    3. 同一视角在整份报告里是否始终同色（颜色才具有"模块分区"语义）。

用法：
    python tests/check_modcolor.py outputs/xxx.html [更多报告...]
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
]

JS = r"""
(function(){
  function hue(r,g,b){
    var mx=Math.max(r,g,b), mn=Math.min(r,g,b), d=mx-mn, h=0;
    if(d===0) return -1;
    if(mx===r) h=((g-b)/d)%6; else if(mx===g) h=(b-r)/d+2; else h=(r-g)/d+4;
    h*=60; if(h<0) h+=360;
    return h;
  }
  function sat(r,g,b){ var mx=Math.max(r,g,b), mn=Math.min(r,g,b); return mx===0?0:(mx-mn)/mx; }
  function parse(c){
    var m=/rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(c||'');
    if(m) return [ +m[1], +m[2], +m[3] ];
    m=/^#([0-9a-f]{6})$/i.exec((c||'').trim());
    if(m) return [parseInt(m[1].slice(0,2),16),parseInt(m[1].slice(2,4),16),parseInt(m[1].slice(4,6),16)];
    return null;
  }
  var out=[];
  Array.prototype.slice.call(document.querySelectorAll('.mod')).forEach(function(sec){
    var box = sec.querySelector('.chart');
    var no  = sec.querySelector('.mod-no');
    var kind= sec.querySelector('.mod-kind');
    var mc  = getComputedStyle(sec).getPropertyValue('--mc').trim();
    var cv  = box ? box.querySelector('canvas') : null;
    var domHue = hue.apply(null, parse(mc)||[0,0,0]);
    var pixHue = -1, share = 0;
    if(cv){
      try{
        var d = cv.getContext('2d').getImageData(0,0,cv.width,cv.height).data;
        var buckets = {}, tot = 0;
        for(var i=0;i<d.length;i+=4*5){
          var r=d[i],g=d[i+1],b=d[i+2],a=d[i+3];
          if(a<40) continue;
          if(sat(r,g,b) < 0.22) continue;          // 灰/白/黑不算"彩色"
          var h = hue(r,g,b); if(h<0) continue;
          var k = Math.floor(h/12);
          buckets[k] = (buckets[k]||0)+1; tot++;
        }
        var bk=-1, bv=0;
        for(var k in buckets){ if(buckets[k]>bv){ bv=buckets[k]; bk=+k; } }
        if(bk>=0 && tot>0){ pixHue = bk*12+6; share = +(bv*100.0/tot).toFixed(1); }
      }catch(e){}
    }
    out.push({title:(sec.querySelector('h2')||{}).textContent||'', kind:(kind||{}).textContent||'',
              mc:mc, domHue:+domHue.toFixed(1), pixHue:+pixHue.toFixed(1), share:share});
  });
  return JSON.stringify(out);
})()
"""


def find_chrome() -> str | None:
    for c in CHROME_CANDIDATES:
        if Path(c).exists():
            return c
    return None


def hue_dist(a: float, b: float) -> float:
    if a < 0 or b < 0:
        return 999.0
    d = abs(a - b) % 360
    return min(d, 360 - d)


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
        rows = json.loads(msg["result"]["result"]["value"])
        ok = 0
        seen: dict[str, str] = {}
        for r in rows:
            if not r["mc"]:
                print(f"    无主色: {r['title'][:24]}")
                continue
            dup = seen.get(r["kind"])
            if r["kind"] and dup and dup != r["mc"]:
                print(f"    同视角不同色: {r['kind']} {dup} vs {r['mc']}")
                continue
            if r["kind"]:
                seen[r["kind"]] = r["mc"]
            if r["pixHue"] < 0:
                print(f"    画布无彩色像素: {r['title'][:24]}")
                continue
            d = hue_dist(r["domHue"], r["pixHue"])
            flag = "OK " if d <= 30 else "偏差"
            if d <= 30:
                ok += 1
            print(f"    {flag} {r['kind'][:6]:6s} 色相 {r['domHue']:5.1f} vs 画布 {r['pixHue']:5.1f}"
                  f" (差 {d:4.1f}°) {r['mc']:18s} {r['title'][:20]}")
        return ok, len(rows)
    finally:
        proc.terminate()


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print("用法: python tests/check_modcolor.py <报告.html> [...]")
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
        print(f"  ---- {html.name}")
        ok, n = check(html, chrome, 9500 + i)
        total_ok += ok
        total += n
        print(f"  {html.name}: {ok}/{n} 张图主色生效")
    print(f"\n合计 {total_ok}/{total}")
    return 0 if total and total_ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
