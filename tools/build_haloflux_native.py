# -*- coding: utf-8 -*-
"""把 HALOFLUX 的「原生壁纸版」原封不动地搬进 ZENITH-X，只在外层加一个桥接脚本。

仓库：https://github.com/Ryder191/haloflux （PolyForm Noncommercial 1.0.0）
用法：python tools/build_haloflux_native.py

产出：app/vendor/haloflux/native/index.html + wp.js
  · 一行渲染代码都不改 —— 中间的圆环/光束就是原站那个效果
  · 只追加一个 <script>：读 URL 参数 + 暴露 window.HALOFLUX + 监听 postMessage，
    让驾驶舱能用本机真实指标（tok/s、阶段、GPU…）去驱动它
  · 不拷 7.5MB 的 mp3：驾驶舱里默认关音乐
"""
import os
import re
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "_vendor", "haloflux", "wallpaper")
OUT = os.path.join(ROOT, "app", "vendor", "haloflux", "native")

BRIDGE = r"""
<style>
/* ui=0 时原版只把 header/.panels 移出流，但 .stage 仍按自身内容算高，
   底部会空出一大块。驾驶舱里要的是"整个中栏就是这一个圆环"，这里强制铺满。 */
html,body{overflow:hidden;background:#06070a}
.app{display:block !important;position:relative;height:100vh}
.stage,.stage#stageWrap{position:absolute !important;left:0;right:0;top:0;bottom:0;width:100%;height:100%}
</style>
<!-- ============================================================
     ZENITH-X 桥接层（新增，不修改 HALOFLUX 任何一行渲染代码）
     原生 HALOFLUX 本来由 Wallpaper Engine 的属性驱动，
     这里复用它自己暴露的 window.wallpaperPropertyListener.applyUserProperties，
     再补一个 window.HALOFLUX + postMessage 接口给驾驶舱实时调用。
     ============================================================ -->
<script>
(function(){
  var Q=new URLSearchParams(location.search);
  function num(k,d){var v=parseFloat(Q.get(k));return isFinite(v)?v:d}
  function boo(k,d){var v=Q.get(k);return v==null?d:(v!=='0'&&v!=='false')}
  var P={
    preset:(Q.get('preset')||'MINE').toUpperCase(),
    tempo:num('tempo',0.45), ringSpeed:num('ringSpeed',0.12),
    glow:num('glow',0.9),    beamGlow:num('beamGlow',1.6),
    camZoom:num('camZoom',1), camera:boo('camera',false),
    scanlines:boo('scan',true), showui:boo('ui',false), music:boo('bgm',false)
  };
  function push(){
    try{
      if(window.wallpaperPropertyListener&&window.wallpaperPropertyListener.applyUserProperties){
        window.wallpaperPropertyListener.applyUserProperties({
          preset:{value:P.preset}, tempo:{value:P.tempo}, ringspeed:{value:P.ringSpeed},
          glow:{value:P.glow}, beamglow:{value:P.beamGlow}, camzoom:{value:P.camZoom},
          camera:{value:P.camera}, scanlines:{value:P.scanlines},
          showui:{value:P.showui}, music:{value:P.music}, volume:{value:0}
        });
      }
    }catch(e){}
    // 参数函数可能在主脚本里稍晚才定义，这里再兜一次
    try{
      if(typeof setParam==='function'){
        var s=function(k,v){try{setParam(k,v,true)}catch(e){}};
        s('tempo',P.tempo); s('ringSpeed',P.ringSpeed); s('glow',P.glow);
        s('beamGlow',P.beamGlow); s('camZoom',P.camZoom);
        s('camera',P.camera?1:0); s('scan',P.scanlines?1:0);
      }
    }catch(e){}
    // 驾驶舱只需要中间那个圆环：把原生界面上的假数据浮层一起隐掉
    try{
      var sel='header,.panels,.ov,#chk,.status,.music,.console,.cap';
      var ns=document.querySelectorAll(sel);
      for(var i=0;i<ns.length;i++){ns[i].style.visibility='hidden';ns[i].style.pointerEvents='none'}
    }catch(e){}
    try{var ap=document.querySelector('.app');if(ap)ap.style.gridTemplateRows='minmax(0,1fr)'}catch(e){}
    try{if(window.__bgm)window.__bgm.set(!!P.music)}catch(e){}
    try{if(typeof resizeAll==='function')resizeAll()}catch(e){}
  }
  [0,150,450,1000,2000].forEach(function(t){setTimeout(push,t)});

  // stopafter=<ms>：到点之后把 rAF 变成空操作，让画面停在一帧上。
  // 只给开发截图用（Chromium 的 --virtual-time-budget 遇上"永不空闲的 rAF"会卡死），
  // 正常运行时不带这个参数。
  var _stop = num('stopafter', 0);
  if (_stop > 0) {
    setTimeout(function(){
      try { window.requestAnimationFrame = function(){ return 0; }; } catch (e) {}
    }, _stop);
  }

  window.HALOFLUX={
    ready:true,
    /* 驾驶舱按真实指标调这个：tempo/ringSpeed/glow/beamGlow/camZoom/camera/scan */
    set:function(o){
      if(!o)return;
      var ks=['tempo','ringSpeed','glow','beamGlow','camZoom','camera','scan'];
      for(var i=0;i<ks.length;i++){if(o[ks[i]]!=null)P[ks[i]]=o[ks[i]]}
      try{
        if(typeof setParam==='function'){
          var s=function(k,v){try{setParam(k,v,true)}catch(e){}};
          if(o.tempo!=null)s('tempo',o.tempo);
          if(o.ringSpeed!=null)s('ringSpeed',o.ringSpeed);
          if(o.glow!=null)s('glow',o.glow);
          if(o.beamGlow!=null)s('beamGlow',o.beamGlow);
          if(o.camZoom!=null)s('camZoom',o.camZoom);
          if(o.camera!=null)s('camera',o.camera?1:0);
          if(o.scan!=null)s('scan',o.scan);
        }
      }catch(e){}
    },
    /* 驾驶舱关掉 / 空闲太久时暂停它的 rAF，别白烧 GPU */
    pause:function(v){try{window.__wpPaused=!!v}catch(e){}},
    params:function(){return P}
  };
  window.addEventListener('message',function(e){
    var d=e&&e.data;
    if(!d||typeof d!=='object')return;
    if(d.type==='halo.set')window.HALOFLUX.set(d.values||{});
    else if(d.type==='halo.pause')window.HALOFLUX.pause(d.value);
    else if(d.type==='halo.ping'){try{(e.source||window.parent).postMessage({type:'halo.ready'},'*')}catch(err){}}
  });
  try{window.parent.postMessage({type:'halo.ready'},'*')}catch(e){}
})();
</script>
</body>
"""


