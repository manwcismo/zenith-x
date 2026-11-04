# -*- coding: utf-8 -*-
"""开发用探针：HALOFLUX 卡顿对照实验（定位瓶颈，不改任何渲染代码）。

直接打开 native/index.html，逐项关掉可疑的昂贵开销，同步强制 flush
（getImageData 会等 GPU/光栅化完成），量出每帧真实墙钟耗时：

    A 基线（原样）
    B 强制 DPR=1（画布像素降到 1/4）
    C 禁掉 ctx.filter（canvas2d 的 blur 是最贵的操作之一）
    D 强制 DPR=1 + 禁 filter
    E 顺便量一下我们那个"真数据" fillText 钩子每次吃掉多少

    python _halo_perf_ab.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(os.path.dirname(HERE), "app", "vendor", "haloflux")
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
if not os.path.exists(EDGE):
    EDGE = r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"

PROBES = []

PROBE_JS = r"""
<script>
(function(){
  function send(o){ try{fetch('/__probe',{method:'POST',body:JSON.stringify(o)})}catch(e){} }
  var _origFilter = Object.getOwnPropertyDescriptor(
        CanvasRenderingContext2D.prototype, 'filter');
  var _filterOff = false, _nofilterDesc = {
    configurable: true,
    get: function(){ return 'none' },
    set: function(v){ /* 丢弃：原生 HALOFLUX 里的 blur 一律不生效 */ }
  };
  function setFilterOff(v){
    try{
      if (v && !_filterOff) { Object.defineProperty(CanvasRenderingContext2D.prototype,'filter',_nofilterDesc); _filterOff = true }
      else if (!v && _filterOff && _origFilter) { Object.defineProperty(CanvasRenderingContext2D.prototype,'filter',_origFilter); _filterOff = false }
    }catch(e){}
  }
  // 同步跑 N 帧并强制 flush，量每帧真实耗时（绕开无头模式对 rAF 的节流）
  function bench(n){
    var i, t0;
    // 先跑 2 帧热身
    for (i=0;i<2;i++){ origFrame(performance.now()); stage.getContext('2d').getImageData(0,0,1,1) }
    t0 = performance.now();
    for (i=0;i<n;i++){ origFrame(performance.now()); stage.getContext('2d').getImageData(0,0,1,1) }
    return (performance.now() - t0) / n;
  }
  function px(){
    var c = document.querySelectorAll('canvas'), a = 0, i;
    for (i=0;i<c.length;i++){ a += c[i].width * c[i].height }
    return a;
  }
  window.addEventListener('load', function(){
    setTimeout(function(){
      var out = {err:[]};
      try{
        // 停掉原生 rAF 循环，改由 bench 手动驱动，避免两套计时打架
        window.__wpPaused = 1;
        out.dpr0 = DPR; out.px0 = px();
        out.A_base   = Math.round(bench(12)*100)/100;
        setFilterOff(true);
        out.C_nofilt = Math.round(bench(12)*100)/100;
        setFilterOff(false);
        try{ DPR = 1; resizeAll(); }catch(e){ out.err.push('dpr: '+e) }
        out.px1 = px(); out.dpr1 = DPR;
        out.B_dpr1   = Math.round(bench(12)*100)/100;
        setFilterOff(true);
        out.D_both   = Math.round(bench(12)*100)/100;
        setFilterOff(false);
        // 钩子开销：喂真读数后，单帧多花多少
        try{
          var t0 = performance.now(), i;
          for (i=0;i<12;i++) origFrame(performance.now());
          out.E_hookOn_perFrame = Math.round((performance.now()-t0)/12*100)/100;
          window.HALOFLUX.data({phase:'STREAM',cpu:62,gpu:45,gputemp:58,ram:71,
            vram:6144,vramtot:8192,vrampct:75,memgb:12.4,tokens:2256,tps:38.4,
            ttfb:328,ctx:4096,ctxmax:8192,ctxpct:50,tools:2,agents:3});
          t0 = performance.now();
          for (i=0;i<12;i++) origFrame(performance.now());
          out.E_afterData_perFrame = Math.round((performance.now()-t0)/12*100)/100;
        }catch(e){ out.err.push('hook: '+String(e)) }
        out.canvasSizes = (function(){var c=document.querySelectorAll('canvas'),a=[],i;
          for(i=0;i<c.length;i++){ if(c[i].width>4) a.push(c[i].width+'x'+c[i].height) }
          return a})();
      }catch(e){ out.fatal = String(e && e.stack || e).slice(0,500) }
      send(out);
    }, 2500);
  });
})();
</script>
"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        try:
            PROBES.append(json.loads(body.decode("utf-8")))
        except Exception:
            PROBES.append({"raw": body[:600].decode("utf-8", "ignore")})
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/native/index.html", "/native/"):
            raw = open(os.path.join(ROOT, "native", "index.html"), "rb").read()
            raw = raw.replace(b"</body>", PROBE_JS.encode("utf-8") + b"</body>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        rel = p.lstrip("/")
        full = os.path.normpath(os.path.join(ROOT, rel))
        if not full.startswith(os.path.abspath(ROOT)) or not os.path.isfile(full):
            self.send_response(404)
            self.end_headers()
            return
        data = open(full, "rb").read()
        ct = "text/html" if full.endswith(".html") else "application/octet-stream"
        if full.endswith(".js"):
            ct = "application/javascript"
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    prof = tempfile.mkdtemp(prefix="zxhaloab_")
    url = ("http://127.0.0.1:%d/native/index.html?ui=0&bgm=0&camera=1&scan=1"
           "&tempo=0.9&ringSpeed=0.6&glow=0.8" % port)
    cmd = [EDGE, "--headless=new", "--no-first-run", "--no-default-browser-check",
           "--disable-features=Translate,BackForwardCache",
           "--user-data-dir=" + prof, "--window-size=1440,900", url]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        p.wait(timeout=26)
    except subprocess.TimeoutExpired:
        try:
            p.kill()
        except Exception:
            pass
    time.sleep(0.3)
    srv.shutdown()
    shutil.rmtree(prof, ignore_errors=True)

    print("probes:", len(PROBES))
    for x in PROBES:
        print(json.dumps(x, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
