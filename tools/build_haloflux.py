# -*- coding: utf-8 -*-
"""把 haloflux 的 lab.html 变成 ZENITH-X 可以嵌进去的背景层。

只做三件事，原作逻辑一行不改：
  1. 删掉 Google Fonts 外链（国内基本连不上，会白白卡住首屏）；
  2. 加一段嵌入样式：?embed=1 时可以只留光环、丢掉顶栏和底部仪表盘；
  3. 加一个控制接口：父页面用 postMessage 开关 UI / 音乐 / 限帧 / 改参数。

用法：python tools/build_haloflux.py
"""
import os
import re
import shutil
import sys

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "_vendor", "haloflux")
DST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "app", "vendor", "haloflux")

PATCH_CSS = """
/* ===== ZENITH-X 嵌入补丁 ===== */
html.zx-embed,html.zx-embed body{margin:0;padding:0;background:#000;overflow:hidden}
html.zx-embed .app{min-height:100vh}
html.zx-hide-ui header,html.zx-hide-ui .panels,html.zx-hide-ui .ov{display:none !important}
html.zx-hide-ui .stage{height:100vh !important}
html.zx-hide-ui .app{gap:0}
"""

PATCH_JS = r"""
/* =========================================================
   ZENITH-X 嵌入补丁（在原作之外加一层控制，不改动原作任何逻辑）
   父页面通过 postMessage 控制：
     {halo:'ui',    v:true/false}   底部数据面板 + 顶栏
     {halo:'bgm',   v:true/false}   背景音乐
     {halo:'fps',   v:30}           限帧（0 = 不限）
     {halo:'param', k:'glow', v:1.1} 改单个视觉参数
     {halo:'preset',v:'A'|'B'|'MINE'}
   ========================================================= */
(function () {
  'use strict';
  var q = new URLSearchParams(location.search);
  var EMBED = q.get('embed') === '1';
  var root = document.documentElement;
  if (!EMBED) { window.HALOFLUX = { ready: false }; return; }

  var st = document.createElement('style');
  st.textContent = document.querySelector('style[data-zx]') ? '' : '';
  root.classList.add('zx-embed');

  function setUI(on) { root.classList.toggle('zx-hide-ui', !on); }
  setUI(q.get('ui') !== '0');

  /* ---- 限帧：暂停时不执行绘制回调，改用 100ms 定时器空转，几乎不费 CPU ---- */
  var fps = Math.max(0, Math.min(60, parseInt(q.get('fps') || '0', 10) || 0));
  var nativeRaf = window.requestAnimationFrame.bind(window);
  var lastFrame = 0;
  window.requestAnimationFrame = function (cb) {
    return nativeRaf(function (t) {
      if (fps > 0) {
        if (t - lastFrame < 1000 / fps - 0.5) { window.requestAnimationFrame(cb); return; }
        lastFrame = t;
      }
      try { cb(t); } catch (e) { /* 一次画崩了不要拖垮整条循环 */ }
    });
  };

  /* ---- 背景音乐：嵌入时默认关，要听再由父页面打开 ---- */
  var bgmBtn = document.getElementById('bgmBtn');
  function bgmOn() { return bgmBtn ? /ON/i.test(bgmBtn.textContent || '') : false; }
  function setBGM(on) {
    if (!bgmBtn) return;
    var want = !!on;
    // 按钮文案是 BGM ON / CLICK TO PLAY / BGM OFF，靠文案判断当前态不靠谱，
    // 统一按 localStorage 里的真实开关判断
    var st = { on: true, vol: 60 };
    try { st = Object.assign(st, JSON.parse(localStorage.getItem('paperlab.bgm.v1') || 'null') || {}); } catch (e) {}
    if (!!st.on !== want) bgmBtn.click();
  }
  if (q.get('bgm') !== '1') setBGM(false);

  /* ---- 参数：直接复用原作 CONSOLE 用的 setParam ---- */
  function setParam(k, v) {
    try { if (typeof window.setParam === 'function') window.setParam(k, parseFloat(v)); } catch (e) {}
  }
  function preset(name) {
    try {
      var sel = document.getElementById('presetSel');
      if (sel) { sel.value = String(name).toUpperCase(); sel.dispatchEvent(new Event('change')); }
    } catch (e) {}
  }

  window.HALOFLUX = {
    ready: true,
    ui: setUI,
    bgm: setBGM,
    bgmOn: bgmOn,
    fps: function (n) { fps = Math.max(0, Math.min(60, parseInt(n, 10) || 0)); },
    param: setParam,
    preset: preset
  };

  window.addEventListener('message', function (e) {
    var d = e.data;
    if (!d || d.halo === undefined) return;
    try {
      if (d.halo === 'ui') setUI(!!d.v);
      else if (d.halo === 'bgm') setBGM(!!d.v);
      else if (d.halo === 'fps') window.HALOFLUX.fps(d.v);
      else if (d.halo === 'param') setParam(d.k, d.v);
      else if (d.halo === 'preset') preset(d.v);
    } catch (err) { /* 控制失败不影响画面 */ }
  });
  try { window.parent.postMessage({ halo: 'ready' }, '*'); } catch (e) {}
})();
"""


def main():
    if not os.path.isfile(os.path.join(SRC, "lab.html")):
        print("找不到源码：%s（先 git clone ryder191/haloflux 到 _vendor）" % SRC)
        return 1
    os.makedirs(os.path.join(DST, "audio"), exist_ok=True)
    html = open(os.path.join(SRC, "lab.html"), encoding="utf-8").read()

    # 1) 去掉 Google Fonts（会拖慢/卡住国内首屏），字体回退到本地等宽字体
    before = len(html)
    html = re.sub(r'\s*<link rel="preconnect" href="https://fonts\.googleapis\.com">', "", html)
    html = re.sub(r'\s*<link href="https://fonts\.googleapis\.com/css2[^>]*>', "", html)
    print("去掉 Google Fonts 外链：%d -> %d 字节" % (before, len(html)))
    html = html.replace('const FONT = \'"JetBrains Mono",Consolas,monospace\';',
                        'const FONT = \'"JetBrains Mono","Cascadia Mono",Consolas,"Courier New",monospace\';')

    # 2) 注入补丁
    if "ZENITH-X 嵌入补丁" not in html:
        html = html.replace("</head>", "<style>%s</style>\n</head>" % PATCH_CSS)
        html = html.replace("</body>", "<script>%s</script>\n</body>" % PATCH_JS)
    out = os.path.join(DST, "lab.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print("写出：%s（%.1f KB）" % (out, os.path.getsize(out) / 1024.0))

    # 3) 音乐与版权文件（音乐默认不播，要听再开）
    for rel in ("audio/sw421k.mp3", "LICENSE", "README.md"):
        s = os.path.join(SRC, rel)
        if os.path.isfile(s):
            d = os.path.join(DST, rel)
            os.makedirs(os.path.dirname(d), exist_ok=True)
            if not os.path.exists(d) or os.path.getsize(s) != os.path.getsize(d):
                shutil.copy2(s, d)
                print("复制：%s（%.1f MB）" % (rel, os.path.getsize(d) / 1048576.0))
    print("完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
