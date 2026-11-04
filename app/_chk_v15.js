/* ==========================================================================
   ZENITH-X · v15 · 2D 骨骼动画吉祥物
   把立绘切成部件（身体/头/左右马尾），用父子骨骼层级驱动：
     · 呼吸（身体 Y 轴微缩放）
     · 马尾摆动（sinusoidal，跟随鼠标）
     · 头部转动（跟随鼠标 + 待机微动）
     · 部件间 transform 父子传播（转头时马尾跟着甩）
   全部本地资源，纯 CSS transform，性能开销极小。
   ========================================================================== */
(function () {
  'use strict';
  var doc = document;
  var raf = window.requestAnimationFrame || function (f) { return setTimeout(function () { f(Date.now()) }, 16) };

  /* 情绪预设：headTilt 歪头(rad)、headDrop 低头(px)、swing 马尾幅度、
     breath 呼吸频率、look 视线跟随强度。当前值每帧向目标值平滑插值，
     所以情绪切换是"渐变"而不是"跳帧"。 */
  var MOODS = {
    idle:   { headTilt: 0,     headDrop: 0,   swing: 1,    breath: 1,    look: 1 },
    listen: { headTilt: 0.012, headDrop: 1.2, swing: 0.45, breath: 1.35, look: 0.5 },
    think:  { headTilt: 0.055, headDrop: 0.4, swing: 0.7,  breath: 0.9,  look: 0.7 },
    drowsy: { headTilt: 0.085, headDrop: 3.0, swing: 0.12, breath: 0.55, look: 0.15 }
  };

  var S = {
    inited: false, running: false, frames: 0, simT: 0, t0: 0, last: 0,
    mx: 0, my: 0, tmx: 0, tmy: 0, bones: null,
    clickT: 0, blinkT: 0, blinkNext: 3.2,
    mood: 'idle', baseMood: 'idle', moodT: 0, emoT: MOODS.idle,
    emo: { headTilt: 0, headDrop: 0, swing: 1, breath: 1, look: 1 },
    spL: { p: 0, v: 0 }, spR: { p: 0, v: 0 }, prevHeadRot: 0
  };

  function setMood(name, ms) {
    if (!ms) S.baseMood = name;          // 无时长 = 基础情绪，临时情绪结束后回到它
    S.mood = name;
    S.emoT = MOODS[name] || MOODS.idle;
    S.moodT = ms || 0;
  }

  /* 外部统一入口：人格层只管说"发生了什么"，动作在这里翻译成骨骼语言 */
  function react(kind) {
    switch (kind) {
      case 'poke': case 'praise': case 'greet': case 'wake':
        S.clickT = 700; break;                // Q 弹 + 眯眼笑
      case 'ask': case 'error':
        setMood('think', 1800); break;        // 歪头想一下
      case 'blink':
        S.blinkT = 120; break;
      case 'genStart':
        setMood('listen'); break;             // 你在说话 / 她在生成，认真听着
      case 'genEnd':
        setMood('idle'); break;
    }
  }

  function $(s, r) { return (r || doc).querySelector(s) }

  /* 骨骼定义：el 是 DOM 元素，ox/oy 是旋转轴（transform-origin 相对元素左上角），parent 是父骨骼名 */
  function buildBones() {
    // 部件裁剪坐标（立绘 360x538），transform-origin 取关节位置
    return {
      body: {
        el: $('#skelBody'), parent: null,
        ox: 53, oy: 118,          // 脚底中心：呼吸以站立的脚为轴
        baseX: 13, baseY: 77
      },
      head: {
        el: $('#skelHead'), parent: 'body',
        ox: 49, oy: 76,           // 颈部
        baseX: 16, baseY: 0
      },
      tailL: {
        el: $('#skelTailL'), parent: 'head',
        ox: 24, oy: 0,            // 发束顶端：摆动时根部不裂开
        baseX: 2, baseY: 55
      },
      tailR: {
        el: $('#skelTailR'), parent: 'head',
        ox: 24, oy: 0,
        baseX: 82, baseY: 51
      },
      headHappy: {
        el: $('#skelHeadHappy'), parent: 'head',
        ox: 49, oy: 76,           // 与睁眼头完全同关节，父级旋转直接传播
        baseX: 16, baseY: 0
      }
    };
  }

  function applyTransform(b, localRot, localScaleY, localScaleX, dy) {
    if (!b || !b.el) return;
    var rot = localRot || 0;
    var sy = localScaleY || 1;
    var sx = localScaleX || 1;
    // transform-origin 设在关节
    b.el.style.transformOrigin = b.ox + 'px ' + b.oy + 'px';
    // 父级的世界矩阵传播：这里简化为"父旋转叠加到子"
    var parentRot = 0;
    var p = b.parent && S.bones ? S.bones[b.parent] : null;
    while (p) {
      parentRot += (p._rot || 0);
      p = p.parent && S.bones[p.parent];
    }
    var worldRot = parentRot + rot;
    b._rot = rot;
    var pre = dy ? 'translateY(' + dy.toFixed(2) + 'px) ' : '';
    b.el.style.transform = pre + 'rotate(' + (worldRot * 180 / Math.PI).toFixed(2) + 'deg) scale(' + sx.toFixed(4) + ',' + sy.toFixed(4) + ')';
  }

  /* 二阶弹簧：欠阻尼让它回摆两下，比纯正弦更像"有重量的头发" */
  function spring(st, target, dt, k, damp) {
    st.v += (-k * (st.p - target) - damp * st.v) * dt;
    st.p += st.v * dt;
  }

  /* 纯计算的一帧：用累积模拟时间而不是 wall clock。
     低帧率、后台标签恢复、虚拟时间截图下都不会出现动作跳变；
     探针也能用 zxskelapi.step(n) 手动推进来验收情绪与弹簧。 */
  function step(dt) {
    S.simT += dt;
    var t = S.simT;

    // 指针平滑
    S.mx += (S.tmx - S.mx) * 0.06;
    S.my += (S.tmy - S.my) * 0.06;

    // 情绪过渡：临时情绪（歪头思考）到点自动回到基础情绪
    if (S.moodT > 0) {
      S.moodT -= dt * 1000;
      if (S.moodT <= 0) { S.mood = S.baseMood; S.emoT = MOODS[S.baseMood] || MOODS.idle; }
    }
    var e = S.emo, q = S.emoT, a = Math.min(1, dt * 3.2), k;
    for (k in q) e[k] += (q[k] - e[k]) * a;

    var B = S.bones;
    if (!B) return;

    // 眨眼节拍：随机 2.6~6.4 秒眯一下，打盹时更疏
    S.blinkNext -= dt;
    if (S.blinkNext <= 0) {
      S.blinkT = 120;
      S.blinkNext = (S.mood === 'drowsy' ? 5 : 2.6) + Math.random() * 3.8;
    }
    if (S.blinkT > 0) S.blinkT = Math.max(0, S.blinkT - dt * 1000);
    if (S.clickT > 0) S.clickT = Math.max(0, S.clickT - dt * 1000);

    // 点击：一次 Q 弹；笑眼层同时承担"眨一下"和"被戳乐了"两种表情
    var pop = 0;
    if (S.clickT > 0) {
      var cp = 1 - S.clickT / 700;
      pop = Math.sin(cp * Math.PI * 1.7) * Math.exp(-cp * 2.4);
    }
    if (B.headHappy && B.headHappy.el) {
      var showFace = (S.clickT > 120 || S.blinkT > 0) ? '1' : '0';
      if (B.headHappy.el.style.opacity !== showFace) B.headHappy.el.style.opacity = showFace;
    }

    // 身体：呼吸（Y 微缩放）+ 重心摇摆 + 点击时的 squash & stretch
    var breathPhase = Math.sin(t * 1.3 * e.breath);
    var breathe = 1 + breathPhase * 0.008;
    applyTransform(B.body, Math.sin(t * 0.45) * 0.012 + S.mx * 0.03 * e.look,
                   breathe * (1 - pop * 0.055), 1 + pop * 0.045);

    // 头：跟随鼠标 + 待机微动 + 情绪歪头/低头；吸气时头也跟着抬 0.6px
    var headRot = Math.sin(t * 0.8) * 0.028 * e.swing +
                  S.mx * 0.10 * e.look + S.my * 0.016 * e.look + e.headTilt;
    var headDy = breathPhase * 0.6 + e.headDrop;
    applyTransform(B.head, headRot, 1, 1, headDy);
    // 笑眼层与睁眼头同关节同位，父级旋转自然传播，位移也要跟着走
    if (B.headHappy) applyTransform(B.headHappy, 0, 1, 1, headDy);

    // 转头的角速度 → 甩发冲量；再用弹簧积分出带惯性的摆动
    var headVel = (headRot - S.prevHeadRot) / Math.max(dt, 0.001);
    S.prevHeadRot = headRot;
    var kick = Math.max(-0.09, Math.min(0.09, -headVel * 0.05));
    var targetL = Math.sin(t * 1.55) * 0.05 * e.swing + S.mx * 0.10 * e.look + kick;
    var targetR = Math.sin(t * 1.55 + 0.7) * 0.05 * e.swing + S.mx * 0.10 * e.look + kick;
    spring(S.spL, targetL, dt, 26, 5.5);
    spring(S.spR, targetR, dt, 24, 5.2);
    applyTransform(B.tailL, S.spL.p, 1);
    applyTransform(B.tailR, S.spR.p, 1);
  }

  function loop(now) {
    S.frames++;
    if (!S.last) S.last = now;
    var dt = Math.min(0.05, (now - S.last) / 1000 || 0.016);
    S.last = now;
    step(dt);
    raf(loop);
  }

  function init() {
    // 欢迎页会被 renderWelcome 整块重建。去重要看"当前这个 box 挂没挂"，
    // 不能用全局 S.inited —— 否则切一次会话她就再也不回来了。
    var box = $('#zxMascot');
    if (!box || box.__skel) return;
    box.__skel = true;
    S.inited = true;

    // 创建骨架容器（绝对定位覆盖角色区域）
    // 部件全部按 K=0.365 从 360x538 立绘预缩放，页面里不再做 CSS scale
    var skel = doc.createElement('div');
    skel.className = 'zx-mascot-skellive';
    // 第一列就是 id 后缀，必须和 buildBones() 里的 #skelXxx 严格一致
    // （踩过坑：小写开头会让所有骨骼 el 变 null，画面静止却毫无报错）
    var parts = [
      ['Body',      '/media/skel_body_s.png',        13, 77],
      ['Head',      '/media/skel_head_s.png',        16,  0],
      ['TailL',     '/media/skel_tail_l_s.png',       2, 55],
      ['TailR',     '/media/skel_tail_r_s.png',      82, 51],
      ['HeadHappy', '/media/skel_head_happy_s.png',  16,  0]
    ];
    parts.forEach(function (p) {
      var im = doc.createElement('img');
      im.className = 'zx-mascot-skellive-p' + (p[0] === 'HeadHappy' ? ' happy' : '');
      im.id = 'skel' + p[0];
      im.alt = '';
      im.draggable = false;
      im.src = p[1];
      im.style.left = p[2] + 'px';
      im.style.top = p[3] + 'px';
      if (p[0] === 'HeadHappy') im.style.opacity = 0;
      skel.appendChild(im);
    });
    box.insertBefore(skel, box.firstChild);

    // 隐藏原 2D 立绘（保留占位）
    var live = box;
    live.classList.add('skel-on');

    S.bones = buildBones();

    // 指针跟随
    box.addEventListener('pointermove', function (e) {
      var r = box.getBoundingClientRect();
      S.tmx = Math.max(-1, Math.min(1, (e.clientX - (r.left + r.width / 2)) / (r.width * 0.85)));
      S.tmy = Math.max(-1, Math.min(1, (e.clientY - (r.top + r.height * 0.45)) / (r.height * 0.8)));
    });
    box.addEventListener('pointerleave', function () { S.tmx = 0; S.tmy = 0; });

    // 点击：弹一下（身体骨骼抖）
    box.addEventListener('click', function () {
      S.clickT = 700;
    });

    // 只起一条渲染循环：DOM 重建时上面的部件会重挂，循环照旧驱动新的 S.bones
    if (!S.running) { S.running = true; raf(loop); }
  }

  /* 对外接口放在模块顶层，不等 init —— 人格层的全局 hook 可能比欢迎页更早触发 */
  window.zxskelapi = {
    ready: function () { return S.inited },
    bones: function () { return Object.keys(S.bones || {}).length },
    // 真正挂上 DOM 的骨骼数；为 0 说明 id 又对不上了，别再以为"她在动"
    live: function () {
      var n = 0, k;
      for (k in (S.bones || {})) { if (S.bones[k].el) n++ }
      return n;
    },
    react: react,
    mood: function (name, ms) { setMood(name, ms) },
    blink: function () { S.blinkT = 120 },
    // 自检：无头环境里 rAF 会被节流，用它手动推进 n 帧验证插值/弹簧
    step: function (n, dt) {
      var d = dt || 0.016;
      for (var i = 0; i < (n || 1); i++) step(d);
      return +S.simT.toFixed(3);
    },
    state: function () {
      return {
        mood: S.mood, base: S.baseMood, frames: S.frames,
        tilt: +S.emo.headTilt.toFixed(3),
        tail: +S.spL.p.toFixed(3),
        face: S.clickT > 120 || S.blinkT > 0
      };
    }
  };

  function hook() {
    if (typeof window.renderWelcome !== 'function' || window.renderWelcome.__skel) return;
    var orig = window.renderWelcome;
    var wrapped = function () {
      var r = orig.apply(this, arguments);
      try { setTimeout(init, 60) } catch (e) {}
      return r;
    };
    wrapped.__skel = true;
    window.renderWelcome = wrapped;
  }

  function boot() {
    if (!doc.body.classList.contains('zx5')) return;
    hook();
    setTimeout(init, 120);
  }

  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', boot);
  else boot();
})();

