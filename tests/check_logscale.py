"""验收「数量级悬殊时的对数刻度」：量柱子的实际像素长度，不是看有没有按钮。

为什么这么验：
    按钮存在、spec 里写了 log_hint，都不等于画出来的是对数轴。
    唯一能证明"尾部类别现在看得见了"的证据是——切到线性后，
    最短那根柱的像素长度会塌到接近 0，而对数模式下它仍有可观长度。

做法：逐行扫描 canvas，统计每行的彩色像素数（bar-h 每行对应一根柱），
取最短柱 / 最长柱 的比值，比较"默认（对数）"与"点击切换后（线性）"两次测量。

用法：
    python tests/check_logscale.py outputs/xxx.html [更多报告...]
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
  function measure(cv){
    var w=cv.width, h=cv.height;
    var d;
    try{ d = cv.getContext('2d').getImageData(0,0,w,h).data; }catch(e){ return null; }
    var lens=[];
    for(var y=0;y<h;y++){
      var n=0;
      for(var x=0;x<w;x++){
        var i=(y*w+x)*4;
        var r=d[i],g=d[i+1],b=d[i+2],a=d[i+3];
        if(a<40) continue;
        if(Math.max(r,g,b)-Math.min(r,g,b) > 25) n++;   // 只数彩色柱，不算轴线文字
      }
      if(n>0) lens.push(n);
    }
    if(!lens.length) return null;
    lens.sort(function(a,b){return a-b;});
    /* 不能取 min 当"最短柱"：抗锯齿会在柱子边缘、轴线上留下 1px 的彩色噪点，
       第一次跑就是被这个噪点骗了（对数/线性都是 1px，看起来没差别）。
       改用"长度 ≥5px 的柱有几根"——这才是"读者看得见几根柱"。 */
    var vis = lens.filter(function(v){ return v >= 5; });
    return {rows:lens.length, visible:vis.length, min:lens[0],
            max:lens[lens.length-1], total:lens.reduce(function(a,b){return a+b;},0)};
  }
  function sleep(ms){ return new Promise(function(r){ setTimeout(r, ms); }); }
  /* ECharts 切换有过渡动画，必须在点击后等一拍再量，
     否则量到的还是上一张画布——第一次跑就踩了这个坑（两次测量结果一模一样）。 */
  return (async function(){
    var out=[];
    var secs = Array.prototype.slice.call(document.querySelectorAll('.mod'));
    for(var k=0;k<secs.length;k++){
      var sec = secs[k];
      var btn = sec.querySelector('.scale-toggle');
      if(!btn) continue;
      var cv = sec.querySelector('.chart') ? sec.querySelector('.chart').querySelector('canvas') : null;
      if(!cv) continue;
      await sleep(1500);
      var logM = measure(cv);        // 默认状态（对数）
      btn.click();
      await sleep(1500);
      var linM = measure(cv);        // 切换后（线性）
      btn.click();                   // 切回去，报告保持默认呈现
      out.push({title:(sec.querySelector('h2')||{}).textContent||'',
                label:btn.textContent, log:logM, lin:linM});
    }
    return JSON.stringify(out);
  })();
})()
"""


def find_chrome() -> str | None:
    for c in CHROME_CANDIDATES:
        if Path(c).exists():
            return c
    return None


def check(html: Path, chrome: str, port: int) -> tuple[int, int]:
    proc = subprocess.Popen(
        [chrome, "--headless=new", "--disable-gpu", "--no-sandbox",
         f"--remote-debugging-port={port}", "--remote-allow-origins=*",
         html.resolve().as_uri()],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
                            "params": {"expression": JS, "returnByValue": True,
                                       "awaitPromise": True}}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get("id") == 1:
                break
        ws.close()
        rows = json.loads(msg["result"]["result"]["value"])
        if not rows:
            print("    本报告没有触发对数刻度的图（数值未跨数量级，属正常）")
            return 0, 0
        ok = 0
        for r in rows:
            lg, ln = r.get("log"), r.get("lin")
            if not lg or not ln or not lg["max"] or not ln["max"]:
                print(f"    测量失败: {r['title'][:24]}")
                continue
            # 判据：切到线性后"看得见的柱子"变少、彩色总像素变少
            passed = (lg["visible"] > ln["visible"]) and (lg["total"] > ln["total"])
            if passed:
                ok += 1
            print(f"    {'OK ' if passed else '不足'} {r['title'][:26]:26s} "
                  f"可见柱 对数 {lg['visible']:2d} 根 vs 线性 {ln['visible']:2d} 根；"
                  f"彩色像素 {lg['total']} vs {ln['total']}")
        return ok, len(rows)
    finally:
        proc.terminate()


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print("用法: python tests/check_logscale.py <报告.html> [...]")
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
        ok, n = check(html, chrome, 9700 + i)
        total_ok += ok
        total += n
        if n:
            print(f"  {html.name}: {ok}/{n} 张图对数刻度生效")
    print(f"\n合计 {total_ok}/{total}")
    return 0 if total and total_ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
