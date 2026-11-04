import sys, os
sys.path.insert(0, r'C:\zenith\app')
import ZenithX as Z
from http.server import ThreadingHTTPServer
Z.html_content = Z.html_content.replace('</body>',
  '<script>setTimeout(function(){try{settings.haloOn=true;settings.haloOpacity=0.35;settings.haloFps=0;applyHalo();persistSettings();console.log("HALO auto-on")}catch(e){console.warn(e)}},600)</script></body>')
srv = ThreadingHTTPServer(('127.0.0.1', 8097), Z.Handler)
print('serving on 8097', flush=True)
srv.serve_forever()
