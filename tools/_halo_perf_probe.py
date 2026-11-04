# -*- coding: utf-8 -*-
"""开发用探针：量 HALOFLUX（中央那颗大风车）到底卡在哪。

直接把 native/index.html 起成 http 服务用 Edge 无头打开（不走 iframe，
因为无头模式下 iframe 内容截不到），统计：
  · 真实 fps（rAF 帧间隔）
  · 每帧各绘制阶段耗时（drawStage / drawAdv / drawDiff / drawVal / drawIdx / agentsTick）
  · fillText 调用次数，以及我们那个"真数据"钩子每次吃掉多少时间

用法：
    python _halo_perf_probe.py            # 默认 8 秒
    python _halo_perf_probe.py 12         # 跑 12 秒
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
  var _t = [];
  var _c = {}, _n = {};
  function tick(t){ _t.push(t); if(_t.length > 900) _t.shift(); requestAnimationFrame(tick); }
  requestAnimationFrame(tick);
  // fillText 计数（在我们的钩子之前再包一层，只统计）
  var _ftN = 0, _ftT = 0;
  try{
    var _ft0 = CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText = function(){
      _ftN++; var _a = performance.now();
      try{ return _ft0.apply(this, arguments) } finally { _ftT += performance.now() - _a }
    };
  }catch(e){}
  ['drawStage','drawAdv','drawDiff','drawVal','drawIdx','agentsTick'].forEach(function(nm){
    var o = window[nm];
    if (typeof o !== 'function') return;
    window[nm] = function(){
      var t0 = performance.now();
      try { return o.apply(this, arguments) }
      finally { _c[nm] = (_c[nm]||0) + (performance.now() - t0); _n[nm] = (_n[nm]||0) + 1 }
    };
  });
  function send(o){ try{ fetch('/__probe',{method:'POST',body:JSON.stringify(o)}) }catch(e){} }
  // 分两段测：前一半不喂数据（钩子关），后一半喂数据（钩子开）
  var HALF = %d * 1000 / 2;
  var snapA = null;
  setTimeout(function(){
    snapA = { fps: fps(), per: snap(), ftN: _ftN, ftT: Math.round(_ftT) };
    _c = {}; _n = {}; _ftN = 0; _ftT = 0; _t = [];
    try{ window.HALOFLUX.data({phase:'STREAM',cpu:62,gpu:45,gputemp:58,ram:71,
        vram:6144,vramtot:8192,vrampct:75,memgb:12.4,tokens:2256,tps:38.4,
        ttfb:328,ctx:4096,ctxmax:8192,ctxpct:50,tools:2,agents:3}); }catch(e){}
  }, HALF);
  function fps(){
    if (_t.length < 3) return 0;
    return Math.round((_t.length - 1) / ((_t[_t.length-1] - _t[0]) / 1000) * 10) / 10;
  }
  function snap(){
    var o = {}, k;
    for (k in _c) o[k] = { ms: Math.round(_c[k]*10)/10, n: _n[k],
                           avg: Math.round(_c[k] / Math.max(1,_n[k]) * 100) / 100 };
    return o;
  }
  setTimeout(function(){
    var out = { A_nodata: snapA, B_data: { fps: fps(), per: snap(),
                ftN: _ftN, ftT: Math.round(_ftT) } };
    try{ out.zx = window.HALOFLUX.zxstat(); }catch(e){ out.zxErr = String(e) }
    try{ out.dpr = DPR; out.stage = stage.width + 'x' + stage.height;
         out.canvases = (function(){var c=document.querySelectorAll('canvas'),a=[],i;
           for(i=0;i<c.length;i++){ if(c[i].width>4) a.push(c[i].width+'x'+c[i].height) }
           return a})(); }catch(e){ out.geoErr = String(e) }
    send(out);
  }, HALF * 2);
})();
</script>
"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        try:
            PROBES.append(json.loads(body.decode("utf-8")))
        except Exception:
            PROBES.append({"raw": body[:600].decode("utf-8", "ignore")})
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/__ping":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"ok")
            return
        if p in ("/native/index.html", "/native/"):
            raw = open(os.path.join(ROOT, "native", "index.html"), "rb").read()
            raw = raw.replace(b"</body>", (PROBE_JS % SECS).encode("utf-8") + b"</body>")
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


SECS = 8


def main():
    global SECS
    if len(sys.argv) > 1:
        try:
            SECS = int(sys.argv[1])
        except Exception:
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    prof = tempfile.mkdtemp(prefix="zxhaloperf_")
    url = ("http://127.0.0.1:%d/native/index.html?ui=0&bgm=0&camera=1&scan=1"
           "&tempo=0.9&ringSpeed=0.6&glow=0.8" % port)
    cmd = [EDGE, "--headless=new", "--no-first-run", "--no-default-browser-check",
           "--disable-features=Translate,BackForwardCache",
           "--user-data-dir=" + prof, "--window-size=1440,900", url]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        p.wait(timeout=SECS + 4)
    except subprocess.TimeoutExpired:
        try:
            p.kill()
        except Exception:
            pass
    time.sleep(0.3)
    srv.shutdown()
    try:
        shutil.rmtree(prof, ignore_errors=True)
    except Exception:
        pass

    print("probes:", len(PROBES))
    for x in PROBES:
        print(json.dumps(x, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
