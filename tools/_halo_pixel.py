import sys
sys.path.insert(0, r'C:\zenith\app')
import ZenithX as Z
from http.server import ThreadingHTTPServer

PROBE = r"""
<script>
window.__errs=[];
window.addEventListener('error',function(e){window.__errs.push(String(e.message))});
setTimeout(function(){try{settings.haloOn=true;settings.haloOpacity=0.35;settings.haloFps=0;
  settings.haloPanels=true;applyHalo()}catch(e){window.__errs.push('applyHalo: '+e)}},600);
setTimeout(function(){
  var info={};
  var f=document.getElementById('haloLayer');
  info.src=f.getAttribute('src');
  info.opacityNow=getComputedStyle(f).opacity;
  try{
    var w=f.contentWindow, d=w.document;
    info.ready=!!(w.HALOFLUX&&w.HALOFLUX.ready);
    var cs=d.querySelectorAll('canvas');
    info.canvasCount=cs.length;
    var best=null,px=0;
    for(var i=0;i<cs.length;i++){
      var c=cs[i];
      info['c'+i]=c.id+'|'+c.width+'x'+c.height;
      try{
        var g=c.getContext('2d');
        if(!g)continue;
        var im=g.getImageData(0,0,c.width,c.height).data;
        var lit=0,sum=0;
        for(var j=0;j<im.length;j+=4){
          var v=Math.max(im[j],im[j+1],im[j+2]);
          sum+=v; if(v>18)lit++;
        }
        var avg=sum/(im.length/4);
        info['c'+i+'_lit']=(lit/(im.length/4)*100).toFixed(1)+'%';
        info['c'+i+'_avg']=avg.toFixed(1);
        if(lit>px){px=lit;best=i}
      }catch(e){info['c'+i+'_err']=String(e).slice(0,80)}
    }
    info.best=best;
  }catch(e){info.err=String(e)}
  info.errs=window.__errs.slice(0,8);
  fetch('/_probe',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(info)});
},5000);
</script>
"""

Z.html_content = Z.html_content.replace('</body>', PROBE + '</body>')

class H(Z.Handler):
    def do_POST(self):
        if self.path == '/_probe':
            d = self._read_json() or {}
            for k in sorted(d): print('  %-16s %s' % (k, d[k]), flush=True)
            print('PROBE DONE', flush=True)
            return self._json({"ok": True})
        return super().do_POST()

srv = ThreadingHTTPServer(('127.0.0.1', 8093), H)
print('probe on 8093', flush=True)
srv.serve_forever()
