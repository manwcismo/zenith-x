# -*- coding: utf-8 -*-
"""开发用探针：验证"真数据"确实进了 HALOFLUX 环上的微面板。

做法：把 vendor/haloflux 目录临时起成一个 http 服务，用 Edge 无头打开
native/index.html，喂一份（模拟的）真机读数，等它把环重画几轮，
再把"替换了什么"回传出来。

    python _halo_data_probe.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(os.path.dirname(HERE), "app", "vendor", "haloflux")
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

PROBES = []

PROBE_JS = r"""
<script>
(function(){
  function send(o){ try{fetch('/__probe',{method:'POST',body:JSON.stringify(o)})}catch(e){} }
  window.addEventListener('load',function(){
    setTimeout(function(){
      try{
        window.HALOFLUX.data({phase:'STREAM',cpu:62,gpu:45,gputemp:58,ram:71,
          vram:6144,vramtot:8192,vrampct:75,memgb:12.4,tokens:2256,tps:38.4,
          ttfb:328,ctx:4096,ctxmax:8192,ctxpct:50,tools:2,agents:3});
      }catch(e){ send({fatal:'data threw: '+e.message}) }
      setTimeout(function(){
        var st={};
        try{ st=window.HALOFLUX.zxstat() }catch(e){ st={fatal:'zxstat: '+e.message} }
        st.slots=(function(){try{return (typeof slots!=='undefined')?slots.length:-2}catch(e){return -3}})();
        try{
          var c=document.querySelectorAll('canvas'), n=0, i;
          for(i=0;i<c.length;i++){ if(c[i].width>4&&c[i].height>4) n++ }
          st.canvas=n;
        }catch(e){ st.canvas='ERR' }
        send(st);
      },2600);
    },500);
  });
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
            PROBES.append({"raw": body[:400].decode("utf-8", "ignore")})
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_OPTIONS(self):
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
            raw = raw.replace(b"</body>", PROBE_JS.encode("utf-8") + b"</body>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        # 其余按静态文件
        rel = p.lstrip("/")
        full = os.path.normpath(os.path.join(ROOT, rel))
        if not full.startswith(os.path.abspath(ROOT)) or not os.path.isfile(full):
            self.send_response(404)
            self.end_headers()
            return
        data = open(full, "rb").read()
        ct = "text/html" if full.endswith(".html") else "application/octet-stream"
        if full.endswith((".js",)):
            ct = "application/javascript"
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    prof = tempfile.mkdtemp(prefix="zxhaloprobe_")
    url = ("http://127.0.0.1:%d/native/index.html?ui=0&bgm=0&camera=1&scan=1"
           "&tempo=0.9&ringSpeed=0.6&glow=0.8" % port)
    cmd = [EDGE, "--headless=new", "--no-first-run", "--no-default-browser-check",
           "--disable-features=Translate,BackForwardCache",
           "--user-data-dir=" + prof, "--window-size=1440,900", url]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        p.wait(timeout=30)
    except subprocess.TimeoutExpired:
        p.kill()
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
