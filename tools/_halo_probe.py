import sys
sys.path.insert(0, r'C:\zenith\app')
import ZenithX as Z
from http.server import ThreadingHTTPServer

PROBE = """
<script>
window.__errs=[];
window.addEventListener('error',function(e){window.__errs.push(String(e.message))});
setTimeout(function(){try{settings.haloOn=true;settings.haloOpacity=0.35;settings.haloFps=30;applyHalo()}catch(e){window.__errs.push('applyHalo: '+e)}},500);
setTimeout(function(){
  var info={};
  info.parentWin=window.innerWidth+'x'+window.innerHeight;
  var f=document.getElementById('haloLayer');
  var fr=f.getBoundingClientRect();
  info.frameRect=Math.round(fr.width)+'x'+Math.round(fr.height);
  info.src=f?f.getAttribute('src'):null;
  info.cls=f?f.className:null;
  info.opacity=f?f.style.opacity:null;
  info.z=getComputedStyle(f).zIndex;
  info.blend=getComputedStyle(f).mixBlendMode;
  info.pe=getComputedStyle(f).pointerEvents;
  try{
    var w=f.contentWindow, d=w.document;
    info.ready=!!(w.HALOFLUX&&w.HALOFLUX.ready);
    info.hideUI=d.documentElement.classList.contains('zx-hide-ui');
    info.embed=d.documentElement.classList.contains('zx-embed');
    var c=d.getElementById('stage');
    info.canvas=c?(c.width+'x'+c.height):null;
    info.stageH=c?Math.round(c.getBoundingClientRect().height):null;
    info.fontsLink=!!d.querySelector('link[href*="fonts.googleapis"]');
    w.postMessage({halo:'fps',v:12},'*');
    w.postMessage({halo:'ui',v:true},'*');
  }catch(e){info.err=String(e)}
  setTimeout(function(){
    try{
      var w=f.contentWindow,d=w.document;
      info.afterMsg=d.documentElement.classList.contains('zx-hide-ui');
      var c=d.getElementById('stage');
      info.canvas2=c?(c.width+'x'+c.height):null;
      info.stageH2=c?Math.round(c.getBoundingClientRect().height):null;
      info.winInner=w.innerWidth+'x'+w.innerHeight;
      info.opacity2=f.style.opacity;
    }catch(e){info.err2=String(e)}
    info.errs=window.__errs.slice(0,6);
    fetch('/_probe',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(info)});
  },1200);
},3500);
</script>
"""

Z.html_content = Z.html_content.replace('</body>', PROBE + '</body>')

class H(Z.Handler):
    def do_POST(self):
        if self.path == '/_probe':
            d = self._read_json() or {}
            print('PROBE:', d, flush=True)
            return self._json({"ok": True})
        return super().do_POST()

srv = ThreadingHTTPServer(('127.0.0.1', 8094), H)
print('probe server on 8094', flush=True)
srv.serve_forever()
