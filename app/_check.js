
/* 3D 吉祥物舞台（iframe 内）。

   针对 AI 生成的吉祥物模型优化：
     · 高 DPR 渲染 + ACES 色调映射 → 线条干净、色彩更亮
     · 四灯布局（主/补/轮廓/顶）→ 脸部与头发有层次
     · root 级动作：Y 轴独立呼吸、鼠标跟随、被戳弹跳、悬停前倾
     · 身后柔光随界面强调色
   有 morph 的模型（VRM/VRChat）自动走表情动画分支。

   注意：不要碰骨骼！模型带大量同名辅助对象，转骨骼会整个人倒过来。
*/
(function () {
  var q = new URLSearchParams(location.search);
  var W = parseInt(q.get('w') || '360', 10);
  var H = parseInt(q.get('h') || '560', 10);
  var FOV = parseFloat(q.get('fov') || '30');
  var CY = parseFloat(q.get('cy') || '0.85');
  var ZOOM = parseFloat(q.get('zoom') || '2.35');
  var MODEL = q.get('model') || '/models/mascot.glb';
  var STICKER = q.get('sticker') || '/media/mascot_full_open.png';

  var st = { ready: false, failed: null, morphs: 0, frames: 0 };
  window.__state = st;

  var renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.setSize(W, H);
  renderer.outputEncoding = THREE.sRGBEncoding;
  /* 不用 ACES：AI 贴图已经带烘焙色调，再做一次电影色调会偏色发灰 */
  renderer.toneMapping = THREE.NoToneMapping;
  document.body.appendChild(renderer.domElement);

  var scene = new THREE.Scene();
  var cam = new THREE.PerspectiveCamera(FOV, W / H, 0.05, 60);
  // 贴图自带烘焙光影：只给很轻的环境 + 一盏主光，避免过曝
  // 二渲三：光照要弱，靠贴图自身的明暗（toon 阶梯）来表现立体
  scene.add(new THREE.HemisphereLight(0xffffff, 0x2c3242, 0.38));
  var key = new THREE.DirectionalLight(0xfff2e8, 0.58); key.position.set(1.4, 2.4, 2.4); scene.add(key);
  var rim = new THREE.DirectionalLight(0x9fc0ff, 0.28); rim.position.set(-1.2, 1.6, -2.2); scene.add(rim);
  window.__rim = rim;

  var root = null, face = null, morph = {};

  // 立绘投影贴图在模型加载链里先加载（保证材质创建时已就绪）
  var ptr = { x: 0, y: 0, tx: 0, ty: 0, hover: false, pokeT: 0, blinkT: 0, blinkPhase: 0, t0: 0,
              dragging: false, dragX: 0, jumpT: 0, generating: false,
              night: false, react: null, reactT: 0,
              dizzy: 0, drowsy: false, lastRotY: 0, clicks: [] };

  function m(name, v) {
    var i = morph[name];
    if (i === undefined || !face) return;
    face.morphTargetInfluences[i] = v;
  }

  new THREE.GLTFLoader().load(MODEL, function (g) {
    root = g.scene;
    scene.add(root);

    /* 这几行是"正立"的关键，别改顺序、别删 */
    root.rotation.y = 0;
    root.updateMatrixWorld(true);
    var box = new THREE.Box3().setFromObject(root);
    var c = new THREE.Vector3(); box.getCenter(c);
    root.position.x -= c.x;
    root.position.z -= c.z;
    root.updateMatrixWorld(true);

    // 脚下柔影
    try {
      var shadow = new THREE.Mesh(
        new THREE.CircleGeometry(0.52, 40),
        new THREE.MeshBasicMaterial({ color: 0x0a0c12, transparent: true, opacity: 0.30, depthWrite: false })
      );
      shadow.rotation.x = -Math.PI / 2;
      shadow.position.y = 0.012;
      scene.add(shadow);
    } catch (e3) {}

    // 环绕光点
    try {
      var N = 22;
      var pos = new Float32Array(N * 3);
      for (var i = 0; i < N; i++) {
        var r = 0.55 + Math.random() * 0.35;
        var a = Math.random() * Math.PI * 2;
        pos[i * 3] = Math.cos(a) * r;
        pos[i * 3 + 1] = 0.35 + Math.random() * 1.15;
        pos[i * 3 + 2] = Math.sin(a) * r;
      }
      var gGeo = new THREE.BufferGeometry();
      gGeo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
      window.__sparkles = new THREE.Points(gGeo, new THREE.PointsMaterial({
        size: 0.030, color: 0xffd2e4, transparent: true,
        opacity: 0.7, depthWrite: false, blending: THREE.AdditiveBlending
      }));
      scene.add(window.__sparkles);
    } catch (e3) {}

    // 爱心喷射
    window.__hearts = [];
    window.__heartTex = (function () {
      var c = document.createElement('canvas'); c.width = c.height = 64;
      var x = c.getContext('2d');
      x.fillStyle = '#ff7fa8'; x.font = '52px serif';
      x.textAlign = 'center'; x.textBaseline = 'middle';
      x.fillText('♥', 32, 34);
      return new THREE.CanvasTexture(c);
    })();
    window.__spawnHearts = function (n) {
      for (var i = 0; i < (n || 4); i++) {
        var sp = new THREE.Sprite(new THREE.SpriteMaterial({
          map: window.__heartTex, transparent: true, opacity: 0.95, depthWrite: false
        }));
        sp.position.set((Math.random() - 0.5) * 0.55, 1.15 + Math.random() * 0.35, 0.35 + Math.random() * 0.25);
        var sc = 0.10 + Math.random() * 0.08;
        sp.scale.set(sc, sc, sc);
        scene.add(sp);
        window.__hearts.push({ sp: sp, t: 0, vx: (Math.random() - 0.5) * 0.010, vy: 0.012 + Math.random() * 0.008 });
      }
    };

    root.traverse(function (o) {
      if (o.isMesh && o.material && !o.__isOutline) {
        try {
          var oldMat = Array.isArray(o.material) ? o.material[0] : o.material;
          var g = new Uint8Array([72, 140, 220, 255]);
          var grad = new THREE.DataTexture(g, g.length, 1, THREE.RedFormat);
          grad.minFilter = THREE.NearestFilter;
          grad.magFilter = THREE.NearestFilter;
          grad.generateMipmaps = false;
          grad.needsUpdate = true;
          var toon = new THREE.MeshToonMaterial({
            map: oldMat.map || null,
            normalMap: oldMat.normalMap || null,
            gradientMap: grad,
            transparent: oldMat.transparent,
            alphaTest: oldMat.alphaTest,
            side: oldMat.side
          });
          o.material = toon;
          try {
            var outline = new THREE.Mesh(o.geometry, new THREE.MeshBasicMaterial({
              color: 0x221322, side: THREE.BackSide
            }));
            outline.__isOutline = true;
            outline.scale.set(1.035, 1.035, 1.035);
            outline.renderOrder = -1;
            o.add(outline);
          } catch (e4) {}
        } catch (e3) {}
      }
      if (o.isMesh && o.morphTargetDictionary && !face) face = o;
    });
    morph = (face && face.morphTargetDictionary) || {};
    if (Object.keys(morph).length) {
      m('facial_bs.mouthSmileLeft', 0.26);
      m('facial_bs.mouthSmileRight', 0.26);
    }

    // 自动取景
    (function () {
      var sv = root.scale.clone(), rt = root.rotation.clone();
      root.scale.set(1, 1, 1); root.rotation.set(0, 0, 0);
      root.updateMatrixWorld(true);
      var b2 = new THREE.Box3().setFromObject(root);
      var sz = new THREE.Vector3(); b2.getSize(sz);
      root.scale.copy(sv); root.rotation.copy(rt);
      root.updateMatrixWorld(true);
      var cy = b2.min.y + sz.y * 0.52;
      var dist = sz.y * 1.42;
      if (isFinite(cy) && cy > 0.01) CY = cy;
      if (isFinite(dist) && dist > 0.2) ZOOM = dist;
    })();
    cam.position.set(0, CY, ZOOM);
    cam.lookAt(0, CY, 0);

    st.morphs = Object.keys(morph).length;
    st.ready = true;
    loop();
  }, undefined, function (e) { st.failed = String((e && e.message) || e); });

  function loop() {
    requestAnimationFrame(function (now) {
      if (!st.ready) return loop();
      if (!ptr.t0) ptr.t0 = now;
      var t = (now - ptr.t0) / 1000;

      ptr.x += (ptr.tx - ptr.x) * 0.10;
      ptr.y += (ptr.ty - ptr.y) * 0.10;

      if (root) {
        if (Object.keys(morph).length === 0) {
          // ---- AI 模型：整体动作 ----
          var brY = 1 + Math.sin(t * 1.3) * 0.012;
          var brXZ = 1 + Math.sin(t * 1.3) * 0.005;
          // 出场：加载完从半尺寸长大（700ms），避免"啪"地出现
          var enterK = 1;
          if ((st.enterT || 0) < 700) {
            st.enterT = (st.enterT || 0) + 16.7;
            var e2 = Math.min(1, st.enterT / 700);
            enterK = 0.55 + 0.45 * (1 - Math.pow(1 - e2, 3));
          }
          root.scale.set(brXZ * enterK, brY * enterK, brXZ * enterK);

          var wantY = ptr.x * 0.55 + Math.sin(t * 0.5) * 0.06;
          var wantX = -ptr.y * 0.14 + Math.sin(t * 1.15) * 0.014;
          if (ptr.hover) wantX += -0.06;
          root.rotation.y += (wantY - root.rotation.y) * 0.10;
          root.rotation.x += (wantX - root.rotation.x) * 0.10;

          if (ptr.pokeT > 0) {
            var k = ptr.pokeT / 900;
            var pop = 1 + Math.sin((900 - ptr.pokeT) / 900 * Math.PI) * 0.14 * k;
            root.scale.multiplyScalar(pop);
            root.rotation.z = Math.sin(now / 24) * 0.10 * k;
            root.rotation.x += -0.12 * k;
            ptr.pokeT -= 16.7;
          } else if (root.rotation.z) {
            root.rotation.z += (0 - root.rotation.z) * 0.12;
          }

          root.position.y = Math.sin(t * 0.8) * 0.012;

          // 对话反应姿态（2.2 秒后淡出）
          if (ptr.reactT > 0) {
            ptr.reactT -= 16.7;
            var rk = Math.max(0, ptr.reactT / 2200);
            if (ptr.react === 'ask') {
              root.rotation.z = Math.sin(now / 240) * 0.14 * rk;      // 歪头
            } else if (ptr.react === 'error') {
              root.rotation.x += 0.16 * rk;                            // 低头
            } else if (ptr.react === 'praise') {
              root.rotation.y += (1 - rk) * 0.16;                      // 开心转圈
            }
            if (ptr.reactT <= 0) ptr.react = null;
          }

          // 时间感知：深夜打盹（23:00-06:00）
          if (ptr.night) {
            root.rotation.x += 0.045;                                  // 略低头
            root.position.y -= 0.012;                                  // 整体略沉
          }

          // 惯性：旋转快的时候身体反向倾斜一点（马尾甩起来的感觉）
          var rotSpeed = root.rotation.y - (ptr.lastRotY || 0);
          ptr.lastRotY = root.rotation.y;
          root.rotation.z += (Math.max(-0.18, Math.min(0.18, -rotSpeed * 2.2)) - (root.rotation.z || 0)) * 0.16;

          // 连击晕眩：快速连点 5 次 → 晕头转向 2.4 秒
          if (ptr.dizzy > 0) {
            ptr.dizzy -= 16.7;
            var dk = ptr.dizzy / 2400;
            root.rotation.z = Math.sin(now / 70) * 0.22 * dk;
            root.rotation.x += 0.04 * dk;
          }

          // 失焦瞌睡：窗口不在前台时，整体沉下来
          if (ptr.drowsy) {
            root.rotation.x += 0.08;
            root.position.y -= 0.020;
          }

          // 拖拽旋转：按住拖动转着看（松手用弹簧回正，带一点回弹）
          if (ptr.dragging) {
            root.rotation.y += (ptr.dragX || 0);
            ptr.dragX = 0;
            ptr.springV = 0;
          } else {
            var targetY = ptr.x * 0.55;
            var diff = targetY - root.rotation.y;
            ptr.springV = (ptr.springV || 0) * 0.86 + diff * 0.085;
            root.rotation.y += ptr.springV;
          }

          // 点击弹跳：向上蹦一下再落回
          if (ptr.jumpT > 0) {
            ptr.jumpT -= 16.7;
            var jk = 1 - ptr.jumpT / 700;
            root.position.y += Math.sin(jk * Math.PI) * 0.28;
          }
        } else {
          // ---- 有 morph 的模型（VRM/VRChat）：表情动画 ----
          var lx = ptr.x, ly = ptr.y;
          m('facial_bs.eyeLookOutLeft', Math.max(0, lx) * 0.55);
          m('facial_bs.eyeLookInLeft', Math.max(0, -lx) * 0.55);
          m('facial_bs.eyeLookInRight', Math.max(0, lx) * 0.55);
          m('facial_bs.eyeLookOutRight', Math.max(0, -lx) * 0.55);
          m('facial_bs.eyeLookDownLeft', Math.max(0, ly) * 0.40);
          m('facial_bs.eyeLookDownRight', Math.max(0, ly) * 0.40);
          m('facial_bs.eyeLookUpLeft', Math.max(0, -ly) * 0.35);
          m('facial_bs.eyeLookUpRight', Math.max(0, -ly) * 0.35);

          if (ptr.blinkPhase > 0) {
            ptr.blinkPhase -= 1;
            m('facial_bs.eyeBlinkLeft', ptr.blinkPhase > 1 ? 1 : 0);
            m('facial_bs.eyeBlinkRight', ptr.blinkPhase > 1 ? 1 : 0);
          } else if (now > ptr.blinkT) {
            ptr.blinkT = now + 2600 + Math.random() * 3000;
            ptr.blinkPhase = 7;
          }

          if (ptr.pokeT > 0) {
            ptr.pokeT -= 16.7;
            var p = ptr.pokeT > 0 ? 1 : 0;
            m('facial_bs.eyeWideLeft', p * 0.9); m('facial_bs.eyeWideRight', p * 0.9);
            m('facial_bs.jawOpen', p * 0.28);
            m('facial_bs.browSurpriseLeft', p * 0.7); m('facial_bs.browSurpriseRight', p * 0.7);
          } else {
            var target = ptr.hover ? 0.48 : 0.26;
            var i = morph['facial_bs.mouthSmileLeft'];
            var cur = (i !== undefined && face) ? face.morphTargetInfluences[i] : 0;
            m('facial_bs.mouthSmileLeft', cur + (target - cur) * 0.08);
            m('facial_bs.mouthSmileRight', cur + (target - cur) * 0.08);
            var squint = 0.05 + Math.sin(t * 1.25) * 0.05;
            m('facial_bs.eyeSquintLeft', squint);
            m('facial_bs.eyeSquintRight', squint);
          }
        }
      }

      // ---- 环绕光点：缓慢公转 + 亮度脉动 ----
      if (window.__sparkles) {
        // 生成中光点转得更快；深夜打盹时几乎静止
        var spinRate = ptr.night ? 0.0006 : (ptr.generating ? 0.010 : 0.0018);
        window.__sparkles.rotation.y += spinRate;
        window.__sparkles.rotation.x = Math.sin(t * 0.23) * 0.10;
        var baseOp = (ptr.night || ptr.drowsy) ? 0.18 : (ptr.generating ? 0.72 : 0.52);
        window.__sparkles.material.opacity = baseOp + Math.sin(t * 1.15) * (ptr.night ? 0.06 : 0.22);
      }

      // ---- 爱心上飘、渐隐 ----
      if (window.__hearts && window.__hearts.length) {
        for (var hi = window.__hearts.length - 1; hi >= 0; hi--) {
          var h = window.__hearts[hi];
          h.t += 16.7;
          h.sp.position.y += h.vy;
          h.sp.position.x += h.vx;
          h.sp.material.opacity = Math.max(0, 0.95 - h.t / 1400);
          var hs = 0.10 + (h.t / 1400) * 0.10;
          h.sp.scale.set(hs, hs, hs);
          if (h.t > 1400) {
            scene.remove(h.sp);
            window.__hearts.splice(hi, 1);
          }
        }
      }

      // 轮廓光呼吸：让高光有生命感
      if (window.__rim) window.__rim.intensity = 0.82 + Math.sin(t * 1.3) * 0.16;

      renderer.render(scene, cam);
      st.frames++;
      loop();
    });
  }

  // 生成音效：合成一个清脆的"叮"，不需要外部音频文件
  window.__ding = function () {
    try {
      var ac = new (window.AudioContext || window.webkitAudioContext)();
      var o = ac.createOscillator(), g = ac.createGain();
      o.connect(g); g.connect(ac.destination);
      o.type = 'sine';
      o.frequency.value = 880;
      g.gain.setValueAtTime(0.0001, ac.currentTime);
      g.gain.exponentialRampToValueAtTime(0.12, ac.currentTime + 0.01);
      g.gain.exponentialRampToValueAtTime(0.0001, ac.currentTime + 0.5);
      o.start();
      o.stop(ac.currentTime + 0.55);
    } catch (e) {}
  };

  // 时间感知：每 30 秒查一次，深夜切换"打盹"状态
  setInterval(function () {
    try {
      var h = new Date().getHours();
      ptr.night = (h >= 23 || h < 6);
    } catch (e) {}
  }, 30000);

  window.addEventListener('message', function (e) {
    var d = e.data || {};
    if (d.t === 'pointer') { ptr.tx = d.x || 0; ptr.ty = d.y || 0; }
    else if (d.t === 'poke') {
      ptr.pokeT = 900;
      ptr.jumpT = 700;    // 同时蹦一下
      // 连击检测：1 秒内点 5 次 → 晕头转向
      ptr.clicks.push(Date.now());
      ptr.clicks = ptr.clicks.filter(function (t) { return Date.now() - t < 1000 });
      if (ptr.clicks.length >= 5) {
        ptr.dizzy = 2400;
        ptr.clicks = [];
      }
      try { if (window.__spawnHearts) window.__spawnHearts(5) } catch (e2) {}
      try { parent.postMessage({ t: 'mascot3d-poked' }, '*') } catch (e2) {}
    }
    else if (d.t === 'hover') {
      ptr.hover = !!d.on;
      if (!d.on) { ptr.tx = 0; ptr.ty = 0; }
      // 鼠标移上来有概率飘一颗小惊喜
      if (d.on && Math.random() < 0.32) {
        try { if (window.__spawnHearts) window.__spawnHearts(1) } catch (e2) {}
      }
    }
    else if (d.t === 'accent' && d.color) {
      try {
        document.getElementById('glow').style.setProperty('--accent', d.color);
        document.documentElement.style.setProperty('--accent', d.color);
      } catch (e2) {}
    }
    else if (d.t === 'drag') {
      ptr.dragging = !!d.on;
      if (!d.on) ptr.dragX = 0;
    }
    else if (d.t === 'dragX') {
      ptr.dragX += (d.dx || 0);
    }
    else if (d.t === 'jump') {
      ptr.jumpT = 700;
    }
    else if (d.t === 'drowsy') {
      // 失焦 = 窗口不在前台，她打瞌睡
      ptr.drowsy = !!d.on;
    }
    else if (d.t === 'react') {
      // 对话反应：ask=歪头想，praise=开心转圈，error=低头
      ptr.react = d.kind || null;
      ptr.reactT = 2200;
      if (d.kind === 'praise') {
        ptr.jumpT = 700;
        try { if (window.__spawnHearts) window.__spawnHearts(4) } catch (e2) {}
        try { window.__ding() } catch (e2) {}
      }
    }
    else if (d.t === 'genStart') {
      // 开始生成：她像"认真听/想"，粒子加速
      ptr.generating = true;
    }
    else if (d.t === 'genEnd') {
      // 生成完成：蹦一下 + 飘爱心
      ptr.generating = false;
      ptr.jumpT = 700;
      try { if (window.__spawnHearts) window.__spawnHearts(3) } catch (e2) {}
      try { window.__ding() } catch (e2) {}
    }
  });
})();
