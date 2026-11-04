/* ==========================================================================
   ZENITH-X · v16 · 2D 骨骼吉祥物「人格层」
   v14 那套记忆 / 时段问候 / 聊天升温 / 内容感知 / 打盹 / 久坐提醒原本整块
   写在 3D iframe 模块里，3D 一隐藏就被 boot 第一行 return 一起关掉了。
   这里把它请回来，全部落到 zxskelapi 的情绪与动作上，不再依赖任何 iframe。
   与 3D 互斥：localStorage zx_m3d='on' 时本层不启动，避免两套气泡抢话。
   ========================================================================== */
(function () {
  'use strict';
  var doc = document;
  try { if (localStorage.getItem('zx_m3d') === 'on') return } catch (e) {}

  var bubbleT = null, lastSay = 0, msgCount = 0, wasFocused = false;

  function $(s) { return doc.querySelector(s) }
  function sk() { return window.zxskelapi }
  function act(kind) { try { var s = sk(); if (s) s.react(kind) } catch (e) {} }

  function say(text, ms) {
    try {
      var b = $('#zxMascotBubble');
      if (!b) return;
      // 老 v9 模块也用这个气泡讲戳戳台词，短句留一点间隔别抢话
      var n = Date.now();
      if (text.length < 14 && n - lastSay < 1200) return;
      lastSay = n;
      b.classList.remove('below');
      b.textContent = text;
      b.classList.add('show');
      /* 角色贴在欢迎页右缘，气泡默认往右展开很容易飞出视口：
         复用老 v9 模块的 below 翻转，把它挪到角色下方。 */
      try {
        var r = b.getBoundingClientRect();
        if (r.right > window.innerWidth - 8 || r.top < 8) b.classList.add('below');
      } catch (e2) {}
      clearTimeout(bubbleT);
      bubbleT = setTimeout(function () {
        b.classList.remove('show');
        b.classList.remove('below');
      }, ms || 3200);
    } catch (e) {}
  }

  /* ---- 记忆感：她记得见过你、记得今天第几次来 ---- */
  function greet() {
    try {
      var today = new Date().toDateString();
      var last = localStorage.getItem('zx2d_lastday');
      var days = parseInt(localStorage.getItem('zx2d_days') || '0', 10);
      var msgs = parseInt(localStorage.getItem('zx2d_msgs') || '0', 10);
      if (last === today) return;
      localStorage.setItem('zx2d_lastday', today);
      days += 1;
      localStorage.setItem('zx2d_days', String(days));
      var h = new Date().getHours(), text;
      if (days <= 1) text = '你好呀！我是 ZENITH 的小助手，可以戳我玩哦～';
      else if (days <= 3) text = '又见面啦～今天想聊点什么？';
      else if (h < 6) text = '夜深了……早点休息哦';
      else if (h < 11) text = '早上好！今天也一起加油～';
      else if (h < 14) text = '中午好～';
      else if (h < 18) text = '下午好！';
      else text = '晚上好～今天过得怎么样？';
      if (msgs > 30) text = text.replace('小助手', '老朋友');
      setTimeout(function () { say(text, 4200); act('greet') }, 1600);
    } catch (e) {}
  }

  function warm() {
    try {
      msgCount = parseInt(localStorage.getItem('zx2d_msgs') || '0', 10) + 1;
      localStorage.setItem('zx2d_msgs', String(msgCount));
      if (msgCount === 5) { say('和你聊天真开心！', 3000); act('praise') }
      else if (msgCount === 20) say('今天想多聊一会儿吗？', 3000);
      else if (msgCount === 50) { say('我们已经是老朋友啦～', 3200); act('praise') }
    } catch (e) {}
  }

  /* ---- 生成中她认真听；长文写完会夸一句 ----
     v14 幻想的 showTypingIndicator / hideTypingIndicator 全项目都没有定义，
     页面里唯一真实的忙碌信号是老 v9 模块给容器加的 .working。 */
  var wasBusy = false;
  setInterval(function () {
    var box = $('#zxMascot');
    if (!box) return;
    var busy = box.classList.contains('working');
    if (busy === wasBusy) return;
    wasBusy = busy;
    if (busy) { act('genStart'); return; }
    act('genEnd');
    try {
      var s = window.curSession && window.curSession();
      var ms = (s && s.messages) || [];
      var last = ms[ms.length - 1];
      if (last && last.role === 'ai' && last.content && last.content.length > 1500) {
        setTimeout(function () { say('写得好长！辛苦啦～', 3200); act('praise') }, 900);
      }
    } catch (e2) {}
  }, 500);

  /* ---- 新建会话：真实入口是 .new-chat-btn / Ctrl+N → createNewSession()。
     初始化时它也会被自动调用，所以只认明确的用户动作，别一开屏就喊"新的开始"。 ---- */
  function onNewChat() {
    setTimeout(function () { say('新的开始！', 2400); act('greet') }, 500);
  }
  doc.addEventListener('click', function (e) {
    var t = e.target;
    if (t && t.closest && t.closest('.new-chat-btn')) onNewChat();
  }, true);
  doc.addEventListener('keydown', function (e) {
    if (e.ctrlKey && String(e.key).toLowerCase() === 'n') onNewChat();
  }, true);

  /* ---- 对话内容感知：问句 / 夸奖 / 报错 ---- */
  var origSend = window.sendMessage;
  if (typeof origSend === 'function' && !origSend.__zx2dReact) {
    var w2 = function () {
      var text = '';
      /* 没有 window.currentInput 这个东西：真实输入源是 #userInput，
         或者 sendMessage('文本') 的第一个参数（重试/内部调用会走这条）。 */
      try {
        if (typeof arguments[0] === 'string' && arguments[0]) text = arguments[0];
        else { var inp = doc.getElementById('userInput'); text = inp ? inp.value : ''; }
      } catch (e) {}
      var r = origSend.apply(this, arguments);
      try {
        if (text) {
          if (/[？?]\s*$/.test(text)) act('ask');
          else if (/(好棒|厉害|谢谢|爱你|喜欢|太棒|真棒|赞|不错|牛|棒)/.test(text)) {
            act('praise');
            if (Math.random() < 0.35) say('嘿嘿，被你夸得有点不好意思～', 2600);
          } else if (/(错误|失败|出错|报错|不行)/.test(text)) {
            act('error');
            if (Math.random() < 0.4) say('别急，我们一起看看～', 2600);
          }
        }
        warm();
      } catch (e) {}
      return r;
    };
    w2.__zx2dReact = true;
    window.sendMessage = w2;
  }

  /* ---- 失焦打盹 / 回来惊醒（headless 从未 focus 过就别误判成打盹） ---- */
  window.addEventListener('blur', function () {
    if (!wasFocused) return;
    try { var s = sk(); if (s) s.mood('drowsy') } catch (e) {}
  });
  window.addEventListener('focus', function () {
    wasFocused = true;
    try { var s = sk(); if (s) { s.mood('idle'); s.react('wake') } } catch (e) {}
  });

  /* ---- 陪你一小时，提醒起来动一动 ---- */
  setTimeout(function () { say('已经陪你一小时啦，起来活动一下吧～', 5000) }, 60 * 60 * 1000);

  setTimeout(greet, 2200);

  window.zxpersonaapi = {
    ready: true,
    say: say,
    greet: greet,
    calls: function () { return { msgs: msgCount } }
  };
})();
