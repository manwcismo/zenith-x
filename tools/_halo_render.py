import sys, os, base64
sys.path.insert(0, r'C:\zenith\app')
import ZenithX as Z
from http.server import ThreadingHTTPServer

OUT = r'C:\zenith\app\vendor\haloflux\static'
os.makedirs(OUT, exist_ok=True)

# 在固定尺寸的 iframe 里真跑一遍 haloflux，再把它自己画出来的像素原样存成 PNG。
# 尺寸写死 1920x1080，与常见窗口一致，canvas 会按这个尺寸真实渲染。
PAGE = """<!doctype html><meta charset="utf-8"><title>render</title>
<style>html,body{margin:0;background:#000;overflow:hidden}
iframe{width:100vw;height:100vh;border:0;position:absolute;left:0;top:0}</style>
<iframe id="f" src="/haloflux/lab.html?embed=1&ui=1&bgm=0&fps=0"></iframe>
<div id="log" style="position:fixed;left:8px;bottom:8px;color:#8f8;font:12px monospace;z-index:9">boot</div>
<script>
var SHOTS=[5000,12000,20000], i=0, done=[];
function say(s){document.getElementById('log').textContent=s}
function grab(){
  try{
    var d=document.getElementById('f').contentDocument;
    var c=d.getElementById('stage');
    if(!c){say('no canvas');return}
    var url=c.toDataURL('image/png');
    fetch('/_save',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({name:'v'+(i+1),data:url,w:c.width,h:c.height})}).then(function(r){return r.json()})
      .then(function(j){done.push(j.path);say('saved '+(i)+'/'+SHOTS.length+' '+c.width+'x'+c.height)});
  }catch(e){say('ERR '+e)}
  i++;
  if(i<SHOTS.length)setTimeout(grab,SHOTS[i]-SHOTS[i-1]);
  else setTimeout(function(){fetch('/_done',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})},600);
}
setTimeout(grab,SHOTS[0]);
</script>
"""

class H(Z.Handler):
    def do_GET(self):
        if self.path.startswith('/_render'):
            b = PAGE.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        return super().do_GET()
    def do_POST(self):
        if self.path == '/_save':
            d = self._read_json() or {}
            name = str(d.get('name') or 'a')
            data = str(d.get('data') or '')
            if ',' in data: data = data.split(',', 1)[1]
            p = os.path.join(OUT, 'halo_%s.png' % name)
            open(p, 'wb').write(base64.b64decode(data))
            try:
                import numpy as np, cv2
                im = cv2.imdecode(np.frombuffer(open(p,'rb').read(), np.uint8), cv2.IMREAD_COLOR)
                avg = float(im.mean()); mx = float(im.max())
                lit = float((im.max(axis=2) > 40).mean()*100)
                print('SAVED %s  %dx%d  %d KB  avg=%.1f max=%.0f lit=%.1f%%' % (
                      os.path.basename(p), d.get('w') or 0, d.get('h') or 0,
                      os.path.getsize(p)//1024, avg, mx, lit), flush=True)
            except Exception as e:
                print('SAVED %s (stat fail %s)' % (os.path.basename(p), e), flush=True)
            return self._json({"ok": True, "path": p})
        if self.path == '/_done':
            print('ALL DONE', flush=True)
            return self._json({"ok": True})
        return super().do_POST()

srv = ThreadingHTTPServer(('127.0.0.1', 8091), H)
print('render server on 8091 -> /_render', flush=True)
srv.serve_forever()