def main():
    src_html = os.path.join(SRC, "index.html")
    if not os.path.isfile(src_html):
        raise SystemExit("找不到源: %s" % src_html)
    html = open(src_html, encoding="utf-8").read()
    if "ZENITH-X 桥接层" in html:
        raise SystemExit("源里已经有桥接层了，别重复注入")

    i = html.rfind("</body>")
    if i < 0:
        raise SystemExit("源没有 </body>")
    html = html[:i] + BRIDGE + html[i + len("</body>"):]

    # 本地离线：仓库里的壁纸版本身没有外链字体，这里兜底检查一遍
    html = re.sub(r"<link[^>]+fonts\.googleapis\.com[^>]*>", "", html)
    html = re.sub(r"<link[^>]+fonts\.gstatic\.com[^>]*>", "", html)

    os.makedirs(OUT, exist_ok=True)
    open(os.path.join(OUT, "index.html"), "w", encoding="utf-8").write(html)
    wp = os.path.join(SRC, "wp.js")
    if os.path.isfile(wp):
        shutil.copyfile(wp, os.path.join(OUT, "wp.js"))
    lic = os.path.join(ROOT, "_vendor", "haloflux", "LICENSE")
    if os.path.isfile(lic):
        shutil.copyfile(lic, os.path.join(OUT, "LICENSE"))
    print("built:", OUT)
    print("  index.html", os.path.getsize(os.path.join(OUT, "index.html")), "bytes")


if __name__ == "__main__":
    main()
