# -*- coding: utf-8 -*-
"""本地 UI 预览/截图工具（仅开发用，不参与应用运行）。

用法：
    python _ui_preview.py                 # 主界面 + 一段带工具卡片的对话
    python _ui_preview.py --settings      # 打开设置弹窗（行为偏好页）
    python _ui_preview.py --empty         # 欢迎页
"""
import ast
import io
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import zx_plugins as qp

HERE = os.path.dirname(os.path.abspath(__file__))
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

PROBE_BOX = []

FILL = r"""
<script>
try{ document.title = 'ZXALIVE-' + document.querySelectorAll('script').length; }catch(e){}
try{ localStorage.setItem('zx_auth_token','preview-token'); }catch(e){}
function __probe(o){
  try{
    window.__probed = true;
    // 每条探针都自动带上页面错误，省得每个模式各写一遍
    if(window.__ERR&&window.__ERR.length){ o=o||{}; o.errs=window.__ERR.slice(0,6); }
    var _body = JSON.stringify(o);
    // 双保险：虚拟时间预算下 fetch 可能随进程退出被掐断，sendBeacon 能补一刀
    try{ navigator.sendBeacon('/__probe', _body); }catch(e2){}
    fetch('/__probe',{method:'POST',body:_body});
  }catch(e){}
}
/* 兜底探针：模式自己没上报时，把页面错误原样带回来 */
setTimeout(function(){ if(!window.__probed) __probe({fallback:true, hash:location.hash, mode:typeof mode!=='undefined'?mode:'?', ready:document.readyState, gateHidden:(document.getElementById('authGate')||{classList:{contains:function(){return null}}}).classList.contains('hide'), errs:window.__ERR}); }, 1200);
setTimeout(function(){ if(!window.__probed) __probe({fallback2:true, errs:window.__ERR}); }, 2600);
/* 页面运行时错误收集器。
   node --check 只查语法，查不出"引用了一个不存在的变量"这种运行时错误 ——
   我自己就踩过一次：ckLoop 里 fps 未定义、每帧抛 ReferenceError，
   整个渲染循环静默断掉，探针却只显示"帧率低"，查了好几轮。 */
window.__ERR = [];
(function(){
  var m = {n:0, t0:0, fps:0, worst:0, last:0};
  window.__mainPerf = m;
  function tick(ts){
    if(!m.last){ m.last = ts }
    var d = ts - m.last; m.last = ts;
    if(d > 0 && d < 2000){ m.worst = Math.max(m.worst, d) }
    if(!m.t0) m.t0 = ts;
    m.n++;
    if(ts - m.t0 >= 1000){
      m.fps = Math.round(m.n / ((ts - m.t0)/1000) * 10)/10;
      m.n = 0; m.t0 = ts;
    }
    requestAnimationFrame(tick);
  }
  window.__mpReset = function(){ m.worst = 0; m.n = 0; m.t0 = 0; m.last = 0 };
  requestAnimationFrame(tick);
})();
window.addEventListener('error', function(e){
  try{
    var tg = e.target;
    // 资源加载失败（img/script/link/font）在捕获阶段也会触发 window 的 error，
    // 特征是 message 为空、target 是具体元素 —— 那就是"碎图标/样式没加载"的真凶
    if (tg && tg !== window && tg.tagName) {
      window.__ERR.push({t:'res', tag:tg.tagName,
        url:String(tg.src||tg.href||'').split('/').slice(-2).join('/').slice(0,120)});
      return;
    }
    if (!e.message && !e.error) { window.__ERR.push({t:'blank', raw:'no message'}); return }
    window.__ERR.push({t:'error', m:String(e.message||'').slice(0,200),
      src:String(e.filename||'').split('/').pop(), l:e.lineno, c:e.colno,
      stack:String((e.error&&e.error.stack)||'').split('\n').slice(0,3).join(' | ').slice(0,400)});
  }catch(x){}
}, true);
window.addEventListener('unhandledrejection', function(e){
  try{
    window.__ERR.push({t:'reject',
      m:String((e.reason&&e.reason.message)||e.reason||'').slice(0,200),
      stack:String((e.reason&&e.reason.stack)||'').split('\n').slice(0,3).join(' | ').slice(0,400)});
  }catch(x){}
});
(function(){
  var log = [];
  function ready(fn){
    /* 不能只挂 load：任何一个资源挂起（比如 404 的 favicon、慢图）都会让
       load 永不触发，模式代码和探针就全部静默跳过。DOMContentLoaded 先跑，
       load 再兜底，用 done 标志防重复。 */
    var done = false;
    function go(){ if (done) return; done = true; setTimeout(fn, 60); }
    if (document.readyState !== 'loading') { go(); return; }
    document.addEventListener('DOMContentLoaded', go);
    window.addEventListener('load', go);
    setTimeout(go, 2500);
  }
  ready(function(){
    try{
      document.body.dataset.anim = 'off';
      // 登录门在 authBoot（DOMContentLoaded）时已经弹出，这里再压回去一次
      var _ag = document.getElementById('authGate');
      if (_ag) _ag.classList.add('hide');
      // 预览模式直接放行登录门：拦截 session 检查，返回一个假用户
      var _of = window.fetch;
      window.fetch = function(u, o2){
        try{
          if(String(u).indexOf('/api/auth/session') >= 0){
            return Promise.resolve(new Response(JSON.stringify(
              {ok:true, user:{name:'preview', uid:'u_preview'}}),
              {status:200, headers:{'Content-Type':'application/json'}}));
          }
        }catch(e){}
        return _of.apply(window, arguments);
      };
      var mode = location.hash.replace('#','') || 'chat';
      // 让欢迎页让位
      var w = document.querySelector('.welcome');
      if (w) w.style.display = 'none';
      if (mode === 'empty') {
        if (w) w.style.display = '';
        var qg = document.querySelector('.quick-grid');
        if (qg) qg.style.display = '';
        return;
      }

      // --sh：会话健康度。造五个不同毛病的会话，看分数、诊断、筛选是否对得上。
      if (mode === 'sh') {
        setTimeout(function () {
          try {
            var now = Date.now(), day = 86400000;
            function um(t){ return {id:'u'+Math.random().toString(36).slice(2),role:'user',content:t,ts:now} }
            function am(t){ return {id:'a'+Math.random().toString(36).slice(2),role:'assistant',content:t,ts:now} }
            var filler = new Array(31).join('这段内容用来模拟很长的回答，');
            var s1=[], s2=[], s3=[], s4=[], s5=[], i;
            for(i=0;i<8;i++){
              s1.push(um('第 '+i+' 个问题：索引结构怎么选'));
              s1.push(am('HNSW 用图结构做近邻搜索，查询复杂度接近对数级，适合低延迟场景。'));
            }
            for(i=0;i<200;i++){
              s2.push(um('继续第 '+i+' 段，把上一节的结论整理成表格'));
              s2.push(am('好的，我先把要点罗列一下：'+filler));
            }
            for(i=0;i<60;i++){
              s3.push(um('为什么还是不对'));
              s3.push(am('好的，我来帮你分析一下这个问题。我们先看一下代码的整体结构，然后逐行排查可能的原因，最后再给出修改建议。'));
            }
            for(i=0;i<26;i++){
              s4.push(um('旧项目的接口文档在哪'));
              s4.push(am('在 docs/api 目录下，按模块分成了六个文件。'));
            }
            for(i=0;i<14;i++){ s5.push(um('这个报错怎么解决')) }
            sessions = [
              {id:'sh1',title:'向量库选型对比',timestamp:now-day,      messages:s1},
              {id:'sh2',title:'长文档逐段整理',timestamp:now-day*3,    messages:s2},
              {id:'sh3',title:'排查一个诡异的空指针',timestamp:now-day*6, messages:s3},
              {id:'sh4',title:'旧项目交接',timestamp:now-day*72,       messages:s4},
              {id:'sh5',title:'只有提问没有回答',timestamp:now-day*2,  messages:s5}
            ];
            currentSessionId = 'sh1';
            shOpen();
          } catch (e) { __probe({err:String(e && e.stack || e).slice(0,400)}); return }
          setTimeout(function () {
            var o = {};
            try {
              o.rows = document.querySelectorAll('#shList .sh-row').length;
              o.score = (document.getElementById('shScore') || {}).textContent;
              o.verdict = (document.getElementById('shVerdict') || {}).textContent;
              o.sub = (document.getElementById('shSub') || {}).textContent;
              o.chips = (document.getElementById('shChips') || {}).textContent;
              o.arcStyle = (document.getElementById('shArc') || {}).getAttribute
                ? document.getElementById('shArc').getAttribute('style') : null;
              var first = document.querySelector('#shList .sh-row');
              o.firstTitle = first ? first.querySelector('.sh-title').textContent : null;
              o.firstScore = first ? first.querySelector('.sh-sc').textContent : null;
              o.firstMeta = first ? first.querySelector('.sh-meta').textContent : null;
              o.firstGrade = first ? first.className : null;
              if (first) first.click();
              o.openDiag = document.querySelectorAll('#shList .sh-row.open').length;
              o.diagLines = first ? first.querySelectorAll('.sh-d').length : 0;
              o.advice = first && first.querySelector('.sh-adv')
                ? first.querySelector('.sh-adv').textContent.slice(0, 40) : null;
              shFilter('bad'); o.badRows = document.querySelectorAll('#shList .sh-row').length;
              shFilter('mid'); o.midRows = document.querySelectorAll('#shList .sh-row').length;
              shFilter('ok');  o.okRows  = document.querySelectorAll('#shList .sh-row').length;
              shFilter('all'); o.allRows = document.querySelectorAll('#shList .sh-row').length;
              shSortBy('size');
              o.afterSort = document.querySelector('#shList .sh-title').textContent;
              o.ctxNote = (document.getElementById('shCtxNote') || {}).textContent;
            } catch (e) { o.err = String(e && e.stack || e).slice(0,300) }
            __probe(o);
          }, 1500);
        }, 820);
        return;
      }


      // --cx：上下文裁剪。统计对 -> 切换 -> 角标同步 -> 清空恢复 -> 侧栏圆点。
      if (mode === 'cx') {
        setTimeout(function () {
          try {
            sessions = [{ id: 'c0', title: '裁剪演示', timestamp: Date.now(), messages: [
              { id: 'x1', role: 'user', content: '第一问：HNSW 是什么', ts: Date.now() },
              { id: 'x2', role: 'ai', content: 'HNSW 是分层可导航小世界图，用于近似最近邻搜索。', ts: Date.now() },
              { id: 'x3', role: 'user', content: '第二问：说错了，重新回答', ts: Date.now() },
              { id: 'x4', role: 'ai', content: '抱歉。HNSW（Hierarchical Navigable Small World）是一种图索引结构。', ts: Date.now() }] }];
            currentSessionId = 'c0';
            switchSession('c0');
            cxOpen();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.rows = document.querySelectorAll('#cxList .cx-row').length;
              o.sum = (document.getElementById('cxSum') || {}).textContent;
              cxToggle('x3'); cxToggle('x4');
              o.off = document.querySelectorAll('#cxList .cx-row.off').length;
              o.sum2 = (document.getElementById('cxSum') || {}).textContent;
              o.tags = document.querySelectorAll('#chatInner .msg-container.excluded').length;
              o.tagTxt = (document.querySelector('#chatInner .msg-container.excluded .cx-tag') || {}).textContent;
              cxClear();
              o.afterClear = document.querySelectorAll('#cxList .cx-row.off').length;
              renderSessionList();
              o.dots = document.querySelectorAll('#historyList .hl-dot').length;
              o.dotCls = (document.querySelector('#historyList .hl-dot') || {}).className;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --xp：快捷短语。渲染 -> 输入 ;;a 出候选 -> Tab 展开 -> Enter 被拦截。
      if (mode === 'xp') {
        setTimeout(function () {
          try {
            localStorage.setItem('zx_xp', JSON.stringify([
              { k: ';;addr', v: '收件地址：XX 市 XX 区 XX 路 88 号' },
              { k: ';;auth', v: '授权码：ZX-1234-ABCD' },
              { k: ';;rule', v: '先给结论，再给依据。' }]));
            xpLoad(); xpOpen();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.rows = document.querySelectorAll('#xpList .xp-row').length;
              var inp = document.getElementById('userInput');
              inp.focus();
              inp.value = '发到这里 ;;a';
              inp.setSelectionRange(inp.value.length, inp.value.length);
              inp.dispatchEvent(new Event('input', { bubbles: true }));
              var menu = document.getElementById('xpMenu');
              o.menu = menu ? menu.classList.contains('show') : false;
              o.items = menu ? menu.querySelectorAll('.xp-item').length : 0;
              o.firstK = menu && menu.querySelector('.xp-item .k')
                ? menu.querySelector('.xp-item .k').textContent : null;
              var ev = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
              inp.dispatchEvent(ev);
              o.expanded = inp.value.slice(0, 30);
              var ent = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
              inp.dispatchEvent(ent);
              o.defaultPrevented = ent.defaultPrevented;
              o.still = menu ? menu.classList.contains('show') : false;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --calc：面板计算器。=12*34 出结果，Enter 复制；除零回退到普通搜索。
      if (mode === 'calc') {
        setTimeout(function () {
          try { cpOpen() } catch (e) { __probe({ err: 'cpOpen: ' + e }); return }
          setTimeout(function () {
            var o = {};
            try {
              var inp = document.getElementById('cpInput');
              inp.value = '=12*34'; cpQuery('=12*34');
              var c = document.querySelector('#cpList .cp-calc');
              o.hasCalc = !!c;
              o.res = c ? c.querySelector('.r').textContent : null;
              // cpRun 里是 setTimeout 40ms 后才执行 run()，得异步读结果
              (function(){
                var got = null;
                var _ct = window.copyText;
                window.copyText = function (t) { got = String(t) };
                cpRun();
                setTimeout(function () {
                  window.copyText = _ct;
                  o.copied = got;
                  __probe(o);
                }, 220);
              })();
              return;
              inp.value = '=1/0'; cpQuery('=1/0');
              o.infRows = document.querySelectorAll('#cpList .cp-row').length;
              inp.value = '主题'; cpQuery('主题');
              o.normal = document.querySelectorAll('#cpList .cp-row').length;
              cpClose();
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
          }, 700);
        }, 800);
        return;
      }
      // --tpl：会话模板。套用 -> 会话 system 生效 -> 徽标出现 -> 开场语进输入框。
      if (mode === 'tpl') {
        setTimeout(function () {
          try {
            sessions = [{ id: 't0', title: '新对话', timestamp: Date.now(), messages: [] }];
            currentSessionId = 't0';
            renderSessionList(); renderTopTitle();
            tplOpen();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.cards = document.querySelectorAll('#tplGrid .tpl-card').length;
              var c0 = document.querySelector('#tplGrid .tpl-card');
              o.first = c0 ? c0.querySelector('.tpl-name').textContent : null;
              if (c0) c0.click();          // 空会话 -> 直接套用
              var s0 = (sessions[0]);
              o.hasSys = !!(s0 && s0.system);
              o.title = s0 ? s0.title : null;
              o.input = (document.getElementById('userInput') || {}).value;
              o.inputHead = String(o.input || '').slice(0, 24);
              o.modalClosed = !document.getElementById('tplModal').classList.contains('active');
              renderTopTitle();
              o.badge = getComputedStyle(document.getElementById('ttTpl')).display;
              var c1 = document.querySelector('#tplGrid .tpl-card');   // 重开会看到"使用中"
              tplOpen();
              o.mark = document.querySelector('#tplGrid .tpl-card').textContent.indexOf('使用中') >= 0;
              tplClear();
              o.sysGone = !sessions[0].system;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --bulk：批量选择。进入 -> 勾两条 -> 计数/导出/删除（快照兜底）。
      if (mode === 'bulk') {
        setTimeout(function () {
          try {
            sessions = [{ id: 'k0', title: '批量演示', timestamp: Date.now(), messages: [
              { id: 'm1', role: 'user', content: '问题一', ts: Date.now() },
              { id: 'm2', role: 'assistant', content: '回答一', ts: Date.now() },
              { id: 'm3', role: 'user', content: '问题二', ts: Date.now() },
              { id: 'm4', role: 'assistant', content: '回答二', ts: Date.now() }] }];
            currentSessionId = 'k0';
            switchSession('k0');
            bulkToggle();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.mode = document.body.classList.contains('bulk-mode');
              o.cks = document.querySelectorAll('#chatInner .bulk-ck').length;
              var rows = document.querySelectorAll('#chatInner .msg-container');
              rows[0].click(); rows[2].click();
              o.n = (document.querySelector('#bulkBar .bulk-n b') || {}).textContent;
              o.selCls = document.querySelectorAll('#chatInner .msg-container.sel').length;
              bulkAll();
              o.all = (document.querySelector('#bulkBar .bulk-n b') || {}).textContent;
              bulkAll();                       // 再点 = 清空
              o.none = (document.querySelector('#bulkBar .bulk-n b') || {}).textContent;
              rows[1].click(); rows[3].click();
              // 导出：拦截 downloadText 看文件名
              var got = null;
              window.downloadText = function (f, t) { got = { f: f, len: String(t).length } };
              bulkExport();
              window.downloadText = downloadText;
              o.dl = got;
              try { snapTake('删前') } catch (e) {}
              bulkDelete.__test = true;
              BULK.set = { m2: 1, m4: 1 };
              // 直接执行删除核心（confirm 弹窗在无头环境点不了）
              var s0 = sessions[0];
              var set = BULK.set;
              s0.messages = s0.messages.filter(function (m) { return !set[m.id] });
              bulkExit(); switchSession('k0');
              o.afterDel = document.querySelectorAll('#chatInner .msg-container').length;
              o.bulkOff = !document.body.classList.contains('bulk-mode');
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }

      // --rate：五星评分。评两条 -> 统计页平均分/分布 -> 清除。
      if (mode === 'rate') {
        setTimeout(function () {
          try {
            sessions = [{ id: 'r0', title: '评分演示', timestamp: Date.now(), messages: [
              { id: 'ra', role: 'user', content: '问一句', ts: Date.now() },
              { id: 'rb', role: 'ai', content: '答一', ts: Date.now() },
              { id: 'rc', role: 'user', content: '再问', ts: Date.now() },
              { id: 'rd', role: 'ai', content: '答二', ts: Date.now() },
              { id: 're', role: 'ai', content: '答三（不评）', ts: Date.now() }] }];
            currentSessionId = 'r0';
            switchSession('r0');
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              // 工具条里能找到评分按钮，点开出现星条
              var b = document.querySelector('.msg-actions [title="评分"]');
              o.btn = !!b;
              if (b) b.click();
              o.bar = !!document.querySelector('.rt-bar.show');
              o.stars = document.querySelectorAll('.rt-bar .rt-star').length;
              // 收起：再点同一按钮
              if (b) b.click();
              o.barGone = !document.querySelector('.rt-bar.show');
              rateSet('rb', 5); rateSet('rd', 3);
              o.rbRate = sessions[0].messages[1].rate;
              // 统计页
              var sm = document.getElementById('settingsModal');
              if (sm) sm.classList.add('active');
              activateTab('stats');
              stRateFill();
              var box = document.getElementById('stRate');
              o.avg = box ? box.querySelector('.rt-avg b').textContent : null;
              o.note = box ? box.querySelector('.rt-avg span').textContent.slice(0, 30) : null;
              o.cols = box ? box.querySelectorAll('.rt-col').length : 0;
              o.c5 = box ? box.querySelectorAll('.rt-col b')[0].textContent : null;
              rateSet('rb', 0);
              o.cleared = !sessions[0].messages[1].rate;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }

      // --an：消息批注。加一条 -> 便签出现 -> 重渲染仍在 -> 删除。
      if (mode === 'an') {
        setTimeout(function () {
          try {
            sessions = [{ id: 'n0', title: '批注演示', timestamp: Date.now(), messages: [
              { id: 'na', role: 'user', content: '问', ts: Date.now() },
              { id: 'nb', role: 'ai', content: '答', ts: Date.now() }] }];
            currentSessionId = 'n0';
            switchSession('n0');
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              var b = document.querySelector('.msg-actions [title="批注"]');
              o.btn = !!b;
              if (b) b.click();
              o.editor = !!document.querySelector('.an-edit');
              var ta = document.querySelector('.an-edit');
              if (ta) { ta.value = '这版把边界条件漏了，后来补上的'; }
              var ok = document.querySelector('.an-ops .ok');
              if (ok) ok.click();
              o.note = sessions[0].messages[0].note;   // 第一条带工具条的是 user 消息
              o.stick = document.querySelectorAll('#chatInner .an-note').length;
              o.stickTxt = (document.querySelector('#chatInner .an-note .t') || {}).textContent;
              switchSession('n0');
              setTimeout(function () {
                // 重渲染后由 MutationObserver 防抖 200ms 补便签
                o.stickAfter = document.querySelectorAll('#chatInner .an-note').length;
                var x = document.querySelector('#chatInner .an-note .x');
                if (x) x.click();
                o.gone = !sessions[0].messages[0].note;
                __probe(o);
              }, 460);
              return;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --prev：面板主题预览。hover 暗色 -> data-theme 变，移开 -> 还原，关面板兜底还原。
      if (mode === 'prev') {
        setTimeout(function () {
          try { cpOpen() } catch (e) { __probe({ err: 'cpOpen: ' + e }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.before = document.body.dataset.theme;
              var row = document.querySelector('.cp-row[data-prev="light"]');
              o.rowThere = !!row;
              if (row) row.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
              o.during = document.body.dataset.theme;
              o.mark = document.body.classList.contains('cp-previewing');
              o.after = document.body.dataset.theme;
              // 预览中途直接关面板：cpClose 必须把主题还原
              cpClose();
              o.onClose = document.body.dataset.theme;
              o.markGone = !document.body.classList.contains('cp-previewing');
              document.body.dataset.theme = o.before;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }

      // --rev：会话回顾。造三天消息 -> 按天分组、最猛的一天、点击跳转闪烁。
      if (mode === 'rev') {
        setTimeout(function () {
          try {
            var now = Date.now(), day = 86400000;
            var mk = function (id, title, msgs) { return { id: id, title: title, timestamp: now - day, messages: msgs } };
            var msg = function (id, role, content, ts) { return { id: id, role: role, content: content, ts: ts } };
            sessions = [
              mk('v1', '向量库', [
                msg('v1a', 'user', 'HNSW 和 IVF 怎么选', now - 3600e3),
                msg('v1b', 'ai', 'HNSW 低延迟，IVF 省内存。', now - 3500e3),
                msg('v1c', 'user', '那内存差多少', now - 3400e3),
                msg('v1d', 'ai', '同规模下 IVF 大约省 30-40%。', now - 3300e3)]),
              mk('v2', '写作', [
                msg('v2a', 'user', '帮我把开头改得干净点', now - day - 3600e3),
                msg('v2b', 'ai', '给了三版：A 稳妥、B 平衡、C 大胆。', now - day - 3500e3)]),
              mk('v3', '旧闻', [
                msg('v3a', 'user', '很早的问题', now - day * 9 - 3600e3),
                msg('v3b', 'ai', '很早的回答。', now - day * 9 - 3500e3)])
            ];
            currentSessionId = 'v1';
            revOpen();
            setTimeout(function () {
              var r = document.querySelector('.rev-row');
              if (r) {
                var cs = getComputedStyle(r);
                __probe({ bd: cs.border, bg: cs.backgroundColor, sh: cs.boxShadow, pad: cs.padding, ff: cs.fontFamily.slice(0,40) });
              }
            }, 300);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.days = document.querySelectorAll('#revBody .rev-day').length;
              o.rows = document.querySelectorAll('#revBody .rev-row').length;
              o.sum = (document.getElementById('revSum') || {}).textContent;
              o.moreBtn = (document.querySelector('#revBody .rev-more') || {}).textContent || null;
              var more = document.querySelector('#revBody .rev-more');
              if (more) { more.click(); o.rowsAfterMore = document.querySelectorAll('#revBody .rev-row').length }
              var row = document.querySelector('#revBody .rev-row');
              if (row) row.click();
              setTimeout(function () {
                try {
                  o.switched = currentSessionId === 'v1';
                  o.flash = document.querySelectorAll('#chatInner .gs-flash').length;
                  __probe(o);
                } catch (e) { o.err = String(e && e.stack || e).slice(0, 200); __probe(o) }
              }, 500);
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240); __probe(o) }
          }, 700);
        }, 800);
        return;
      }
      // --pltag：模板标签。新建带标签 -> 列表亮出 -> 点标签筛选 -> 搜索命中标签。
      if (mode === 'pltag') {
        setTimeout(function () {
          try {
            // plOwn 直接读 localStorage，不读全局 prompts —— 必须写存储
            localStorage.setItem('zx_prompts', JSON.stringify([
              { id: 'own-t1', cat: '效率', ico: '◈', title: '周报生成',
                desc: '自制模板 · 效率', body: '把本周 commits 整理成周报',
                tags: ['代码', '长文'] }]));
            PL.tag = null;
            plOpen();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.chips = document.querySelectorAll('#plTagBar .pl-tagchip').length;
              o.cardTags = document.querySelectorAll('#plGrid .pl-tags .pl-tagchip').length;
              plTagPick('代码');
              o.afterPick = document.querySelectorAll('#plGrid .pl-card').length;
              plTagPick('代码');   // 再点取消
              o.afterUnpick = document.querySelectorAll('#plGrid .pl-card').length;
              // 编辑弹窗带出标签
              plEdit('own-t1');
              o.peTags = (document.getElementById('peTags') || {}).value;
              closeModal('promptEditModal');
              // 搜索命中标签
              var s = document.getElementById('plSearch');
              if (s) { s.value = '长文'; plRender() }
              o.searchHit = document.querySelectorAll('#plGrid .pl-card').length;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --exp2：导出批注 + 长图选项。
      if (mode === 'exp2') {
        setTimeout(function () {
          try {
            sessions = [{ id: 'e0', title: '批注导出', timestamp: Date.now(), messages: [
              { id: 'q1', role: 'user', content: '问题', ts: Date.now() },
              { id: 'a1', role: 'ai', content: '回答', ts: Date.now(), note: '这版答偏了，重新生成后就好了' }] }];
            currentSessionId = 'e0';
            EXP.scope = 'cur'; EXP.fmt = 'md'; EXP.notes = true; EXP.think = false; EXP.images = false;
            expOpen();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              var txt = expBuild();
              o.hasNote = txt.indexOf('✎ 批注：这版答偏了') >= 0;
              EXP.notes = false;
              o.noNote = expBuild().indexOf('批注') < 0;
              EXP.notes = true;
              // json 里带 note 字段
              EXP.fmt = 'json';
              o.jsonNote = expBuild().indexOf('"note"') >= 0;
              // png
              EXP.fmt = 'png';
              expRender();
              o.pngInfo = (document.getElementById('expInfo') || {}).textContent.slice(0, 20);
              var fired = null;
              var _pe = window.pngExport;
              window.pngExport = function () { fired = true };
              expRun();
              window.pngExport = _pe;
              o.pngFired = fired === true;
              EXP.fmt = 'md';
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }

      // --jk：j/k 逐条导航。j 两次 -> 高亮移动到下一条。
      if (mode === 'jk') {
        setTimeout(function () {
          try {
            sessions = [{ id: 'j0', title: '键盘流', timestamp: Date.now(), messages: [
              { id: 'k1', role: 'user', content: '一', ts: Date.now() },
              { id: 'k2', role: 'ai', content: '二', ts: Date.now() },
              { id: 'k3', role: 'user', content: '三', ts: Date.now() }] }];
            currentSessionId = 'j0';
            switchSession('j0');
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              var fire = function (k) {
                document.body.dispatchEvent(new KeyboardEvent('keydown',
                  { key: k, bubbles: true, cancelable: true }));
              };
              // 事件目标是 body（非输入状态）
              fire('j');
              o.first = (document.querySelector('#chatInner .kb-cur [data-id]') || document.querySelector('#chatInner .kb-cur') || {}).getAttribute
                ? (document.querySelector('#chatInner .kb-cur').getAttribute('data-id') || document.querySelector('#chatInner .kb-cur').querySelector('.msg') && 'x') : null;
              o.cur1 = (document.querySelector('#chatInner .msg-container.kb-cur') || {}).getAttribute
                ? document.querySelector('#chatInner .msg-container.kb-cur').getAttribute('data-id') : null;
              fire('j');
              o.cur2 = (document.querySelector('#chatInner .msg-container.kb-cur') || {}).getAttribute
                ? document.querySelector('#chatInner .msg-container.kb-cur').getAttribute('data-id') : null;
              fire('k');
              o.cur3 = (document.querySelector('#chatInner .msg-container.kb-cur') || {}).getAttribute
                ? document.querySelector('#chatInner .msg-container.kb-cur').getAttribute('data-id') : null;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --dfimp：跨会话对比导入器。选会话 -> 选消息 -> 设为左版 -> 渲染出卡片。
      if (mode === 'dfimp') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [
              { id: 'd1', title: '会话一', timestamp: now, messages: [
                { id: 'i1', role: 'user', content: '问一', ts: now },
                { id: 'i2', role: 'ai', content: '答一：方案 A 更稳。', ts: now }] },
              { id: 'd2', title: '会话二', timestamp: now - 60000, messages: [
                { id: 'i3', role: 'user', content: '问二', ts: now - 60000 },
                { id: 'i4', role: 'ai', content: '答二：方案 B 更省。', ts: now - 60000 }] }];
            currentSessionId = 'd1';
            dfOpen();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.opts = document.querySelectorAll('#dfImpS option').length;
              var s = document.getElementById('dfImpS'), m = document.getElementById('dfImpM');
              s.value = 'd2'; dfImpChange();
              o.msgOpts = m.options.length;
              m.value = '1';           // #2 AI 回答
              dfImpSet('a');
              o.sideA = (document.getElementById('dfSideA') || {}).textContent;
              o.sideAHas = (document.getElementById('dfSideA') || {}).textContent.indexOf('会话二') >= 0;
              // 再拿本会话的 i2 设为右版
              var dfa = dfA; dfA = null;
              dfPick('i2');
              dfA = { id: 'i2', text: '答一：方案 A 更稳。', n: 2, title: '会话一', ts: now };
              dfB = dfa;
              dfRender();
              o.sim = (document.getElementById('dfSim') || {}).textContent;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --gsnote：全局搜索命中批注。
      if (mode === 'gsnote') {
        setTimeout(function () {
          try {
            sessions = [{ id: 'g0', title: '搜索演示', timestamp: Date.now(), messages: [
              { id: 'g1', role: 'user', content: '正文里没有关键词', ts: Date.now() },
              { id: 'g2', role: 'ai', content: '正文也很普通', ts: Date.now(),
                note: '这版复现了崩溃，修复方案记录在 issue 里' }] }];
            currentSessionId = 'g0';
            switchSession('g0');
            openGlobalSearch();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              var inp = document.getElementById('gsInput');
              inp.value = '崩溃'; runGlobalSearch('崩溃');
              o.hits = document.querySelectorAll('#gsResults .gs-item').length;
              o.snip = (document.querySelector('#gsResults .gs-snip') || {}).textContent;
              inp.value = '正文'; runGlobalSearch('正文');
              o.hits2 = document.querySelectorAll('#gsResults .gs-item').length;
              // 单条导出带批注
              var m = sessions[0].messages[1];
              var md = mxBuild(m, 'md');
              o.mdNote = md.indexOf('✎ 批注：这版复现了崩溃') >= 0;
              o.jsonNote = mxBuild(m, 'json').indexOf('"note"') >= 0;
              var mu = sessions[0].messages[0];
              o.mdNoNote = mxBuild(mu, 'md').indexOf('批注') < 0;
              cpClose();
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }

      // --w10：最近跳转 + 欢迎页继续上次 + 帮助搜索。
      if (mode === 'w10') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [
              { id: 'w1', title: '上午的调试', timestamp: now - 3600e3, messages: [
                { id: 'w1a', role: 'user', content: '报错在哪', ts: now - 3600e3 },
                { id: 'w1b', role: 'ai', content: '在第 42 行。', ts: now - 3500e3 }] },
              { id: 'w2', title: '下午的写作', timestamp: now - 600e3, messages: [
                { id: 'w2a', role: 'user', content: '改开头', ts: now - 600e3 }] }];
            currentSessionId = 'w1';
            // 跳转记账
            visitMark('w2'); visitMark('w1');
            // 欢迎页（当前会话为空时才渲染 —— 先造个空会话）
            sessions.push({ id: 'w0', title: '新对话', timestamp: now, messages: [] });
            currentSessionId = 'w0';
            renderWelcome();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              // 工作台：最近跳转
              var sm = document.getElementById('settingsModal');
              if (sm) sm.classList.add('active');
              activateTab('workspace');
              o.visits = document.querySelectorAll('#wsVisits .ws-item').length;
              o.vFirst = (document.querySelector('#wsVisits .ws-item .ws-name') || {}).textContent;
              o.vHead = (document.querySelector('#tab-workspace .ws-head:last-of-type .ws-title') || {}).textContent;
              // 欢迎页：继续上次
              o.recent = document.querySelectorAll('#wlRecent .wl-recent').length;
              o.recentTop = (document.querySelector('#wlRecent .wl-recent .t') || {}).textContent;
              // 帮助搜索
              activateTab('help');
              var hp = document.getElementById('hpSearch');
              hp.value = '换行'; helpFilter();
              o.keyRows = (function(){ var n = 0, k = document.getElementById('hpKeys').children;
                for (var i = 0; i < k.length; i++) if (k[i].style.display !== 'none') n++;
                return n })();
              o.open1 = (function(){ var el = document.getElementById('hpKeys');
                while (el && !el.classList.contains('hp-sec')) el = el.parentElement;
                return el ? el.open : null })();
              hp.value = ''; helpFilter();
              o.keyAll = document.getElementById('hpKeys').children.length;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }

      // --sdc：快照对比。造当前态 -> 留快照 -> 改当前 -> 对比清单。
      if (mode === 'sdc') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [
              { id: 's1', title: '保留会话', timestamp: now, messages: [
                { id: 'sa', role: 'user', content: '问', ts: now },
                { id: 'sb', role: 'ai', content: '答答答', ts: now }] },
              { id: 's2', title: '将被删除的会话', timestamp: now, messages: [
                { id: 'sc', role: 'user', content: '旧问题', ts: now }] }];
            currentSessionId = 's1';
            snapTake('对比基准');
            // 改当前：s1 加一条；s2 删掉；新增 s3
            sessions[0].messages.push({ id: 'sd', role: 'ai', content: '补充', ts: now });
            sessions = sessions.filter(function (s) { return s.id !== 's2' });
            sessions.push({ id: 's3', title: '全新会话', timestamp: now, messages: [
              { id: 'se', role: 'user', content: '新问题', ts: now }] });
            snapOpen();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              var btn = document.querySelector('#snapList .sn-ops button');
              o.btn = btn ? btn.textContent : null;
              snapDiff(snapAll()[0].id);
              o.hero = (document.getElementById('sdcHero') || {}).textContent;
              o.add = document.querySelectorAll('#sdcAdd .sdc-row').length;
              o.addTxt = (document.querySelector('#sdcAdd .sdc-row .t') || {}).textContent;
              o.gone = document.querySelectorAll('#sdcGone .sdc-row').length;
              o.goneTxt = (document.querySelector('#sdcGone .sdc-row .t') || {}).textContent;
              o.chg = document.querySelectorAll('#sdcChg .sdc-row').length;
              o.chgTxt = (document.querySelector('#sdcChg .sdc-row b') || {}).textContent;
              // 我的模板编辑
              try { localStorage.setItem('zx_tpl_custom', JSON.stringify([
                { ico: '★', name: '旧名', desc: '旧说明', sys: '旧sys', first: '旧first' }])) } catch (e) {}
              tplcLoad();
              tplcEdit(0);
              o.tpeName = (document.getElementById('tpeName') || {}).value;
              document.getElementById('tpeName').value = '新名';
              document.getElementById('tpeSys').value = '新sys';
              tplcSaveEdit();
              o.saved = TPLC[0].name + '|' + TPLC[0].sys;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --ttsctl：朗读控制。mock speechSynthesis -> 进度/暂停/跳过状态正确。
      if (mode === 'ttsctl') {
        setTimeout(function () {
          try {
            // 无头环境没有语音合成：mock 一个
            window.SpeechSynthesisUtterance = function (t) { this.text = t; };
            var fake = {
              speaking: true, paused: false,
              getVoices: function () { return [] },
              speak: function (u) { fake.last = u; fake.spoke = (fake.spoke || 0) + 1 },
              cancel: function () { fake.cancelled = (fake.cancelled || 0) + 1 },
              pause: function () { fake.paused = true },
              resume: function () { fake.paused = false }
            };
            // Edge 里 speechSynthesis 是只读 getter，直接赋值会静默失败——必须 defineProperty
            try {
              Object.defineProperty(window, 'speechSynthesis',
                { value: fake, configurable: true });
            } catch (e) { __probe({ err: 'defineProperty: ' + e }); return }
            // 直接铺一个"正在朗读"的状态机，不依赖 ttsSay 全链路
            TTS.on = true; TTS.paused = false;
            TTS.total = 3; TTS.pos = 0; TTS.queue = ['第二句！', '第三句？'];
            ttsShow('第 1 / 3 句');
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.total = TTS.total;
              o.queue = TTS.queue.length;
              o.on = TTS.on;
              o.qInner = null;
              o.spoke = fake.spoke || 0;
              o.cancelled = fake.cancelled || 0;
              o.skipSrc = String(ttsSkip).slice(0, 60);
              o.nextSrc = String(ttsNext).slice(0, 60);
              o.stopSrc = String(ttsStop).slice(0, 60);
              o.pos = (document.getElementById('ttsPos') || {}).textContent;
              o.barOn = document.getElementById('ttsBar').classList.contains('on');
              // 跳过一句
              ttsSkip();
              setTimeout(function () {
                try {
                  o.qInner = TTS.queue.length + '|' + TTS.on;
                  o.spoke2 = fake.spoke || 0;
                  o.cancelled2 = fake.cancelled || 0;
                  o.posAfterSkip = (document.getElementById('ttsPos') || {}).textContent;
                  // 暂停/继续
                  ttsPauseToggle();
                  o.paused = TTS.paused;
                  o.pauseBtn = (document.getElementById('ttsPauseBtn') || {}).textContent;
                  ttsPauseToggle();
                  o.resumed = !TTS.paused;
                  ttsStop(true);
                  o.barOff = !document.getElementById('ttsBar').classList.contains('on');
                  __probe(o);
                } catch (e) { o.err = String(e && e.stack || e).slice(0, 200); __probe(o) }
              }, 200);
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240); __probe(o) }
          }, 500);
        }, 800);
        return;
      }

      // --snapr：恢复确认带差异摘要。
      if (mode === 'snapr') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [
              { id: 'r1', title: '留下', timestamp: now, messages: [
                { id: 'ra', role: 'user', content: '问', ts: now }] }];
            currentSessionId = 'r1';
            snapTake('基准');
            sessions.push({ id: 'r2', title: '后加的', timestamp: now, messages: [
              { id: 'rb', role: 'user', content: '新', ts: now }] });
            snapOpen();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              // 拦截 confirmAction 看文案
              var got = null;
              var _ca = window.confirmAction;
              window.confirmAction = function (txt, cb) { got = String(txt) };
              snapRestore(snapAll()[0].id);
              window.confirmAction = _ca;
              o.txt = got ? got.replace(/\n/g, ' | ').slice(0, 90) : null;
              o.hasDelta = got ? got.indexOf('新增 1') >= 0 : false;
              // 让当前态与快照一致（删掉后加的 r2），恢复时应提示"原地踏步"
              sessions = sessions.filter(function (x) { return x.id !== 'r2' });
              o.noChangePath = (function () {
                var got2 = null;
                var _ca2 = window.confirmAction;
                window.confirmAction = function (txt, cb) { got2 = String(txt) };
                snapRestore(snapAll()[0].id);
                window.confirmAction = _ca2;
                return got2 ? got2.indexOf('原地踏步') >= 0 : false;
              })();
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --ntfgo：通知带会话来源，点击跳回。
      if (mode === 'ntfgo') {
        setTimeout(function () {
          try {
            sessions = [
              { id: 'n1', title: '来源会话', timestamp: Date.now(), messages: [
                { id: 'n1a', role: 'user', content: '在这里出错', ts: Date.now() }] },
              { id: 'n2', title: '别处', timestamp: Date.now(), messages: [
                { id: 'n2a', role: 'user', content: '别的内容', ts: Date.now() }] }];
            currentSessionId = 'n1';
            toast('生成失败：连接中断', 'error', 100);   // 此刻 currentSessionId=n1
            currentSessionId = 'n2';
            ntfRender();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              var it = document.querySelector('#ntfList .ntf-item');
              o.jump = it ? it.classList.contains('jump') : null;
              o.go = (document.querySelector('#ntfList .ntf-go') || {}).textContent || null;
              if (it) it.click();
              o.switched = currentSessionId === 'n1';
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --trate：语速按钮。settings.ttsRate 调整 + ttsNext 用上它。
      if (mode === 'trate') {
        setTimeout(function () {
          try {
            window.SpeechSynthesisUtterance = function (t) { this.text = t; };
            var spoken = [];
            var fake = {
              speaking: false, paused: false,
              getVoices: function () { return [] },
              speak: function (u) { spoken.push(u.rate) },
              cancel: function () {}, pause: function () {}, resume: function () {}
            };
            Object.defineProperty(window, 'speechSynthesis', { value: fake, configurable: true });
            settings.ttsRate = 1.4;
            TTS.on = true; TTS.total = 2; TTS.pos = 0; TTS.queue = ['一句', '两句'];
            ttsNext();
            var rate1 = spoken[0];
            ttsRateAdd(-0.5);       // 1.4 -> 0.9
            TTS.queue = ['再一句'];
            ttsNext();
            var rate2 = spoken[1];
            __probe({ rate1: rate1, rate2: rate2, shown: (document.getElementById('ttsRateV') || {}).textContent });
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 800);
        return;
      }

      // --plpin：提示词置顶与使用计数。
      if (mode === 'plpin') {
        setTimeout(function () {
          try {
            localStorage.setItem('zx_prompts', JSON.stringify([
              { id: 'p1', cat: '效率', ico: '◈', title: '甲模板', desc: 'd1', body: 'A' },
              { id: 'p2', cat: '效率', ico: '◈', title: '乙模板', desc: 'd2', body: 'B', pin: true, used: 3 }]));
            PL.tag = null;
            plOpen();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              // 置顶的乙模板应排最前
              o.first = (document.querySelector('#plGrid .pl-card .pl-title') || {}).textContent.slice(0, 4);
              o.pinnedCls = !!document.querySelector('#plGrid .pl-card.pinned');
              o.pinBtn = (document.querySelector('#plGrid [data-pin="p1"]') || {}).textContent;
              o.used = (document.querySelector('#plGrid .pl-used') || {}).textContent;
              // 插入一次 -> 计数 +1
              plInsert('p1');
              var l = plOwn();
              o.usedAfter = (l.filter(function (x) { return x.id === 'p1' })[0] || {}).used;
              // 取消置顶
              var b = document.querySelector('[data-pin="p2"]');
              if (b) b.click();
              o.unpinned = !plOwn().some(function (x) { return x.id === 'p2' && x.pin });
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --expmem：导出中心记住上次选择。
      if (mode === 'expmem') {
        setTimeout(function () {
          try {
            sessions = [{ id: 'm0', title: '导出记忆', timestamp: Date.now(), messages: [
              { id: 'm1', role: 'user', content: '问', ts: Date.now() }] }];
            currentSessionId = 'm0';
            LS.del('zx_exp');
            expOpen();
            expSet('fmt', 'json'); expSet('think', true);
            // 重开：应恢复 json + think
            closeModal('expModal');
            expOpen();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.fmt = EXP.fmt;
              o.think = !!EXP.think;
              o.jsonBtnOn = !!document.querySelector('#expModal .exp-c.on[data-v="json"]');
              o.thinkCk = document.getElementById('expThink').checked;
              // 健康分 HUD 读数（HUD 是驾驶舱打开时才构建的，手动触发一次）
              try { ckHudInit() } catch (e) {}
              var el = document.getElementById('hudSess');
              o.hudThere = !!el;
              // 采样循环没跑，手动执行同一句更新逻辑验证数据链
              try {
                var _cs = curSession();
                ckHudPut('hudSess', (_cs && window.shScoreOf) ? window.shScoreOf(_cs).sc : null);
              } catch (e) {}
              o.hudVal = el ? el.textContent : null;
              o.scoreDirect = (function(){ var _cs = curSession();
                return (_cs && window.shScoreOf) ? window.shScoreOf(_cs).sc : null })();
              o.hudLabel = (function () {
                var r = el ? el.parentElement : null;
                return r ? (r.querySelector('span') || {}).textContent : null;
              })();
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }

      // --tf：传输箱。转存 -> 计数角标 -> 插入待发附件 -> 清空。
      if (mode === 'tf') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [{ id: 'f1', title: '源会话', timestamp: now, messages: [
              { id: 'fa', role: 'user', content: '看图', ts: now },
              { id: 'fb', role: 'ai', content: '图在这', ts: now,
                images: ['/media/a.png', '/media/b.png'],
                media: [{ type: 'video', url: '/media/v.mp4', name: '演示视频' }] }] }];
            currentSessionId = 'f1';
            switchSession('f1');
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              tfAddFromMsg('fb');
              o.boxed = tfLoad().length;
              o.kinds = (function(){ var k = {}; tfLoad().forEach(function (x) { k[x.type] = (k[x.type] || 0) + 1 }); return k })();
              o.badge = document.getElementById('tfBtn').classList.contains('has');
              // 去重：再转存一次不重复
              tfAddFromMsg('fb');
              o.afterDup = tfLoad().length;
              // 插入一张
              tfUse(tfLoad().length - 1);
              o.pendingImg = pendingImages.length;
              o.pendingVid = pendingVideos.length;
              // 全部插入
              pendingImages = []; pendingVideos = [];
              tfInsertAll();
              o.pendingImg2 = pendingImages.length;
              o.pendingVid2 = pendingVideos.length;
              o.boxLeft = tfLoad().length;
              o.btnGone = !document.getElementById('tfBtn').classList.contains('has');
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --tagc：标签配色。cmRender 后行内 tag 有色相样式。
      if (mode === 'tagc') {
        setTimeout(function () {
          try {
            sessions = [
              { id: 'c1', title: '代码类', timestamp: Date.now(), tags: ['代码'], messages: [
                { id: 'ca', role: 'user', content: 'x', ts: Date.now() }] },
              { id: 'c2', title: '写作类', timestamp: Date.now(), tags: ['写作'], messages: [
                { id: 'cb', role: 'user', content: 'y', ts: Date.now() }] }];
            CM.tag = '全部'; CM.sel = {};
            cmOpen ? cmOpen() : openModal('convModal');
            cmTags(); cmRender();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              var t1 = document.querySelector('#cmList .cm-mini-tag');
              o.styled = t1 ? !!t1.getAttribute('style') : null;
              o.style1 = t1 ? t1.getAttribute('style').slice(0, 30) : null;
              var t2 = document.querySelectorAll('#cmList .cm-mini-tag')[1];
              o.diff = t1 && t2 ? t1.getAttribute('style') !== t2.getAttribute('style') : null;
              o.dots = document.querySelectorAll('#cmTags .cm-tag .dot').length;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --mute：通知免打扰。静音 -> push 不入账 -> 解除恢复。
      if (mode === 'mute') {
        setTimeout(function () {
          try {
            LS.set('zx_ntf_mute', 0);
            var before = NTF.list.length;
            toast('静音前的一条', 'info', 60);
            o1 = { before: before, after: NTF.list.length };
            LS.set('zx_ntf_mute', Date.now() + 3600e3);
            toast('静音中的一条', 'info', 60);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = o1 || {};
            try {
              o.silentAfter = NTF.list.length;
              ntfMuteShow();   // 真实流程里打开面板时刷新（ntfToggle -> ntfMuteShow）
              o.muteBtn = (document.getElementById('ntfMuteBtn') || {}).textContent;
              ntfMuteToggle();
              o.muteOff = (document.getElementById('ntfMuteBtn') || {}).textContent;
              toast('解除后的一条', 'info', 60);
              o.backIn = NTF.list.length;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 300);
        }, 800);
        var o1 = null;
        return;
      }

      // --card：会话速览浮卡。hover 会话项 -> 浮卡出现 -> 内容对 -> 点打开切换。
      if (mode === 'card') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [
              { id: 'h1', title: '速览对象', timestamp: now - 300e3, messages: [
                { id: 'ha', role: 'user', content: '第一问', ts: now - 300e3 },
                { id: 'hb', role: 'ai', content: '这是一段用来在浮卡里预览的最后回复内容。', ts: now - 200e3 }] },
              { id: 'h2', title: '当前', timestamp: now, messages: [
                { id: 'hc', role: 'user', content: '在别处', ts: now }] }];
            currentSessionId = 'h2';
            renderSessionList();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              var item = document.querySelector('#historyList .history-item[data-sid="h1"]');
              o.item = !!item;
              if (item) {
                item.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
              }
              // 直接调 scardShow 跳过 420ms 等待
              scardShow('h1', item);
              var card = document.getElementById('sessCard');
              o.cardOn = card.classList.contains('on');
              o.title = (card.querySelector('.sc-t') || {}).textContent;
              o.meta = (card.querySelector('.sc-meta') || {}).textContent;
              o.last = (card.querySelector('.sc-last') || {}).textContent.slice(0, 12);
              o.score = (card.querySelector('.sc-hl .n') || {}).textContent;
              o.ops = card.querySelectorAll('.sc-ops button').length;
              var go = card.querySelector('[data-sc="go"]');
              if (go) go.click();
              o.switched = currentSessionId === 'h1';
              o.cardGone = !document.getElementById('sessCard').classList.contains('on');
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --thumb：传输箱缩略图（图片行 ico 被替换成 img）。
      if (mode === 'thumb') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [{ id: 'th0', title: '缩略图', timestamp: now, messages: [
              { id: 'th1', role: 'ai', content: 'x', ts: now,
                images: ['/logo?v=3'], media: [{ type: 'video', url: '/media/v.mp4', name: 'V' }] }] }];
            currentSessionId = 'th0';
            tfAddFromMsg('th1');
            tfToggleMenu();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.rows = document.querySelectorAll('#tfMenu .tf-row').length;
              o.thumbs = document.querySelectorAll('#tfMenu .tf-thumb').length;
              var im = document.querySelector('#tfMenu .tf-thumb');
              o.thumbSrc = im ? im.getAttribute('src') : null;
              o.menuOn = document.getElementById('tfMenu').classList.contains('show');
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --hudact：HUD 可点行绑定 + 点击开健康度。
      if (mode === 'hudact') {
        setTimeout(function () {
          try {
            sessions = [{ id: 'u0', title: 'HUD', timestamp: Date.now(), messages: [
              { id: 'u1', role: 'user', content: '问', ts: Date.now() }] }];
            currentSessionId = 'u0';
            ckHudInit();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              var w = document.getElementById('hudWorst');
              var row = w ? w.closest('.hrow') : null;
              o.bound = row ? !!row.dataset.actBound : null;
              o.cursor = row ? getComputedStyle(row).cursor : null;
              if (row) row.click();
              o.shModal = document.getElementById('shModal').classList.contains('active');
              o.rows = document.querySelectorAll('#shList .sh-row').length;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }

      // --n16：四合一回归。
      if (mode === 'n16') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [
              { id: 'x1', title: '通知来源', timestamp: now, messages: [
                { id: 'x1a', role: 'user', content: '问', ts: now }] },
              (function () {   // 造一个低分陈旧会话：90 天没动 + 大量重复句
                var msgs = [];
                for (var i = 0; i < 130; i++) {
                  msgs.push({ id: 'x2u' + i, role: 'user', ts: now - 90 * 86400e3,
                              content: '为什么还是不对' });
                  msgs.push({ id: 'x2a' + i, role: 'ai', ts: now - 90 * 86400e3,
                              content: '好的，我来帮你分析一下这个问题。我们先看一下代码的整体结构，然后逐行排查可能的原因，最后再给出修改建议。' });
                }
                return { id: 'x2', title: '陈旧会话', timestamp: now - 90 * 86400e3, messages: msgs };
              })(),
              { id: 'x3', title: '浮卡对象', timestamp: now - 60e3, messages: [
                { id: 'x3a', role: 'user', content: '再问', ts: now - 60e3 },
                { id: 'x3b', role: 'ai', content: '浮卡对比用的最后回复。', ts: now - 50e3 }] }];
            currentSessionId = 'x1';
            // ① 通知来源
            toast('生成失败：模型未响应', 'error', 60);
            ntfRender();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              // ① 通知来源标签
              var it = document.querySelector('#ntfList .ntf-item');
              o.src = (it.querySelector('.ntf-src') || {}).textContent || null;
              // ② 浮卡对比
              renderSessionList();
              scardShow('x3', document.querySelector('#historyList .history-item[data-sid="x3"]'));
              var card = document.getElementById('sessCard');
              o.cmpBtn = !!card.querySelector('[data-sc="cmp"]');
              card.querySelector('[data-sc="cmp"]').click();
              o.dfA = dfA ? dfA.title : null;
              o.diffOpen = document.getElementById('diffModal').classList.contains('active');
              dfClear();
              // ③ 批量归档（拦截 confirm）
              var got = null;
              var _ca = window.confirmAction;
              window.confirmAction = function (txt, cb) { got = String(txt) };
              shBatch();
              window.confirmAction = _ca;
              o.batch = got ? got.replace(/\n/g, ' ').slice(0, 60) : null;
              // ④ 新功能速览
              var sm = document.getElementById('settingsModal');
              if (sm) sm.classList.add('active');
              activateTab('help');
              o.newRows = document.querySelectorAll('#hpNew .hn-row').length;
              // 搜索命中新功能区
              var hp = document.getElementById('hpSearch');
              hp.value = '传输箱'; helpFilter();
              o.filterHit = (function(){ var n = 0, k = document.getElementById('hpNew').children;
                for (var i = 0; i < k.length; i++) if (k[i].style.display !== 'none') n++;
                return n })();
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }

      // --pin17：钉住消息。钉一条 -> 工具条角标 -> 捞回逻辑验证。
      if (mode === 'pin17') {
        setTimeout(function () {
          try {
            var now = Date.now();
            var msgs = [];
            for (var i = 0; i < 3; i++) {
              msgs.push({ id: 'pa' + i, role: 'user', content: '问题 ' + i, ts: now - 300e3 + i });
              msgs.push({ id: 'pb' + i, role: 'ai', content: '回答 ' + i, ts: now - 300e3 + i + 1 });
            }
            sessions = [{ id: 'p0', title: '钉住演示', timestamp: now, messages: msgs }];
            currentSessionId = 'p0';
            switchSession('p0');
            pinToggle('pb1');          // 钉住中间那条回答
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.pinSet = !!sessions[0].messages[3].pin;
              o.tag = (document.querySelector('#chatInner .msg-container.pinned .pin-tag span') || {}).textContent;
              o.rows = document.querySelectorAll('#chatInner .msg-container.pinned').length;
              // 裁剪器里显示 📌
              cxOpen();
              o.cxPin = document.querySelector('#cxList .cx-row .cx-txt b') ? '📌' : null;
              closeModal('cxModal');
              // 取消钉住
              pinToggle('pb1');
              o.unpinned = !sessions[0].messages[3].pin;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --merge17：会话合并。两个会话按时间归并成一个，来源删除。
      if (mode === 'merge17') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [
              { id: 'mA', title: '主会话', timestamp: now, messages: [
                { id: 'm1', role: 'user', content: 'A-1', ts: now - 200e3 },
                { id: 'm2', role: 'ai', content: 'A-2', ts: now - 190e3 }] },
              { id: 'mB', title: '分支B', timestamp: now - 100e3, messages: [
                { id: 'm3', role: 'user', content: 'B-1', ts: now - 150e3 },
                { id: 'm4', role: 'ai', content: 'B-2', ts: now - 140e3 }] }];
            currentSessionId = 'mA';
            cmOpen();
            CM.sel = { mA: true, mB: true };
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              // 拦截确认直接放行
              var _ca = window.confirmAction;
              window.confirmAction = function (t, cb) { cb() };
              var _st = snapTake; snapTake = function () {};
              cmMerge();
              snapTake = _st;
              window.confirmAction = _ca;
              o.count = sessions.length;
              o.keep = currentSessionId;
              o.order = JSON.stringify(sessions[0].messages.map(function (m) { return m.id }));
              o.titles = JSON.stringify(sessions.map(function (s) { return s.title }));
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }

      // --n18：三合一。
      if (mode === 'n18') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [{ id: 'z0', title: '十八轮', timestamp: now, messages: [
              { id: 'z1', role: 'user', content: '问', ts: now },
              { id: 'z2', role: 'ai', content: '钉住的回答', ts: now, pin: true }] }];
            currentSessionId = 'z0';
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              // ① 导出标注
              var m = sessions[0].messages[1];
              o.mdPin = mxBuild(m, 'md').indexOf('📌') >= 0;
              o.jsonPin = mxBuild(m, 'json').indexOf('"pinned": true') >= 0;
              EXP.scope = 'cur'; EXP.fmt = 'json'; EXP.think = false; EXP.images = false; EXP.notes = false;
              var js = expBuild();
              o.expPin = js.indexOf('"pinned": true') >= 0;
              o.expNoPin = (function(){ var u = sessions[0].messages[0];
                return JSON.stringify(expClean([u])).indexOf('pinned') < 0 })();
              // ② 打开计数
              var n0 = sessions[0].opens || 0;
              switchSession('z0'); switchSession('z0');
              o.opens = sessions[0].opens - n0;
              // ③ 健康度趋势
              LS.set('zx_sh_hist', [
                { ts: now - 2 * 86400e3, avg: 72, n: 4 },
                { ts: now - 1 * 86400e3, avg: 79, n: 5 },
                { ts: now, avg: 86, n: 5 }]);
              shOpen();
              o.histLen = (LS.get('zx_sh_hist', []) || []).length;
              o.histBox = (document.getElementById('shHist') || {}).textContent.slice(0, 40);
              o.cols = document.querySelectorAll('#shHist .shh-col').length;
              o.axis = (document.querySelector('#shHist .shh-axis') || {}).textContent;
              setTimeout(function () {
                o.score = (document.getElementById('shScore') || {}).textContent;
                __probe(o);
              }, 900);
              return;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }

      // --n19：四合一（浮卡足迹 / 回顾钉住 / 统计页健康趋势 / 旧版保留）。
      if (mode === 'n19') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [
              { id: 'k0', title: '十九轮', timestamp: now, opens: 7,
                lastOpen: now - 3 * 86400e3, messages: [
                { id: 'k1', role: 'user', content: '问题一', ts: now - 100e3, pin: true },
                { id: 'k2', role: 'ai', content: '回答一', ts: now - 90e3 },
                { id: 'k3', role: 'user', content: '问题二', ts: now - 80e3 },
                { id: 'k4', role: 'ai', content: '回答二', ts: now - 70e3 }] },
              { id: 'k9', title: '另一个会话', timestamp: now - 86400e3, opens: 0, messages: [
                { id: 'q1', role: 'user', content: '别的', ts: now - 86400e3 }] }];
            currentSessionId = 'k9';          // 从别的会话切过来，才能验"记到目标会话头上"
            renderSessionList();
            switchSession('k0');              // 渲染消息，否则找不到「重新生成」按钮
            LS.set('zx_sh_hist', [
              { ts: now - 2 * 86400e3, avg: 70, n: 3 },
              { ts: now - 86400e3, avg: 81, n: 4 }]);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
              var o = {};
              try {
                // ① 浮卡：访问次数 + 上次打开（且必须记在目标会话头上）
                o.opensCount = sessions[0].opens;      // 7 -> 8，只涨一格
                o.prevOk = !!sessions[0].prevOpen;
                o.otherClean = sessions[1].opens === 0; // 离开的那个不该被记
                var item = document.querySelector('#historyList .history-item[data-sid="k0"]');
              scardShow('k0', item);
              var card = document.getElementById('sessCard');
              o.opens = (card.querySelector('.sc-meta') || {}).textContent;
              o.lastOpen = (card.querySelector('.sc-lastopen') || {}).textContent || null;
              scardHide();
              // ② 回顾：钉住行高亮 + 📌 + 总览卡
              revOpen();
              o.pinrow = !!document.querySelector('#revBody .rev-row.pinrow');
              o.pinIcon = (document.querySelector('#revBody .rev-pin') || {}).textContent || null;
              o.pinCard = (document.querySelector('#revSum .rev-pinc') || {}).textContent || null;
              o.pinNoFalse = document.querySelectorAll('#revBody .rev-row.pinrow').length;
              closeModal('revModal');
              // ③ 统计页：健康趋势区块
              var sm = document.getElementById('settingsModal');
              if (sm) sm.classList.add('active');
              activateTab('stats');
              stHealthFill();
              o.stCols = document.querySelectorAll('#stHealth .shh-col').length;
              o.stTop = (document.querySelector('#stHealth .sth-top') || {}).textContent;
              o.stAxis = (document.querySelector('#stHealth .shh-axis') || {}).textContent;
              o.stFoot = (document.querySelector('#stHealth .sth-foot') || {}).textContent;
              // 插位必须干净：本段的标题压在这段上面，「回复质量」的标题还得紧挨着它的内容
              o.barGeom = (function () {
                var bar = document.querySelector('#stHealth .shh-col i');
                var ax = document.querySelector('#stHealth .shh-axis');
                if (!bar || !ax) return null;
                var b = bar.getBoundingClientRect(), a = ax.getBoundingClientRect();
                return { h: Math.round(b.height), gap: Math.round(a.top - b.bottom) };
              })();
              o.stOrder = (function () {
                var h = document.getElementById('stHealth');
                var sec = h ? h.previousElementSibling : null;
                var r = document.getElementById('stRate');
                var after = !!(h && r && (h.compareDocumentPosition(r) & 4));
                return !!(sec && String(sec.className).indexOf('st-sec') >= 0 &&
                  sec.textContent === '会话健康趋势' && after);
              })();
              o.rateLabel = (function () {
                var r = document.getElementById('stRate');
                var p = r ? r.previousElementSibling : null;
                return !!(p && String(p.className).indexOf('st-sec') >= 0 &&
                  p.textContent === '回复质量');
              })();
              // ④ 旧版保留：悬停长出第二个按钮
              var reg = document.querySelector('.msg-actions button[title="重新生成"]');
              o.regBtn = !!reg;
              if (reg) {
                reg.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
                var plus = reg.parentElement.querySelector('[title="再生成一版（旧版保留）"]');
                o.plus = !!plus;
                o.plusFn = typeof regenerateKeep === 'function';
              }
              // ④b 拆出-放回：验证 keptStash 不会把旧版弄丢（真实生成需模型，这里直接测收尾）
              var s = sessions[0], oldIdx = 3, oldMsg = s.messages[oldIdx];
              s.messages.splice(oldIdx, 1);
              s.keptStash = { idx: oldIdx, at: Date.now(), msg: oldMsg };
              o.stashLen = s.messages.length;
              restoreKept(s);
              o.keptBack = s.messages.length === 4 && s.messages[3].id === 'k4' && !!s.messages[3].kept;
              o.keptTag = !!document.querySelector('#chatInner [data-id="k4"] .kept-tag');
              o.keptCls = !!document.querySelector('#chatInner .msg-container.kept-msg');
              o.stashCleared = !s.keptStash;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --n20：四合一（回顾筛选 / 旧版回退 / 按周对比 / 浮卡读数）
      if (mode === 'n20') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [{ id: 'm0', title: '二十轮', timestamp: now, opens: 2,
              lastOpen: now - 2 * 86400e3, toolRuns: 4, messages: [
                { id: 'm1', role: 'user', content: '这张图能再生成一次吗', ts: now - 5 * 86400e3,
                  pin: true, images: ['a.png'] },
                { id: 'm2', role: 'ai', content: '旧版答案：还能再生成一次，只是要多等一会儿', ts: now - 4 * 86400e3,
                  kept: true },
                { id: 'm3', role: 'ai', content: '新版答案：可以直接再生成，参数照旧', ts: now - 3 * 86400e3 },
                { id: 'm4', role: 'user', content: '那就用旧版那句', ts: now - 2 * 86400e3 },
                { id: 'm5', role: 'ai', content: '好', ts: now - 1 * 86400e3 }] }];
            currentSessionId = 'm0';
            renderSessionList();
            switchSession('m0');
            LS.set('zx_sh_hist', [
              { ts: now - 20 * 86400e3, avg: 62, n: 2 },
              { ts: now - 13 * 86400e3, avg: 70, n: 3 },
              { ts: now - 6 * 86400e3, avg: 75, n: 4 },
              { ts: now - 1 * 86400e3, avg: 83, n: 3 }]);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              // ① 回顾筛选
              revOpen();
              o.chips = document.querySelectorAll('#revFilt .rvf-chip').length;
              o.allRows = document.querySelectorAll('#revBody .rev-row').length;
              var pin = document.querySelector('#revFilt .rvf-chip[data-f="pin"]');
              pin.click();
              o.pinRows = document.querySelectorAll('#revBody .rev-row').length;
              o.pinOnly = document.querySelectorAll('#revBody .rev-row.pinrow').length;
              var usr = document.querySelector('#revFilt .rvf-chip[data-f="user"]');
              usr.click();
              o.userTotal = document.querySelectorAll('#revBody .rev-row').length;
              o.userMine = document.querySelectorAll('#revBody .rev-row.u').length;
              document.querySelector('#revFilt .rvf-clear').click();
              o.backToAll = document.querySelectorAll('#revBody .rev-row').length;
              closeModal('revModal');
              // ② 旧版回退：m2（旧版，带 kept）与 m3（新版）换位
              o.beforeOrder = sessions[0].messages.map(function (x) {
                return x.id + (x.kept ? '*' : '')
              }).join(',');
              o.keepBtn = !!document.querySelector('#chatInner .kept-use');
              keepPromote('m2');
              var ms = sessions[0].messages;
              o.afterOrder = ms.map(function (x) { return x.id + (x.kept ? '*' : '') }).join(',');
              o.promoted = ms[1].id === 'm3' && !!ms[1].kept && ms[2].id === 'm2' && !ms[2].kept;
              // ③ 按周对比
              var sm = document.getElementById('settingsModal');
              if (sm) sm.classList.add('active');
              activateTab('stats');
              stHealthFill();
              o.weekCols = document.querySelectorAll('#stWeek .swk-col').length;
              o.weekFoot = (document.querySelector('#stWeek .swk-foot') || {}).textContent;
              o.weekLabel = (document.querySelector('#stWeek .swk-col span') || {}).textContent;
              o.weekGeom = (function () {
                var w = document.getElementById('stWeek');
                if (!w) return null;
                var bar = w.querySelector('.swk-col i');
                var lab = w.querySelector('.swk-col span');
                var foot = w.querySelector('.swk-foot');
                if (!bar || !lab || !foot) return null;
                var b = bar.getBoundingClientRect(), l = lab.getBoundingClientRect();
                var f = foot.getBoundingClientRect(), wr = w.getBoundingClientRect();
                return {
                  labelGap: Math.round(l.top - b.bottom),
                  footGap: Math.round(f.top - l.bottom),
                  inside: l.bottom <= wr.bottom + 1,
                  w: Math.round(wr.width),
                  sib: (function () {
                    var s = w.previousElementSibling;
                    return s ? Math.round(s.getBoundingClientRect().width) : null;
                  })(),
                  labOverlap: (function () {
                    var a = w.querySelectorAll('.swk-col span');
                    if (a.length < 2) return null;
                    return Math.round(a[0].getBoundingClientRect().right - a[1].getBoundingClientRect().left);
                  })()
                };
              })();
              // ④ 浮卡读数：图 1 + 工具 4
              scardShow('m0', document.querySelector('#historyList .history-item[data-sid="m0"]'));
              o.img = (document.querySelector('#sessCard .sc-img') || {}).textContent || null;
              o.tool = (document.querySelector('#sessCard .sc-tool') || {}).textContent || null;
              o.metaTxt = (document.querySelector('#sessCard .sc-meta') || {}).textContent;
              scardHide();
              // ⑤ 模板库分类要能筛到行业模板
              plOpen();
              o.cats = document.querySelectorAll('#plChips .pl-chip').length;
              o.total = plAll().length;
              var c1 = document.querySelector('#plChips .pl-chip[onclick*="产品"]');
              o.hasProduct = !!c1;
              if (c1) {
                c1.click();
                o.productCards = document.querySelectorAll('#plGrid .pl-card').length;
              }
              closeModal('promptLibModal');
              // 模板库关掉会把所有弹窗一起收走，最后再把统计页摆回来给镜头
              var sm2 = document.getElementById('settingsModal');
              if (sm2) sm2.classList.add('active');
              activateTab('stats');
              stHealthFill();
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 300) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --n20rev：回顾顶部的筛选条，出图看排版。
      if (mode === 'n20rev') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [{ id: 'v0', title: '筛选的样子', timestamp: now, messages: [
              { id: 'v1', role: 'user', content: '这段配置要存进 env，别写死在代码里', ts: now - 900e3, pin: true },
              { id: 'v2', role: 'ai', content: '好，改成从 environment 读，缺省值放 config 里', ts: now - 880e3 },
              { id: 'v3', role: 'user', content: '顺便把打包脚本也补一条', ts: now - 600e3 },
              { id: 'v4', role: 'ai', content: '打包脚本已补：build.sh 里加了 --clean', ts: now - 580e3, pin: true },
              { id: 'v5', role: 'user', content: '嗯，跑通了', ts: now - 300e3 },
              { id: 'v6', role: 'ai', content: '那我把这两条钉住，下次回顾直接筛出来', ts: now - 280e3 }] }];
            currentSessionId = 'v0';
            revOpen();
            setTimeout(function () {
              var c = document.querySelector('#revFilt .rvf-chip[data-f="pin"]');
              if (c) c.click();
            }, 120);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 700);
        return;
      }
      // --zxpages：长会话分页（200 条消息：首屏只铺 60，点一下补 60）
      if (mode === 'zxpages') {
        setTimeout(function () {
          try {
            var now = Date.now(), msgs = [];
            for (var i = 0; i < 200; i++) {
              msgs.push(i % 2 ? { id: 'p' + i, role: 'assistant', content: '回答 ' + i, ts: now - (200 - i) * 1000 }
                              : { id: 'p' + i, role: 'user', content: '问题 ' + i, ts: now - (200 - i) * 1000 });
            }
            sessions = [{ id: 'pg', title: '长会话', timestamp: now, messages: msgs }];
            currentSessionId = 'pg'; renderSessionList();
            var t0 = performance.now();
            renderCurrentSession();
            var o = {};
            o.firstMs = +(performance.now() - t0).toFixed(1);
            o.msgs = document.querySelectorAll('#chatInner .msg-container').length;
            o.barText = (document.querySelector('.msg-earlier') || {}).textContent || '';
            var bar = document.querySelector('.msg-earlier');
            if (bar) bar.click();
            o.msgs2 = document.querySelectorAll('#chatInner .msg-container').length;
            o.barText2 = (document.querySelector('.msg-earlier') || {}).textContent || '(gone)';
            __probe(o);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 260) }) }
        }, 700);
        return;
      }
      // --zxfps：真实帧率与合成层数量（性能回归用）
      if (mode === 'zxfps') {
        setTimeout(function () {
          try {
            renderWelcome();
            document.body.dataset.anim = 'on';
            setTimeout(function () {
              var n = 0, t0 = performance.now(), o = {};
              function tick() {
                n++;
                if (n < 45) requestAnimationFrame(tick);
                else {
                  o.frameMs = +((performance.now() - t0) / 45).toFixed(2);
                  o.fps = Math.round(1000 / o.frameMs);
                  var box = document.getElementById('zxMascot');
                  o.anims = box ? box.getAnimations({ subtree: true }).length : -1;
                  o.imgBytes = (function () {
                    var im = box && box.querySelector('.zx-mascot-main');
                    return im ? im.naturalWidth + 'x' + im.naturalHeight : 'none';
                  })();
                  __probe(o);
                }
              }
              requestAnimationFrame(tick);
            }, 900);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 700);
        return;
      }
      // --zxcap：会话列表首屏上限（会话多时启动不该被拖慢）
      if (mode === 'zxcap') {
        setTimeout(function () {
          try {
            var o = {}, now = Date.now();
            // 造 120 条会话
            sessions = [];
            for (var i = 0; i < 120; i++) {
              sessions.push({ id: 'c' + i, title: '会话' + i, timestamp: now - i * 3600e3,
                              messages: [{ id: 'm' + i, role: 'user', content: '内容' + i, ts: now }] });
            }
            currentSessionId = 'c0';
            var t0 = performance.now();
            renderSessionList();
            o.renderMs = +(performance.now() - t0).toFixed(1);
            o.items = document.querySelectorAll('#historyList .history-item').length;
            o.hasTip = /还有 \d+ 条更早/.test(document.getElementById('historyList').textContent);
            // 搜索时仍应全量
            var t1 = performance.now();
            renderSessionList('内容1');
            o.searchMs = +(performance.now() - t1).toFixed(1);
            o.searchItems = document.querySelectorAll('#historyList .history-item').length;
            setTimeout(function(){
              o.items2 = document.querySelectorAll('#historyList .history-item').length;
              __probe(o);
            }, 400);
            __probe(o);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 260) }) }
        }, 700);
        return;
      }
      // --zxmascot2：开关 + 诊断（"看不见她"时的定位通道）
      if (mode === 'zxmascot2') {
        setTimeout(function () {
          try {
            var o = {};
            renderWelcome();
            setTimeout(function () {
              var box = document.getElementById('zxMascot');
              o.exists = !!box;
              var img = box.querySelector('.zx-mascot-main');
              o.imgLoaded = !!(img && img.complete && img.naturalWidth > 0);
              o.imgW = img ? img.naturalWidth : 0;
              // 关掉
              var sw = document.createElement('div');
              toggleMascot(sw);
              o.offClass = document.body.classList.contains('zx-no-mascot');
              o.offDisplay = getComputedStyle(box).display;
              // 再打开
              toggleMascot(sw);
              o.onClass = document.body.classList.contains('zx-no-mascot');
              o.onDisplay = getComputedStyle(box).display;
              o.setting = settings.mascot;
              __probe(o);
            }, 500);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 260) }) }
        }, 700);
        return;
      }
      // --zxreset：恢复默认外观（主题/配色/色调全部归位）
      if (mode === 'zxreset') {
        setTimeout(function () {
          try {
            var o = {};
            // 先弄脏：森野主题 + 自定义配色 + 色调微调
            settings.theme = 'forest'; settings.accent = 'green';
            localStorage.setItem('zx_customtheme', JSON.stringify({ '--bg-color': '#123456' }));
            localStorage.setItem('zx_tune', JSON.stringify({ radius: 18, fs: 19 }));
            ctApplyAll(ctStored()); applyAppearance();
            o.dirty = {
              theme: document.documentElement.dataset.theme,
              bg: getComputedStyle(document.body).getPropertyValue('--bg-color').trim(),
              cur: (document.getElementById('curThemeName') || {}).textContent
            };
            resetAppearance();
            o.clean = {
              theme: document.documentElement.dataset.theme,
              accent: document.documentElement.dataset.accent,
              bg: getComputedStyle(document.body).getPropertyValue('--bg-color').trim(),
              inlineBg: document.documentElement.style.getPropertyValue('--bg-color'),
              tuneGone: !localStorage.getItem('zx_tune'),
              ctGone: !localStorage.getItem('zx_customtheme'),
              cur: (document.getElementById('curThemeName') || {}).textContent
            };
            o.ok = o.clean.theme === 'dark' && o.clean.tuneGone && o.clean.ctGone;
            __probe(o);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 260) }) }
        }, 700);
        return;
      }
      // --zxmascot：活体吉祥物（眨眼/戳一戳/使用情况/无人机）
      /* --zxweb：联网搜索验收 —— 设置开关、工具是否暴露、卡片长什么样 */
      if (mode === 'zxweb') {
        setTimeout(function () {
          try {
            var _ag = document.getElementById('authGate');
            if (_ag) _ag.classList.add('hide');
            var o = {};
            o.webMode = (typeof settings !== 'undefined') ? settings.webMode : '?';
            var defs = [];
            try { defs = (typeof toolDefs === 'function') ? toolDefs() : []; } catch (e) { o.defErr = String(e) }
            o.toolCount = defs.length;
            o.hasSearch = defs.some(function (d) { return d.function && d.function.name === 'web_search' });
            o.hasFetch = defs.some(function (d) { return d.function && d.function.name === 'fetch_url' });
            o.settingEl = !!document.getElementById('setWebMode');
            o.proxyEl = !!document.getElementById('setWebProxy');
            o.regionEl = !!document.getElementById('setWebRegion');
            o.regionVal = (document.getElementById('setWebRegion')||{}).value || '?';
            /* 工具条上的一键开关 */
            var wb = document.getElementById('webModeBtn');
            o.webBtn = !!wb;
            o.webBtnOn = wb ? wb.classList.contains('web-on') : '?';
            o.webBtnTitle = wb ? wb.title.slice(0, 24) : '?';
            if (wb) { toggleWebMode(); o.afterToggle = wb.classList.contains('web-on'); toggleWebMode(); }
            /* 系统提示词里到底有没有写"该联网"这件事 */
            try {
              var wp = (typeof webPromptBlock === 'function') ? webPromptBlock() : '';
              o.promptLen = wp.length;
              o.promptHasRule = wp.indexOf('web_search') >= 0 && wp.indexOf('不要凭印象编') >= 0;
            } catch (e) { o.prompt = 'ERR ' + e }

            var host = document.createElement('div');
            host.id = 'zxWebProbe';
            host.style.cssText = 'position:fixed;left:50%;top:70px;transform:translateX(-50%);'
              + 'width:600px;max-height:80vh;overflow:auto;z-index:99999;';
            document.body.appendChild(host);

            /* ① 正常搜索：结果列表 + 可点来源 */
            toolCardGeneric(host, 'web_search', { query: '苏州 园林 门票' }, {
              ok: true, query: '苏州 园林 门票', engine: 'Bing', count: 3,
              seconds: 0.4, cached: false,
              results: [
                { title: '苏州市实行政府指导价的景区门票价格一览表（2026年4月8日更新）',
                  site: 'fg.suzhou.gov.cn', url: 'https://fg.suzhou.gov.cn/',
                  snippet: '苏州市实行政府指导价的景区门票价格一览表，含拙政园、留园、虎丘等主要园林的旺季与淡季票价与优惠对象。' },
                { title: '门票价格 - 苏州市园林局', site: 'ylj.suzhou.gov.cn',
                  url: 'https://ylj.suzhou.gov.cn/',
                  snippet: '苏州园林和绿化综合信息网，推介苏州园林旅游各项特色活动，展示世界文化遗产苏州古典园林的保护成果。' },
                { title: '苏州园林门票联票攻略｜一张票省 80 元', site: 'toutiao.com',
                  url: 'https://www.toutiao.com/', snippet: '买了 5 个园林的单票花了 280 元，后来才知道联票只要 200 元。' }
              ]
            });

            /* ② 没代理时的能力边界提示 */
            toolCardGeneric(host, 'web_search', { query: 'who won the 2026 world cup' }, {
              ok: true, query: 'who won the 2026 world cup', engine: 'Bing', count: 1,
              seconds: 1.1, region: 'auto', global_ok: false, limited: true,
              limited_note: '当前没有配置代理，通用英文搜索拿不到真正的全球结果（Google / DuckDuckGo / 维基百科均不可达）。',
              results: [{ title: 'won是什么意思_won的翻译', site: 'iciba.com',
                          url: 'https://www.iciba.com/', snippet: '词典释义…' }]
            });

            /* ③ 搜偏了：应该出现黄色警告，而不是假装一切正常 */
            toolCardGeneric(host, 'web_search', { query: '南京大屠杀 遇难人数' }, {
              ok: true, query: '南京大屠杀 遇难人数', engine: 'Bing', count: 1,
              seconds: 0.5, weak: true,
              results: [{ title: '南京市_百度百科', site: 'baike.baidu.com',
                          url: 'https://baike.baidu.com/', snippet: '清代顺治二年（1645年）…' }]
            });

            /* ③ 彻底失败：要给人话，不是堆栈 */
            toolCardGeneric(host, 'web_search', { query: '某个搜不到的问题' }, {
              ok: false, error: '被引擎的人机验证拦住了（返回 5182 字节）'
            });

            /* ④ 她"出门"的样子 */
            try { if (window.zxskelapi) zxskelapi.react('search') } catch (e) {}
            try { if (window.zxpersonaapi) zxpersonaapi.say('我去查一下～', 6000) } catch (e) {}

            setTimeout(function () {
              o.cards = host.querySelectorAll('.tool-card').length;
              o.links = host.querySelectorAll('a[target="_blank"]').length;
              o.warn = host.innerHTML.indexOf('可能偏了') >= 0 || host.innerHTML.indexOf('不一定对题') >= 0;
              o.mood = window.zxskelapi ? window.zxskelapi.state().mood : '?';
              o.errs = (window.__ERR || []).slice(0, 4);
              __probe(o);
            }, 600);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }) }
        }, 900);
        return;
      }
      /* --zxskel：2D 骨骼验收 —— 部件挂上了没、背景有没有串到骨架屏、
         动画是不是真的在跑、点一下会不会眯眼笑 + Q 弹 */
      if (mode === 'zxskel') {
        setTimeout(function () {
          try {
            var _ag = document.getElementById('authGate');
            if (_ag) _ag.classList.add('hide');
            document.body.dataset.anim = 'on';
            var now = Date.now();
            sessions = [{ id: 'sk1', title: '骨骼', timestamp: now, messages: [] }];
            currentSessionId = 'sk1';
            renderSessionList();
            renderWelcome();
            setTimeout(function () {
              var o = {};
              try {
                var box = document.getElementById('zxMascot');
                var sk = box && box.querySelector('.zx-mascot-skellive');
                var h = document.getElementById('skelHead');
                var hp = document.getElementById('skelHeadHappy');
                var bd = document.getElementById('skelBody');
                o.skel = !!sk;
                o.parts = sk ? sk.querySelectorAll('img').length : 0;
                o.live = (window.zxskelapi && window.zxskelapi.live) ? window.zxskelapi.live() : -1;
                o.bg = sk ? getComputedStyle(sk).backgroundImage : '?';
                o.anim = sk ? getComputedStyle(sk).animationName : '?';
                o.t0 = h ? h.style.transform : '?';
                o.happy0 = hp ? hp.style.opacity : '?';
                if (box) box.click();
                setTimeout(function () {
                  o.happy1 = hp ? hp.style.opacity : '?';
                  o.t1 = h ? h.style.transform : '?';
                  o.body1 = bd ? bd.style.transform : '?';
                  /* ---- v16 人格层 + 情绪状态机 ---- */
                  var api = window.zxskelapi, per = window.zxpersonaapi;
                  o.persona = !!(per && per.ready);
                  o.state0 = api ? JSON.stringify(api.state()) : '?';
                  if (per) per.say('探针：我在听～');
                  if (api) api.react('ask');
                  setTimeout(function () {
                    var bub = document.getElementById('zxMascotBubble');
                    /* 无头虚拟时间下 rAF 只跑几帧，手动推进 0.64s 验收插值与弹簧 */
                    if (api) o.simT1 = api.step(40);
                    o.askMood = api ? api.state().mood : '?';
                    o.askTilt = api ? api.state().tilt : '?';
                    o.bubble = bub ? bub.className : '?';
                    o.tailSpring = api ? api.state().tail : '?';
                    if (api) { api.mood('drowsy'); api.react('praise'); }
                    o.facePraise = api ? api.state().face : '?';
                    if (api) api.step(40);
                    setTimeout(function () {
                      o.drowsyMood = api ? api.state().mood : '?';
                      o.headDy = h ? h.style.transform : '?';
                      o.tailDy = document.getElementById('skelTailL') ?
                        document.getElementById('skelTailL').style.transform : '?';
                      o.frames = api ? api.state().frames : '?';
                      /* 真实忙碌信号：老 v9 模块给容器加 .working，看人格层是否接到 listen */
                      var mb = document.getElementById('zxMascot');
                      if (mb) mb.classList.add('working');
                      setTimeout(function () {
                        o.listenMood = api ? api.state().mood : '?';
                        if (mb) mb.classList.remove('working');
                        o.hooks = {
                          send: !!(window.sendMessage && window.sendMessage.__zx2dReact),
                          input: !!document.getElementById('userInput'),
                          newBtn: !!document.querySelector('.new-chat-btn')
                        };
                        o.errs = (window.__ERR || []).slice(0, 4);
                        __probe(o);
                      }, 650);
                    }, 200);
                  }, 200);
                }, 180);
              } catch (e) { o.err = String(e && e.stack || e).slice(0, 260); __probe(o) }
            }, 420);
          } catch (e) { __probe({ err: String(e) }) }
        }, 700);
        return;
      }
      if (mode === 'zxmascot') {
        setTimeout(function () {
          try {
            var _ag = document.getElementById('authGate');
            if (_ag) _ag.classList.add('hide');
            document.body.dataset.anim = 'on';   /* 开动效总闸，否则动画全被杀 */
            var now = Date.now();
            sessions = [{ id: 'm9', title: '吉祥物', timestamp: now, messages: [] }];
            currentSessionId = 'm9';
            renderSessionList();
            renderWelcome();
            setTimeout(function () {
              var o = {};
              try {
                var box = document.getElementById('zxMascot');
                o.live = !!box;
                var main = box.querySelector('.zx-mascot-main');
                var drone = box.querySelector('.zx-mascot-drone');
                o.drone = !!drone;
                o.src0 = main.src.split('/').pop();
                // 分层与动画数量
                o.layers = {
                  rig: !!box.querySelector('.zx-mascot-rig'),
                  sway: !!box.querySelector('.zx-mascot-sway'),
                  shadow: !!box.querySelector('.zx-mascot-shadow'),
                  hop: !!box.querySelector('.zx-mascot-hop'),
                  halo: !!box.querySelector('.zx-mascot-halo'),
                  thicks: box.querySelectorAll('.zx-mascot-thick').length,
                  droneWrapZ: (function () {
                    var w = box.querySelector('.zx-mascot-drone-wrap');
                    return w ? getComputedStyle(w).transform : 'none';
                  })(),
                  scenePersp: getComputedStyle(box).perspective,
                  has3dStage: !!box.querySelector('.zx-mascot-3d'),
                  m3dClass: box.classList.contains('m3d'),
                  api3d: !!window.zx3dapi,
                  ready3d: window.zx3dapi ? window.zx3dapi.ready() : false,
                  iframe3d: (function(){ var f = box.querySelector('.zx-mascot-3d iframe'); return f ? f.src.split('/').pop() : null })(),
                  stageReady: (function(){ var st = box.querySelector('.zx-mascot-3d'); return st ? st.classList.contains('ready') : null })(),
                  canvas: (function(){ var c = box.querySelector('.zx-mascot-3d canvas'); return c ? (c.width + 'x' + c.height) : null })(),
                  sparks: box.querySelectorAll('.zx-mascot-sparks i').length
                };
                o.anims = {
                  main: main.getAnimations ? main.getAnimations().length : -1,
                  sway: (box.querySelector('.zx-mascot-sway') || {}).getAnimations ? box.querySelector('.zx-mascot-sway').getAnimations().length : -1,
                  drone: drone.getAnimations ? drone.getAnimations().length : -1,
                  shadow: (box.querySelector('.zx-mascot-shadow') || {}).getAnimations ? box.querySelector('.zx-mascot-shadow').getAnimations().length : -1,
                  hop: (box.querySelector('.zx-mascot-hop') || {}).getAnimations ? box.querySelector('.zx-mascot-hop').getAnimations().length : -1
                };
                // rAF 帧率：连续数 30 帧耗时
                (function () {
                  var n = 0, t0 = performance.now();
                  function tick() {
                    n++;
                    if (n < 30) requestAnimationFrame(tick);
                    else o.frameMs = +((performance.now() - t0) / 30).toFixed(2);
                  }
                  requestAnimationFrame(tick);
                })();
                // 指针跟随：模拟指针移动后 rig 变量应变化
                box.dispatchEvent(new PointerEvent('pointermove', { clientX: 10, clientY: 10, bubbles: true }));
                setTimeout(function () {
                  o.rigX = (box.querySelector('.zx-mascot-rig') || { style: { getPropertyValue: function () { return '' } } }).style.getPropertyValue('--rig-x');
                }, 220);
                // ① 戳一戳
                o.reactions = [];
                [0, 1, 2].forEach(function (i) {
                  window.zx9api.poke();
                  var cl = box.className.match(/re-[a-z]+/);
                  o.reactions.push(cl ? cl[0] : 'none');
                });
                o.pokeFace = main.src.split('/').pop();
                var bub = document.getElementById('zxMascotBubble');
                o.bubbleShown = bub.classList.contains('show');
                o.bubbleText = (bub.textContent || '').slice(0, 18);
                setTimeout(function () {
                  o.faceBack = main.src.split('/').pop();
                  // ② 使用情况
                  window.zx9api.showUsage();
                  o.usageText = (bub.textContent || '').replace(/\n/g, ' | ').slice(0, 60);
                  var br = bub.getBoundingClientRect();
                  bub.classList.add('below');
                  var br2 = bub.getBoundingClientRect();
                  o.forcedBelow = { top: Math.round(br2.top), cls: bub.className };
                  bub.classList.remove('below');
                  o.bubbleBox = { top: Math.round(br.top), bottom: Math.round(br.bottom), cls: bub.className, vh: innerHeight };
                  // ③ 眨眼
                  window.zx9api.blink();
                  o.blinkFace = main.src.split('/').pop();
                  setTimeout(function () {
                    o.blinkBack = main.src.split('/').pop();
                    __probe(o);
                  }, 200);
                }, 1000);
              } catch (e) { o.err = String(e && e.stack || e).slice(0, 260); __probe(o) }
            }, 400);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 700);
        return;
      }
      // --zxfix：本轮三项修复回归
      if (mode === 'zxfix') {
        setTimeout(function () {
          try {
            var o = {};
            // ① 换主题应清除自定义配色覆盖
            localStorage.setItem('zx_customtheme', JSON.stringify({'--bg-color': '#123456'}));
            ctApplyAll(ctStored());
            o.overridden = document.documentElement.style.getPropertyValue('--bg-color');
            setTheme('light');
            o.cleared = document.documentElement.style.getPropertyValue('--bg-color') === '';
            o.storedGone = !localStorage.getItem('zx_customtheme');
            setTheme('dark');
            // ② 命令面板：安全与账号命令存在且能跳
            var cmds = cpCommands();
            var secCmd = cmds.filter(function (c) { return c.name.indexOf('安全与账号') >= 0 })[0];
            o.secCmd = !!secCmd;
            if (secCmd) {
              secCmd.run();
              setTimeout(function () {
                var m = document.getElementById('settingsModal');
                o.settingsOpen = m.classList.contains('active');
                var b = document.querySelector('.settings-tabs button[data-tab="behavior"]');
                o.behaviorTab = b && b.classList.contains('active');
                var sec = document.getElementById('sec-security');
                o.secTitle = sec ? sec.textContent : null;
                o.lockUiGone = !document.getElementById('lockState') && !document.getElementById('setLockEnabled');
                o.flash = sec && sec.classList.contains('zx-flash');
                closeModal('settingsModal');
                // ③ 欢迎页吉祥物
                renderWelcome();
                o.mascot = !!document.querySelector('#chatInner .zx-mascot-live');
                o.mascotSrc = (document.querySelector('#chatInner .zx-mascot-live .zx-mascot-main') || {}).src;
                __probe(o);
              }, 260);
            } else __probe(o);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 260) }) }
        }, 700);
        return;
      }
      // --zxtheme：主题切换回归（用户反馈"无法改变外观"）
      if (mode === 'zxtheme') {
        setTimeout(function () {
          try {
            var o = {};
            o.theme0 = document.documentElement.dataset.theme;
            o.bg0 = getComputedStyle(document.body).getPropertyValue('--bg-color').trim();
            setTheme('light');
            o.theme1 = document.documentElement.dataset.theme;
            o.bg1 = getComputedStyle(document.body).getPropertyValue('--bg-color').trim();
            o.changed = o.bg0 !== o.bg1;
            o.bodyCls = document.body.className.slice(0, 40);
            // 切回来
            setTheme(o.theme0 || 'dark');
            o.bgBack = getComputedStyle(document.body).getPropertyValue('--bg-color').trim();
            o.restored = o.bgBack === o.bg0;
            // 字号滑杆链路
            var before = document.documentElement.style.getPropertyValue('--fs-base');
            settings.fontSize = 17; applyAppearance();
            o.fsAfter = document.documentElement.style.getPropertyValue('--fs-base');
            o.fsWorks = o.fsAfter === '17px';
            settings.fontSize = 15; applyAppearance();
            __probe(o);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 260) }) }
        }, 700);
        return;
      }
      // --zxlock：图案锁命中回归（曾因 CSS 把 SVG 当 div 写而卡死）
      if (mode === 'zxlock') {
        setTimeout(function () {
          try {
            var o = {};
            var svg = document.getElementById('lockGrid');
            var cs = getComputedStyle(svg);
            // ① 盒子必须是 300x300 正方形，viewBox 等比映射才成立
            o.w = cs.width; o.h = cs.height; o.display = cs.display;
            lockShow('setup');
            // ② 模拟拖一条 0→1→2→5 的折线（九宫格坐标 60/150/240）
            var r = svg.getBoundingClientRect();
            function pt(x, y) {
              return { clientX: r.left + x / 300 * r.width, clientY: r.top + y / 300 * r.height, bubbles: true, pointerId: 1 };
            }
            svg.dispatchEvent(new PointerEvent('pointerdown', pt(60, 60)));
            svg.dispatchEvent(new PointerEvent('pointermove', pt(150, 60)));
            svg.dispatchEvent(new PointerEvent('pointermove', pt(240, 60)));
            svg.dispatchEvent(new PointerEvent('pointermove', pt(240, 150)));
            svg.dispatchEvent(new PointerEvent('pointerup', pt(240, 150)));
            // ③ 立刻读折线：应包含 4 个点
            var pl = svg.querySelector('polyline');
            o.points = pl ? pl.getAttribute('points') : null;
            o.hit4 = (o.points || '').trim().split(/\s+/).length === 4;
            // ④ 高速一笔扫过（无中间 move）也要命中两个点
            lockShow('setup');
            svg.dispatchEvent(new PointerEvent('pointerdown', pt(60, 240)));
            svg.dispatchEvent(new PointerEvent('pointermove', pt(150, 150)));
            svg.dispatchEvent(new PointerEvent('pointerup', pt(150, 150)));
            var pl2 = svg.querySelector('polyline');
            o.points2 = pl2 ? pl2.getAttribute('points') : null;
            o.fastHits = (o.points2 || '').trim().split(/\s+/).length >= 2;
            lockHide();
            __probe(o);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 260) }) }
        }, 800);
        return;
      }
      // --zxasset：内容资产面板（代码片段 / 知识卡）
      if (mode === 'zxasset') {
        setTimeout(function () {
          try {
            var o = {};
            o.hasAssets = !!window.ZX_ASSETS;
            o.snCount = (window.ZX_ASSETS || {}).snippets ? window.ZX_ASSETS.snippets.length : 0;
            o.kbCount = (window.ZX_ASSETS || {}).knowledge ? window.ZX_ASSETS.knowledge.length : 0;
            o.alCount = (window.ZX_ASSETS || {}).aliases ? window.ZX_ASSETS.aliases.length : 0;
            // 打开面板
            window.zx8api.assetOpen();
            setTimeout(function () {
              var m = document.getElementById('assetModal');
              o.open = m && m.classList.contains('active');
              o.tabs = m ? m.querySelectorAll('.zx-asset-tabs button').length : 0;
              o.snCards = m ? m.querySelectorAll('.zx-sn').length : 0;
              // 切到知识卡
              var kbTab = m && m.querySelector('.zx-asset-tabs button[data-t="knowledge"]');
              if (kbTab) kbTab.click();
              o.kbCards = m ? m.querySelectorAll('.zx-kb').length : 0;
              // 搜索过滤
              var q = document.getElementById('assetQ');
              if (q) { q.value = '去重'; q.dispatchEvent(new Event('input', { bubbles: true })); }
              o.filtered = m ? m.querySelectorAll('.zx-sn').length : 0;
              closeModal('assetModal');
              __probe(o);
            }, 400);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 260) }) }
        }, 700);
        return;
      }
      // --zx8：灯箱 / 拖拽 / 命令面板 三合一
      if (mode === 'zx8') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [
              { id: 'g0', title: '带图的会话', timestamp: now, messages: [
                { id: 'g0a', role: 'user', content: '生成一张图', ts: now - 20000 },
                { id: 'g0b', role: 'ai', content: '这是生成的图片', ts: now - 10000,
                  media: [{ type: 'image', url: 'img://demo/1.png' }, { type: 'image', url: 'img://demo/2.png' }] }] },
              { id: 'g1', title: '第二条', timestamp: now - 60000, messages: [
                { id: 'g1a', role: 'user', content: 'hi', ts: now - 5000 }] }];
            currentSessionId = 'g0';
            renderSessionList();
            switchSession('g0');
            setTimeout(function () {
              var o = {};
              try {
                // ① 灯箱：点第一张图
                var img = document.querySelector('.msg img');
                o.hasImg = !!img;
                img.click();
                setTimeout(function () {
                  o.lbOpen = !!document.querySelector('.zx-lb');
                  o.lbCount = (document.querySelector('.zx-lb-count') || {}).textContent;
                  o.lbZoomBtn = !!document.querySelector('.zx-lb [data-a="zoom"]');
                  // 翻到下一张
                  var next = document.querySelector('.zx-lb-nav.next');
                  if (next) next.click();
                  o.lbNextCount = (document.querySelector('.zx-lb-count') || {}).textContent;
                  // 关闭
                  var close = document.querySelector('.zx-lb [data-a="close"]');
                  if (close) close.click();
                  setTimeout(function () {
                    o.lbClosed = !document.querySelector('.zx-lb');
                    // ② 拖拽：验证 API 存在 + sessions 顺序
                    o.dragArmed = document.getElementById('historyList').__zx8drag === true;
                    o.orderBefore = sessions.map(function (s) { return s.id }).join(',');
                    // ③ 命令面板：cpCommands 已被 hook（聚焦模式命令在列表里）
                    var cmds = cpCommands();
                    o.focusCmd = cmds.some(function (c) { return c.name === '聚焦模式' });
                    o.lbCmd = cmds.some(function (c) { return c.name.indexOf('灯箱') >= 0 });
                    __probe(o);
                  }, 250);
                }, 300);
              } catch (e) { o.err = String(e && e.stack || e).slice(0, 260); __probe(o) }
            }, 500);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 700);
        return;
      }
      // --zxclose：设置中心必须真的能关掉（卡死事故回归）
      if (mode === 'zxclose') {
        setTimeout(function () {
          try { openSettings() } catch (e) { __probe({ err: 'open: ' + e }); return }
          setTimeout(function () {
            var o = {};
            try {
              var m = document.getElementById('settingsModal');
              o.opened = m.classList.contains('active');
              closeModal('settingsModal');           // 走真实关闭路径
              setTimeout(function () {
                o.closed = !m.classList.contains('active') && !m.classList.contains('closing');
                // 再开一次再关，验证"关了还能开"（第二个关不掉的坑）
                openSettings();
                setTimeout(function () {
                  o.reopened = m.classList.contains('active');
                  closeModal('settingsModal');
                  setTimeout(function () {
                    o.reclosed = !m.classList.contains('active');
                    o.clean = !m.classList.contains('closing');
                    __probe(o);
                  }, 320);
                }, 220);
              }, 320);
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240); __probe(o) }
          }, 250);
        }, 600);
        return;
      }
      // --zx7shot：只截折叠态
      if (mode === 'zx7shot') {
        setTimeout(function () {
          try {
            var now = Date.now(), nl = String.fromCharCode(10);
            var rep = function (t, n) { var o = []; for (var i = 0; i < n; i++) o.push(t); return o.join('') };
            var long = ['## 第一节 环境准备', '', rep('先把目录建好，再谈别的，这一步最容易被跳过，但它决定后面三步顺不顺。', 26), '', '## 第二节 安装依赖', '', rep('依赖装完别忘了锁版本，否则下次重装会拿到一套完全不同的组合。', 26), '', '## 第三节 首次启动', '', rep('启动日志里看三行就够：端口、模型加载、健康检查。', 26), '', '## 第四节 常见问题', '', rep('多数问题出在端口被占用和防火墙，先看这两处再排查别的。', 26)].join(nl);
            sessions = [{ id: 'q0', title: '部署手册', timestamp: now, messages: [
              { id: 'q0a', role: 'user', content: '给我一份部署步骤', ts: now - 40000 },
              { id: 'q0b', role: 'ai', content: long, ts: now - 30000 }] }];
            currentSessionId = 'q0';
            renderSessionList();
            switchSession('q0');
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 200) }) }
        }, 800);
        return;
      }
      // --zx7：折叠 / 聚焦 / 键盘导航 / 倾斜 四合一
      if (mode === 'zx7') {
        setTimeout(function () {
          try {
            var now = Date.now(), nl = String.fromCharCode(10);
            var rep = function (t, n) { var o = []; for (var i = 0; i < n; i++) o.push(t); return o.join('') };
            var long = ['## 第一节 环境准备', '', rep('先把目录建好，再谈别的。', 30), '', '## 第二节 安装依赖', '', rep('依赖装完别忘了锁版本。', 30), '', '## 第三节 首次启动', '', rep('启动日志里看三行就够。', 30), '', '## 第四节 常见问题', '', rep('多数问题出在端口。', 30)].join(nl);
            sessions = [
              { id: 'f0', title: '第一条', timestamp: now, messages: [
                { id: 'f0a', role: 'user', content: '部署步骤', ts: now - 40000 },
                { id: 'f0b', role: 'ai', content: long, ts: now - 30000 }] },
              { id: 'f1', title: '第二条', timestamp: now - 60000, messages: [
                { id: 'f1a', role: 'user', content: '在吗', ts: now - 20000 }] }];
            currentSessionId = 'f0';
            renderSessionList();
            switchSession('f0');
            setTimeout(function () {
              var o = {};
              try {
                var mc = document.querySelector('#chatInner .msg.ai-msg');
                o.folded = mc.classList.contains('mfold');
                var bar = mc.parentNode.querySelector('.mfold-btn');
                o.barTxt = bar ? bar.textContent.replace(/\s+/g, ' ').trim().slice(0, 46) : null;
                o.preH = Math.round(mc.getBoundingClientRect().height);
                bar.click();
                o.afterH = Math.round(mc.getBoundingClientRect().height);
                o.btnTxt = bar.textContent.replace(/\s+/g, ' ').trim().slice(0, 12);
                window.zx7api.scanFolds();   /* 展开会重写按钮 innerHTML，补一次增强 */
                o.tocBtn = !!bar.querySelector('.zx-toc-btn');
                if (o.tocBtn) {
                  bar.querySelector('.zx-toc-btn').click();
                  var toc = mc.parentNode.querySelector('.zx-toc');
                  o.tocItems = toc ? toc.children.length : 0;
                  if (toc) toc.children[1].click();
                  o.anchored = document.querySelectorAll('.zx-anchored').length;
                }
                bar.click();
                o.refolded = mc.classList.contains('mfold');
                document.dispatchEvent(new KeyboardEvent('keydown', { key: 'E', ctrlKey: true, shiftKey: true, bubbles: true }));
                o.focusOn = document.body.classList.contains('zx-focus');
                o.badge = !!document.querySelector('.zx-focus-badge');
                o.sidebarT = getComputedStyle(document.getElementById('sidebar')).transform;
                document.dispatchEvent(new KeyboardEvent('keydown', { key: 'E', ctrlKey: true, shiftKey: true, bubbles: true }));
                o.focusOff = !document.body.classList.contains('zx-focus');
                o.noSearch = !document.querySelector('#globalSearchModal.active');
                o.sidCount = document.querySelectorAll('#historyList [data-sid]').length;
                o.sidList = Array.prototype.slice.call(document.querySelectorAll('#historyList [data-sid]')).map(function (x) { return x.getAttribute('data-sid') });
                try { window.zx7api.stepSession(-1) } catch (e) { o.navErr = String(e) }
                o.afterNav = (document.querySelector('#historyList .history-item.active:last-of-type') || document.querySelector('#historyList .history-item.active') || {}).getAttribute ?
                  (document.querySelector('#historyList .history-item.active:last-of-type') || document.querySelector('#historyList .history-item.active')).getAttribute('data-sid') : null;
                o.toast = !!document.querySelector('.zx-switch-toast');
                o.tiltY = (function () {
                  var card = document.createElement('div');
                  card.className = 'pl-card';
                  card.style.cssText = 'position:absolute;left:-999px;top:0;width:120px;height:80px;';
                  document.body.appendChild(card);
                  window.zx7api.scanTilt();
                  var r = card.getBoundingClientRect();
                  card.dispatchEvent(new PointerEvent('pointermove', { clientX: r.left + r.width * 0.8, clientY: r.top + r.height * 0.3, bubbles: true }));
                  var v = card.style.getPropertyValue('--tyy');
                  var tagged = card.hasAttribute('data-tilt');
                  card.remove();
                  return v + ' / tagged=' + tagged;
                })();
                o.spBar = !!document.querySelector('#chatHistory .zx-scroll-progress');
              } catch (e) { o.err = String(e && e.stack || e).slice(0, 300) }
              __probe(o);
            }, 600);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 800);
        return;
      }
      // --zx7sel：划选统计徽标
      if (mode === 'zx7sel') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [{ id: 's0', title: '选中统计', timestamp: now, messages: [
              { id: 's0a', role: 'user', content: '帮我看看这段话', ts: now - 20000 },
              { id: 's0b', role: 'ai', content: '这是一段用来划选的示例文字，包含一些 English words 混在中间，看看计数对不对。', ts: now - 10000 }] }];
            currentSessionId = 's0';
            renderSessionList();
            switchSession('s0');
            setTimeout(function () {
              var o = {};
              try {
                var target = document.querySelector('.msg-container.ai .msg p, .msg-container.ai .msg');
                var tn = null;
                (function find(node) {
                  for (var i = 0; i < node.childNodes.length; i++) {
                    var c = node.childNodes[i];
                    if (c.nodeType === 3 && c.textContent.trim().length > 10) { tn = c; return }
                    if (c.nodeType === 1) find(c);
                    if (tn) return;
                  }
                })(target);
                var rng = document.createRange();
                rng.selectNodeContents(tn);
                var sel = window.getSelection();
                sel.removeAllRanges();
                sel.addRange(rng);
                showSelFloat(400, 300);
                var f = document.getElementById('selFloat');
                o.shown = f.classList.contains('show');
                o.stat = (f.querySelector('.zx-sel-stat') || {}).textContent;
              } catch (e) { o.err = String(e && e.stack || e).slice(0, 260) }
              __probe(o);
            }, 500);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 700);
        return;
      }
      // --zxthink3：三种脏思考标签都要被剥干净（真实事故回归）
      if (mode === 'zxthink3') {
        setTimeout(function () {
          try {
            var now = Date.now(), nl = String.fromCharCode(10);
            var inner = '第一步：拆问题。' + nl + '第二步：选方案。';
            var mk = function (id, content) {
              return { id: id, role: 'ai', content: content, ts: now - 20e3 };
            };
            sessions = [{ id: 'w0', title: '脏标签回归', timestamp: now, messages: [
              { id: 'w0u', role: 'user', content: '你好', ts: now - 30e3 },
              mk('w0a', '<think>' + inner + '</think>' + nl + nl + '你好！很高兴见到你。'),
              mk('w0b', 'think>' + 'Thinking Process:' + nl + '1. 分析' + nl + '2. 输出' + nl + '</think>' + nl + '你好！我是你的助手。'),
              mk('w0c', '<think>模型忘了闭合，一直想到最后')] }];
            currentSessionId = 'w0';
            renderSessionList();
            switchSession('w0');
            setTimeout(function () {
              var o = {};
              var rows = document.querySelectorAll('#chatInner .msg-container.ai');
              o.rows = rows.length;
              o.texts = [];
              for (var i = 0; i < rows.length; i++) {
                var el = rows[i].querySelector('.msg-content') || rows[i].querySelector('.msg');
                o.texts.push(el ? el.textContent.slice(0, 40) : null);
              }
              // 泄漏判据：正文（去掉思考块本身）里不许再出现 think 标记或思考内容
              o.leak = (function () {
                var bad = false;
                for (var i = 0; i < rows.length; i++) {
                  var el = rows[i].querySelector('.msg-content') || rows[i].querySelector('.msg');
                  if (!el) continue;
                  var clone = el.cloneNode(true);
                  var tb = clone.querySelectorAll('.thinking');
                  for (var j = 0; j < tb.length; j++) tb[j].remove();
                  var txt = clone.textContent || '';
                  if (/think>|<think>|Thinking Process|模型忘了闭合/.test(txt)) bad = true;
                }
                return bad;
              })();
              o.bodies = [];
              for (var k = 0; k < rows.length; k++) {
                var el2 = rows[k].querySelector('.msg-content') || rows[k].querySelector('.msg');
                if (!el2) continue;
                var c2 = el2.cloneNode(true);
                var t2 = c2.querySelectorAll('.thinking');
                for (var m = 0; m < t2.length; m++) t2[m].remove();
                o.bodies.push((c2.textContent || '').trim().slice(0, 24));
              }
              o.thinkCount = document.querySelectorAll('#chatInner .thinking').length;
              __probe(o);
            }, 450);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 700);
        return;
      }
      // --zxthink2：历史消息里的 <think> 标签（老路径也要能折）
      if (mode === 'zxthink2') {
        setTimeout(function () {
          try {
            var now = Date.now(), nl = String.fromCharCode(10);
            var think = ['先看入口：sendMessage 里先 buildContext，再 selectTools。',
                         '第二步会读本地工具表，空表就退化成纯对话。',
                         '失败分支只打了 console.error，没有回滚 queue。'].join(nl);
            var content = '<think>' + think + '</think>' + nl + nl + '结论：先补 queue 回滚，再看工具表为空的分支。';
            sessions = [{ id: 'k8', title: '历史思考', timestamp: now, messages: [
              { id: 'k8a', role: 'user', content: '帮我看看这段', ts: now - 30e3 },
              { id: 'k8b', role: 'ai', content: content, ts: now - 20e3 }] }];
            currentSessionId = 'k8';
            renderSessionList();
            switchSession('k8');
            setTimeout(function () {
              var t = document.querySelector('.thinking');
              var o = {};
              if (t) {
                o.cls = t.className;
                o.lab = (t.querySelector('.tk-txt') || {}).textContent;
                o.bodyLen = (t.querySelector('.think-body') || {}).textContent.length;
                o.hidden = getComputedStyle(t.querySelector('.think-body')).display === 'none';
                t.click();
                setTimeout(function () {
                  o.afterClick = getComputedStyle(t.querySelector('.think-body')).display;
                  __probe(o);
                }, 120);
              } else { __probe({ t: null }); }
            }, 400);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 700);
        return;
      }
      // --zxcode：长代码块折叠 + 横向溢出渐隐
      if (mode === 'zxcode') {
        setTimeout(function () {
          try {
            var now = Date.now(), nl = String.fromCharCode(10);
            var code = ['function walk(dir, out) {', '  out = out || [];'];
            for (var i = 0; i < 34; i++) code.push('  step' + i + '(dir, out);   // 第 ' + (i + 3) + ' 行，用来看折叠是否生效');
            code.push('  return out;', '}');
            var body = '## 遍历目录' + nl + nl + '```js' + nl + code.join(nl) + nl + '```' + nl + nl + '上面这段会折起来。';
            sessions = [{ id: 'k9', title: '代码块', timestamp: now, messages: [
              { id: 'k9a', role: 'user', content: '看下这段', ts: now - 30e3 },
              { id: 'k9b', role: 'ai', content: body, ts: now - 20e3 }] }];
            currentSessionId = 'k9';
            renderSessionList();
            switchSession('k9');
            setTimeout(function () {
              var cb = document.querySelector('.code-block');
              var o = {};
              if (cb) {
                o.folded = cb.classList.contains('folded');
                o.moreTxt = (cb.querySelector('.zx-more') || {}).textContent;
                o.over = cb.classList.contains('overflowing');
                var pre = cb.querySelector('pre');
                o.preH = pre ? Math.round(pre.getBoundingClientRect().height) : null;
                var b = cb.querySelector('.zx-more');
                if (b) { b.click(); o.afterH = Math.round(pre.getBoundingClientRect().height); o.afterTxt = b.textContent; }
              }
              __probe(o);
            }, 500);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 700);
        return;
      }
      // --zxgal2：滚到空态与读数区
      if (mode === 'zxgal2') {
        setTimeout(function () {
          try { openSettings() } catch (e) { __probe({ err: e }); return }
          setTimeout(function () {
            var btn = document.querySelector('.settings-tabs button[data-tab="zxw"]');
            if (btn) btn.click();
            setTimeout(function () {
              var g = document.querySelector('#tab-zxw .zxg2-empties');
              var sc = document.querySelector('#settingsModal .modal-content');
              if (g && sc) {
                sc.style.scrollBehavior = 'auto';
                sc.scrollTop = g.getBoundingClientRect().top - sc.getBoundingClientRect().top + sc.scrollTop - 90;
              }
              __probe({ top: sc ? Math.round(sc.scrollTop) : null });
            }, 500);
          }, 400);
        }, 700);
        return;
      }
      // --zxgal：滚到视觉工坊底部的状态矩阵
      if (mode === 'zxgal') {
        setTimeout(function () {
          try { openSettings() } catch (e) { __probe({ err: 'openSettings: ' + e }); return }
          setTimeout(function () {
            var btn = document.querySelector('.settings-tabs button[data-tab="zxw"]');
            if (btn) btn.click();
            setTimeout(function () {
              var sc = document.querySelector('#settingsModal .modal-content');
              var g = document.querySelector('#tab-zxw .zxg2');
              var o = {};
              if (sc && g) {
                var el = g.parentElement, found = null;
                while (el && el !== document.body) {
                  var cs = getComputedStyle(el);
                  if (el.scrollHeight > el.clientHeight + 4 &&
                      (cs.overflowY === 'auto' || cs.overflowY === 'scroll')) { found = el; break }
                  el = el.parentElement;
                }
                o.scroller = found ? (found.className || found.id) : null;
                if (found) {
                  found.style.scrollBehavior = 'auto';
                  found.scrollTop = g.getBoundingClientRect().top - found.getBoundingClientRect().top + found.scrollTop - 12;
                  o.scrollTop = Math.round(found.scrollTop);
                }
                o.scrollable = sc.scrollHeight > sc.clientHeight;

                var r = g.getBoundingClientRect();
                o.galTop = Math.round(r.top);
                o.galH = Math.round(r.height);
              }
              __probe(o);
            }, 500);
          }, 400);
        }, 700);
        return;
      }
      // --zxthink：思考中的那个小胶囊（上一版被嫌红，这里做对比）
      if (mode === 'zxthink') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [{ id: 't0', title: '思考块', timestamp: now, messages: [
              { id: 't1', role: 'user', content: '帮我梳理一下这个模块的调用链', ts: now - 60e3 },
              { id: 't2', role: 'ai', content: '', ts: now - 50e3 }] }];
            currentSessionId = 't0';
            renderSessionList();
            switchSession('t0');
            setTimeout(function () {
              var box = document.querySelector('.msg-container.ai .msg-content') ||
                        document.querySelector('.ai-msg');
              if (!box) { __probe({ err: 'no ai box' }); return }
              var d = document.createElement('div');
              d.className = 'thinking thinking-live';
              d.innerHTML = '<div class="think-toggle"><span class="tk-txt">深度思考中</span><i class="tk-chev"></i></div><div class="think-body"></div>';
              box.insertBefore(d, box.firstChild);
              var c = document.createElement('span');
              c.className = 'stream-caret';
              box.appendChild(c);
              // 再放一个"已展开、有内容"的思考块，验证正文排版
              var d2 = document.createElement('div');
              d2.className = 'thinking';
              d2.innerHTML = '<div class="think-toggle"><span class="tk-txt">深度思考 · 186 字</span><i class="tk-chev"></i></div>' +
                '<div class="think-body">' + [
                  '先看调用链：入口在 sendMessage，往下依次是 buildContext、selectTools、streamChat。',
                  '其中 selectTools 会读 ctxTools，如果工具列表为空就会退化成纯对话。',
                  '再看失败分支：网络错误只写了 console.error，没有回滚 queue，所以下次发送会带上旧内容。'
                ].join(String.fromCharCode(10)) + '</div>';
              box.appendChild(d2);
              var o = {};
              var tg = d.querySelector('.think-toggle');
              var cs = getComputedStyle(tg);
              o.pillH = Math.round(tg.getBoundingClientRect().height);
              o.col = cs.color;
              o.radius = cs.borderRadius;
              o.txtCol = getComputedStyle(d.querySelector('.tk-txt')).color;
              o.caretW = Math.round(c.getBoundingClientRect().width);
              o.caretOpacity = getComputedStyle(c).opacity;
              setTimeout(function () {
                o.caretOpacity2 = getComputedStyle(c).opacity;
                __probe(o);
              }, 260);
            }, 500);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 700);
        return;
      }
      // --zxbtn：弹窗按钮的改造是否安全（尺寸 / 溢出 / 变体）
      if (mode === 'zxbtn') {
        setTimeout(function () {
          try { plOpen() } catch (e) { __probe({ err: 'plOpen: ' + e }); return }
          setTimeout(function () {
            var o = {};
            try {
              var btns = document.querySelectorAll('#promptLibModal .zx-b');
              o.n = btns.length;
              var hs = [], ov = 0, kinds = {};
              for (var i = 0; i < btns.length; i++) {
                var b = btns[i];
                hs.push(Math.round(b.getBoundingClientRect().height));
                if (b.scrollWidth > b.clientWidth + 1) ov++;
                var k = b.className.split(' ').filter(function (c) { return c.indexOf('zx-b--') === 0 });
                for (var j = 0; j < k.length; j++) kinds[k[j]] = true;
              }
              o.heights = hs;
              o.overflow = ov;
              o.kinds = Object.keys(kinds);
              o.modalOpen = document.getElementById('promptLibModal').classList.contains('active');
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 500);
        }, 500);
        return;
      }
      // --zxw：视觉工坊面板（设置里新长出来的那一页）
      if (mode === 'zxw') {
        setTimeout(function () {
          try { openSettings() } catch (e) { __probe({ err: 'openSettings: ' + e }); return }
          setTimeout(function () {
            var o = {};
            try {
              var btn = document.querySelector('.settings-tabs button[data-tab="zxw"]');
              o.tabBtn = !!btn;
              if (btn) btn.click();
              var pane = document.getElementById('tab-zxw');
              o.paneOn = !!(pane && pane.classList.contains('active'));
              o.sections = document.querySelectorAll('#tab-zxw .zxw-sec').length;
              o.gallery = document.querySelectorAll('#tab-zxw .zxg-sec').length;
              o.sliders = document.querySelectorAll('#tab-zxw [data-zxr]').length;
              o.bodyClass = document.body.className;
              o.zxIn = getComputedStyle(document.documentElement).getPropertyValue('--zx-in').trim();
              var it = document.querySelector('#tab-zxw [data-zxr="intensity"]');
              if (it) { it.value = '0'; it.dispatchEvent(new Event('input', { bubbles: true })); }
              o.calm = document.body.classList.contains('zx-calm');
              o.zxIn0 = getComputedStyle(document.documentElement).getPropertyValue('--zx-in').trim();
              var rd = document.querySelector('#tab-zxw [data-zxr="radius"]');
              if (rd) { rd.value = '0'; rd.dispatchEvent(new Event('input', { bubbles: true })); }
              o.radius0 = getComputedStyle(document.documentElement).getPropertyValue('--radius-md').trim();
              if (it) { it.value = '1'; it.dispatchEvent(new Event('input', { bubbles: true })); }
              if (rd) { rd.value = '1'; rd.dispatchEvent(new Event('input', { bubbles: true })); }
              o.restored = !document.body.classList.contains('zx-calm');
              o.radiusBack = getComputedStyle(document.documentElement).getPropertyValue('--radius-md').trim();
              var nav = document.querySelector('#tab-zxw .zxg-nav button[data-c="btn"]');
              if (nav) nav.click();
              o.oneCat = document.querySelectorAll('#tab-zxw .zxg-sec').length;
              o.gal2 = (function () {
                var g = document.querySelector('#tab-zxw .zxg2');
                if (!g) return null;
                return {
                  groups: g.querySelectorAll('.zxg2-grp').length,
                  cells: g.querySelectorAll('.zxg2-cell').length,
                  empties: g.querySelectorAll('.zxg2-empty').length,
                  metrics: g.querySelectorAll('.zxg2-metrics > div').length,
                  btns: g.querySelectorAll('.zx-b').length,
                  toggles: g.querySelectorAll('.toggle').length
                };
              })();
              o.seg = (function () {
                var g = document.querySelector('#tab-zxw .zxw-seg');
                if (!g) return null;
                var r = g.getBoundingClientRect();
                var bs = g.querySelectorAll('button');
                var sum = 0;
                for (var i = 0; i < bs.length; i++) sum += bs[i].getBoundingClientRect().width;
                return { gw: Math.round(r.width), sum: Math.round(sum), n: bs.length, ctlW: Math.round(g.parentElement.getBoundingClientRect().width) };
              })();
              o.btnsInGallery = document.querySelectorAll('#tab-zxw .zxg-sec .zx-b').length;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 300) }
            __probe(o);
          }, 500);
        }, 500);
        return;
      }
      // --zxchat：精修后的聊天界面（气泡 / 代码块 / 引用 / 列表）
      if (mode === 'zxchat') {
        setTimeout(function () {
          try {
            var now = Date.now();
            var body = [
              '## 改法',
              '',
              '把写死的值换成 environment 读取，缺省值留在配置文件里：',
              '',
              '```js',
              'const port = Number(process.env.PORT || 8080);',
              'const host = process.env.HOST || "127.0.0.1";',
              '```',
              '',
              '还有两处值得顺手处理：',
              '',
              '- 端口没有校验范围',
              '- 缺省值写了两份',
              '',
              '> 如果部署在容器里，记得把这两个变量写进 compose 文件。'
            ].join(String.fromCharCode(10));
            sessions = [{ id: 'z0', title: '精修后的样子', timestamp: now, messages: [
              { id: 'z1', role: 'user', content: '帮我把这段配置改成从环境变量读，顺便看看有没有别的问题', ts: now - 600e3 },
              { id: 'z2', role: 'ai', content: body, ts: now - 540e3 }] }];
            currentSessionId = 'z0';
            renderSessionList();
            switchSession('z0');
            setTimeout(function () {
              var o = {};
              ['.chat-area','#chatInner','.msg-container.ai','.ai-msg','.msg-content','.code-block','.code-block pre','blockquote'].forEach(function (sel) {
                var e = document.querySelector(sel);
                if (!e) { o[sel] = null; return }
                var r = e.getBoundingClientRect();
                o[sel] = [Math.round(r.left), Math.round(r.width)];
              });
              __probe(o);
            }, 400);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 260) }) }
        }, 700);
        return;
      }
      // --n20card：浮卡带「图 N / 工具 N」读数的样子
      if (mode === 'n20card') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [
              { id: 'c0', title: '配图与工具都用过的会话', timestamp: now, opens: 5,
                lastOpen: now - 3600e3, toolRuns: 7, messages: [
                  { id: 'c1', role: 'user', content: '按这个风格再画两张', ts: now - 7200e3,
                    images: ['x1.png', 'x2.png'] },
                  { id: 'c2', role: 'ai', content: '两张已经生成，风格跟上一张一致', ts: now - 7100e3 },
                  { id: 'c3', role: 'user', content: '顺便把文件里的配置改一下', ts: now - 3600e3 },
                  { id: 'c4', role: 'ai', content: '改好了，读的是环境变量', ts: now - 3500e3 }] },
              { id: 'c9', title: '纯聊天（没有图也没有工具）', timestamp: now - 86400e3, messages: [
                { id: 'd1', role: 'user', content: '随便聊聊', ts: now - 86400e3 }] }];
            currentSessionId = 'c9';
            renderSessionList();
            var item = document.querySelector('#historyList .history-item[data-sid="c0"]');
            scardShow('c0', item);
            var b = document.querySelector('#sessCard [data-sc="go"]');
            if (b) b.blur();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 900);
        return;
      }
      // --n20lib：模板库分类条（新分类要能点、卡片要能筛）
      if (mode === 'n20lib') {
        setTimeout(function () {
          try {
            plOpen();
            setTimeout(function () {
              var c = document.querySelector('#plChips .pl-chip[onclick*="运营"]');
              if (c) c.click();
            }, 120);
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 240) }) }
        }, 700);
        return;
      }
      // --n19rev：19 轮的回顾钉住高亮，单独留一张图给眼睛看。
      if (mode === 'n19rev') {
        setTimeout(function () {
          try {
            var now = Date.now();
            sessions = [{ id: 'r0', title: '钉住的样子', timestamp: now, messages: [
              { id: 'a1', role: 'user', content: '这段配置要存进 env，别写死在代码里', ts: now - 300e3, pin: true },
              { id: 'a2', role: 'ai', content: '好，改成从 environment 读，缺省值放 config 里', ts: now - 280e3 },
              { id: 'a3', role: 'user', content: '顺便把打包脚本也补一条', ts: now - 200e3 },
              { id: 'a4', role: 'ai', content: '打包脚本已补：build.sh 里加了 --clean', ts: now - 180e3, pin: true },
              { id: 'a5', role: 'user', content: '嗯，跑通了', ts: now - 60e3 }] }];
            currentSessionId = 'r0';
            revOpen();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }) }
        }, 700);
        return;
      }
      // --setsearch：设置搜索。搜「主题」-> 应有结果且都在界面外观页；跳转后 tab 要切过去。
      if (mode === 'setsearch') {
        setTimeout(function () {
          try { openSettings() } catch (e) { __probe({err:'openSettings: '+e}); return }
          setTimeout(function () {
            var o = {};
            try {
              var inp = document.getElementById('setSearchInput');
              inp.value = '主题'; ssQuery('主题');
              o.popOn = document.getElementById('ssPop').classList.contains('on');
              o.items = document.querySelectorAll('#ssPop .ss-item').length;
              o.firstTab = (function(){ var t = document.querySelector('#ssPop .ss-item .tab');
                return t ? t.textContent : null })();
              // 跳转到第一项
              var it = document.querySelector('#ssPop .ss-item');
              if (it) it.click();
              setTimeout(function () {
                try {
                  o.activeTab = (function(){
                    var b = document.querySelector('.settings-tabs button.active');
                    return b ? b.getAttribute('data-tab') : null })();
                  o.flash = document.querySelectorAll('#settingsModal .ss-flash').length;
                  // 再搜一个只在模型参数页的词
                  inp.value = '重复惩罚'; ssQuery('重复惩罚');
                  o.tempFirst = (function(){ var t = document.querySelector('#ssPop .ss-item .t');
                    return t ? t.textContent.slice(0, 12) : null })();
                  inp.value = '不存在的设置xyz'; ssQuery('不存在的设置xyz');
                  o.empty = document.querySelectorAll('#ssPop .ss-item').length;
                  ssReset();
                  o.popClosed = !document.getElementById('ssPop').classList.contains('on');
                } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
                __probe(o);
              }, 260);
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240); __probe(o) }
          }, 320);
        }, 800);
        return;
      }
      // --diff：消息对比。两条一半相同的回复 -> 差异行数、折叠展开、交换。
      if (mode === 'diff') {
        setTimeout(function () {
          try {
            var same = [];
            for (var si = 0; si < 9; si++) same.push('第 ' + (si + 1) + ' 行两边都有，内容完全一致');
            var a = same.slice(0, 8).concat(['左版独有的结论：HNSW 更适合低延迟']).concat(same.slice(8));
            var b = same.slice(0, 8).concat(['右版独有的结论：IVF 更省内存', '右版补充的第二行']).concat(same.slice(8));
            sessions = [{ id: 'd1', title: '对比演示', timestamp: Date.now(),
              messages: [{ id: 'da', role: 'assistant', ts: Date.now(), content: a.join('\n') },
                         { id: 'db', role: 'assistant', ts: Date.now(), content: b.join('\n') }] }];
            currentSessionId = 'd1';
            dfPick('da');   // 第一条 -> 左版
            dfPick('db');   // 第二条 -> 右版并自动打开
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.sideA = (document.getElementById('dfSideA') || {}).textContent;
              o.sim = (document.getElementById('dfSim') || {}).textContent;
              o.del = (document.getElementById('dfDel') || {}).textContent;
              o.add = (document.getElementById('dfAdd') || {}).textContent;
              o.lines = document.querySelectorAll('#dfBody .df-line').length;
              o.fold = document.querySelectorAll('#dfBody .df-line.fold').length;
              o.foldTxt = (document.querySelector('#dfBody .df-line.fold') || {}).textContent;
              var f = document.querySelector('#dfBody .df-line.fold');
              if (f) { f.click(); o.hidShown = (function(){
                  var n = 0, x = f.nextElementSibling;
                  while (x && x.classList.contains('hid')) { n++; x = x.nextElementSibling }
                  return n; })();
                o.firstShown = f.nextElementSibling ? f.nextElementSibling.style.display : null; }
              dfSwap();
              o.afterSwapA = (document.getElementById('dfSideA') || {}).textContent.slice(0, 14);
              dfClear();
              o.afterClear = document.querySelectorAll('#dfBody .df-empty').length;
              // 截图要看的是"有内容"的样子，把对比装回去
              dfPick('da'); dfPick('db'); dfRender();
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --fw：高频词。喂几段重复用词的对话，看排序、点击跳全局搜索。
      if (mode === 'fw') {
        setTimeout(function () {
          try {
            var msgs = [];
            for (var i = 0; i < 6; i++) {
              msgs.push({ id: 'u' + i, role: 'user', ts: Date.now(),
                          content: '向量数据库的索引结构怎么选？HNSW 和 IVF 的性能差异' });
              msgs.push({ id: 'a' + i, role: 'assistant', ts: Date.now(),
                          content: '向量数据库的索引：HNSW 查询快、内存大；IVF 省内存、召回略低。数据量大先用 IVF，延迟敏感再换 HNSW。' });
            }
            sessions = [{ id: 'w1', title: '词频演示', timestamp: Date.now(), messages: msgs }];
            currentSessionId = 'w1';
            fwOpen();
          } catch (e) { __probe({ err: String(e && e.stack || e).slice(0, 300) }); return }
          setTimeout(function () {
            var o = {};
            try {
              o.stat = (document.getElementById('fwStat') || {}).textContent;
              var ws = document.querySelectorAll('#fwCloud .fw-w');
              o.words = ws.length;
              o.top3 = (function(){ var a = [];
                for (var i = 0; i < Math.min(3, ws.length); i++) a.push(ws[i].textContent);
                return a })();
              var w0 = ws[0];
              o.maxFont = w0 ? getComputedStyle(w0).fontSize : null;
              if (w0) w0.click();
              o.gsVal = (document.getElementById('gsInput') || {}).value;
              o.gsItems = document.querySelectorAll('#gsResults .gs-item').length;
              fwScope('mine');
              o.mineWords = document.querySelectorAll('#fwCloud .fw-w').length;
            } catch (e) { o.err = String(e && e.stack || e).slice(0, 240) }
            __probe(o);
          }, 700);
        }, 800);
        return;
      }
      // --focus：专注模式 + 右侧时间轴。量正文宽度、侧栏是否真收掉、刻度数对不对。
      if (mode === 'focus') {
        setTimeout(function () {
          try {
            var ci = document.getElementById('chatInner');
            ci.innerHTML = '';
            for (var i = 0; i < 6; i++) {
              renderMessage('user', '第 ' + (i+1) + ' 个问题：这段配置为什么改了没生效？', 'fu'+i, {ts: Date.now()});
              renderMessage('assistant',
                '先看加载顺序。`config.json` 在启动时读一次，之后改文件不会热更新，需要重启服务。\n\n'
                + '```python\nfrom pathlib import Path\ncfg = json.loads(Path("config.json").read_text("utf-8"))\nprint(cfg.get("n_ctx"))\n```\n\n'
                + '如果 `n_ctx` 还是旧值，先确认进程确实重启过，再看端口有没有被别的实例占着。',
                'fa'+i, {ts: Date.now()});
            }
            ztToggle(true);
          } catch (e) { __probe({err:String(e && e.stack || e).slice(0,400)}); return }
          setTimeout(function () {
            var o = {};
            try {
              o.focus = document.body.classList.contains('focus-mode');
              var ci = document.getElementById('chatInner');
              o.innerW = ci ? Math.round(ci.getBoundingClientRect().width) : null;
              var sb = document.getElementById('sidebar');
              o.sidebar = sb ? getComputedStyle(sb).display : null;
              o.rail = document.querySelectorAll('#tlRail .tl-tick').length;
              o.userTicks = document.querySelectorAll('#tlRail .tl-tick.u').length;
              o.act = document.querySelectorAll('#tlRail .tl-tick.act').length;
              // 无鼠标环境 :hover 永远不成立，强制点亮才能在截图里看到刻度
              var _rrv = document.getElementById('tlRail');
              if (_rrv) _rrv.style.opacity = '1';
              var _ol = document.getElementById('outline');
              if (_ol) { var _olr = _ol.getBoundingClientRect();
                o.outlineX = Math.round(_olr.left); o.outlineW = Math.round(_olr.width); }
              o.railTop = (document.getElementById('tlRail') || {}).offsetTop;
              o.railH = (document.getElementById('tlRail') || {}).offsetHeight;
              o.hint = (document.getElementById('ztHint') || {}).className;
              var rr = document.getElementById('tlRail');
              if (rr) {
                var cs = getComputedStyle(rr);
                var rc = rr.getBoundingClientRect();
                var k0 = rr.firstElementChild, kl = rr.lastElementChild;
                o.railCs = {pos:cs.position, w:Math.round(rc.width), h:Math.round(rc.height),
                  x:Math.round(rc.left), y:Math.round(rc.top),
                  jc:cs.justifyContent, disp:cs.display, border:cs.borderTopWidth,
                  bg:cs.backgroundColor, right:cs.right};
                o.kidRect = k0 ? [Math.round(k0.getBoundingClientRect().top), kl ? Math.round(kl.getBoundingClientRect().top) : -1] : null;
                o.firstKidCls = k0 ? k0.className + '|' + getComputedStyle(k0).height : null;
              }
              var tt = document.getElementById('tlTip');
              if (tt) { var tc = tt.getBoundingClientRect();
                o.tip = {cls:tt.className, op:getComputedStyle(tt).opacity,
                  x:Math.round(tc.left), y:Math.round(tc.top), w:Math.round(tc.width), h:Math.round(tc.height)}; }
            } catch (e) { o.err = String(e).slice(0,200) }
            __probe(o);
          }, 900);
        }, 820);
        return;
      }
      if (mode === 'models') {
        // 复现「列表里两个 ✓」：云端开着时，本地模型 + 云端模型同时被判成当前
        MODEL_LIST = [
          {id:'auto:g', label:'GPT-OSS-20B-Uncensored', desc:'自动发现 · 11.3 GB',
           model:'GPT-OSS-20B-Uncensored.gguf', active:false, src:'auto'},
          {id:'auto:q', label:'Qwen3.8-27B', desc:'自动发现 · 16.7 GB',
           model:'Qwen3.8-27B.gguf', active:false, src:'auto'},
          {id:'cloud:p1:deepseek-flash', label:'deepseek-flash',
           desc:'当前在用 · 云端 · DeepSeek', model:'deepseek-flash', active:true, src:'cloud'},
          {id:'cloud:p1:deepseek-v4-pro', label:'deepseek-v4-pro',
           desc:'云端 · DeepSeek', model:'deepseek-v4-pro', active:false, src:'cloud'}
        ];
        MODEL_META = {dir:'C:\\models', currentExists:true, scanned:8};
        var _ofm = window.fetch;
        window.fetch = function(u, o2){
          try{
            if(String(u).indexOf('/api/models') >= 0){
              return Promise.resolve(new Response(JSON.stringify(
                {ok:true, models:MODEL_LIST, current:'GPT-OSS-20B-Uncensored.gguf',
                 current_exists:true, dir:'C:\\models', scanned:8, cloud_enabled:true}),
                {status:200, headers:{'Content-Type':'application/json'}}));
            }
          }catch(e){}
          return _ofm.apply(window, arguments);
        };
        renderModels(); updateModelBtn();
        var mp = document.getElementById('modelPop'); if (mp) mp.classList.add('show');
        var pre = document.createElement('pre'); pre.id = 'probe';
        setTimeout(function(){
          var items = document.querySelectorAll('#modelPop .model-item');
          var acts = [];
          items.forEach(function(it){
            if(it.className.indexOf('active') >= 0)
              acts.push((it.querySelector('.mi-name') || {}).textContent);
          });
          pre.textContent = JSON.stringify({
            items: items.length,
            active: acts,
            btn: (document.getElementById('modelBtnName') || {}).textContent,
            btnCls: (document.getElementById('modelBtn') || {}).className
          });
        }, 1600);
        pre.style.display = 'none'; document.body.appendChild(pre);
        return;
      }
      if (mode === 'avatar') {
        // 复现「头像加载失败」：启动时 zx_profile 里存的是脏数据（头像空串 + 未命名用户）
        var el = document.getElementById('userAvatar');
        var pre = document.createElement('pre'); pre.id = 'probe';
        setTimeout(function(){
          pre.textContent = JSON.stringify({
            srcHead: el.src.slice(0, 34),
            isImg: /^data:image\//.test(el.src),
            naturalW: el.naturalWidth,
            name: document.getElementById('userName').textContent,
            stored: (localStorage.getItem('zx_profile') || '').slice(0, 90)
          });
        }, 1400);
        pre.style.display = 'none'; document.body.appendChild(pre);
        return;
      }
      if (mode === 'halo') {
        // 静态背景自检：真实渲染的 HALOFLUX 画面压在最底层，聊天界面浮在上面
        try{
          settings.haloBg='halo_deck_a.png'; settings.haloBgBright=0.55;
          settings.haloBgBlur=2; settings.haloBgTrans=true;
          haloBgApply();
          var ci=document.getElementById('chatInner');
          if(ci){
            [['user','这个视觉效果能不能做成我界面真正的背景？'],
             ['ai','能。这是 HALOFLUX 真实渲染出来的 1920×1080 画面，压在界面最底层，不跑动画、不占显卡。']]
            .forEach(function(p){
              var d=document.createElement('div');
              d.className='msg '+(p[0]==='user'?'user':'ai');
              d.innerHTML='<div class="bubble">'+p[1]+'</div>';
              d.style.cssText='margin:10px 0;padding:0 4px;'+(p[0]==='user'?'text-align:right':'');
              var b=d.firstChild;
              b.style.cssText='display:inline-block;max-width:72%;padding:9px 13px;border-radius:12px;'
                +'background:'+(p[0]==='user'?'var(--accent)':'var(--bg-elevated,#262930)')+';'
                +'color:'+(p[0]==='user'?'#fff':'var(--text-primary)')+';font-size:15px;line-height:1.6';
              ci.appendChild(d);
            });
          }
          var el=document.getElementById('haloBg');
          var info={on:el?el.classList.contains('on'):null,
                    img:el?el.style.backgroundImage.slice(0,60):null,
                    bodyCls:document.body.classList.contains('halo-bg-on'),
                    z:el?getComputedStyle(el).zIndex:null,
                    op:el?el.style.opacity:null, filter:el?el.style.filter:null};
          var sb=document.querySelector('.sidebar'), tb=document.querySelector('.top-bar');
          info.sidebarBg=sb?getComputedStyle(sb).backgroundColor:null;
          info.topbarBg=tb?getComputedStyle(tb).backgroundColor:null;
          info.bodyBg=getComputedStyle(document.body).backgroundColor;
          var pre=document.createElement('pre'); pre.id='probe';
          pre.textContent=JSON.stringify(info); pre.style.display='none';
          document.body.appendChild(pre);
        }catch(e){ console.warn(e); }
        return;
      }
      if (mode === 'frame') {
        // 自绘标题栏自检：模拟无边框运行（URL 带 win=fr）
        try{
          document.body.classList.add('frameless');
          var pre=document.createElement('pre'); pre.id='probe';
          setTimeout(function(){
            var wb=document.getElementById('winbar');
            var cs=wb?getComputedStyle(wb):null;
            var g=document.getElementById('wbG');
            var r=document.getElementById('wbR');
            var b=document.getElementById('wbB');
            var sb=document.querySelector('.sidebar');
            pre.textContent=JSON.stringify({
              display:cs?cs.display:null, h:cs?cs.height:null, pos:cs?cs.position:null,
              z:cs?cs.zIndex:null, bodyPadTop:getComputedStyle(document.body).paddingTop,
              btns:wb?wb.querySelectorAll('.wb-btn').length:0,
              title:wb?wb.querySelector('.wb-title').textContent:null,
              grip:g?getComputedStyle(g).display:null,
              edgeR:r?getComputedStyle(r).display:null,
              edgeB:b?getComputedStyle(b).display:null,
              sidebarTop:sb?Math.round(sb.getBoundingClientRect().top):null,
              winfrParam:/(^|[?&])win=fr([&#]|$)/.test(location.search),
              dblFn:(typeof winBarDblClick),
              dragCls:wb?wb.classList.contains('pywebview-drag-region'):null
            });
          },400);
          pre.style.display='none'; document.body.appendChild(pre);
        }catch(e){ console.warn(e); }
        return;
      }
      if (mode === 'cockpitmulti') {
        // 复现并验证「多轮智能体」场景：第 1 轮模型只吐工具调用、正文为空，
        // 第 2 轮才真正开始写答案。以前第 2 轮完全没接驾驶舱钩子，
        // 中间那块会一直停在「等待首个 token…」。
        try{
          cockpitToggle(true);
          ckBegin();
          setTimeout(function(){ ckTool('list_dir','path=C:\\zenith\\workspace'); }, 120);
          setTimeout(function(){ ckToolEnd('list_dir',true); }, 420);
          setTimeout(function(){ ckTool('read_file','path=story.md'); }, 460);
          setTimeout(function(){ ckToolEnd('read_file',true); }, 760);
          var _S=('## 美国历代总统故事（节选）' + String.fromCharCode(10) + String.fromCharCode(10)
            +'| 序号 | 总统 | 任期 | 代表性事件 |' + String.fromCharCode(10)
            +'|------|------|------|------------|' + String.fromCharCode(10)
            +'| 1 | 乔治·华盛顿 | 1789-1797 | 主持制宪会议，确立总统任期传统 |' + String.fromCharCode(10)
            +'| 3 | 托马斯·杰斐逊 | 1801-1809 | 路易斯安那购地，国土翻倍 |' + String.fromCharCode(10)
            +'| 16 | 亚伯拉罕·林肯 | 1861-1865 | 颁布《解放宣言》，赢得内战 |' + String.fromCharCode(10)
            +'| 32 | 富兰克林·罗斯福 | 1933-1945 | 新政与二战，唯一四连任 |' + String.fromCharCode(10)
            +'接下来按时代分为建国初期、西进运动、内战与重建三个阶段展开。');
          setTimeout(function(){
            ckBegin(true);                       // 第 2 轮：保留前面的累计值
            var _i=0;
            var _iv=setInterval(function(){
              ckToken(1); ckText(_S.slice(_i,_i+3)); _i+=3;
              if(_i>=_S.length){ clearInterval(_iv); ckEnd(null,false); }
            },28);
          },1000);
          var _pre=document.createElement('pre'); _pre.id='probe';
          setTimeout(function(){
            var _code=document.getElementById('ckCode');
            _pre.textContent=JSON.stringify({
              phase:document.getElementById('ckPhase').textContent,
              dom:(document.getElementById('ckDom')||{}).textContent,
              round:CK.round, tokens:CK.tokens, tps:+(CK.tps||0).toFixed(1),
              tools:CK.toolCalls,
              codeLen:(_code.textContent||'').length,
              codeHead:(_code.textContent||'').slice(0,26),
              stats:document.getElementById('ckStats').children.length,
              feed:document.getElementById('ckFeed').children.length
            });
          },2600);
          _pre.style.display='none'; document.body.appendChild(_pre);
        }catch(e){ console.warn(e); }
        return;
      }
      if (mode === 'cockpit' || mode === 'cockpitrun' || mode === 'cockpitimm') {
        // ?nohalo=1 —— 排查用：不加载原生 HALOFLUX 的 iframe
        if (location.search.indexOf('nohalo') >= 0) { window.ckHaloInit = function(){}; }
        // ?nodata=1 —— 排查用：不刷 HUD / 不喂数据
        if (location.search.indexOf('nodata') >= 0) { window.ckHaloData = function(){}; }
        // ?haloq=min|low|mid|high —— 试不同画质档对帧率的影响
        var _hqq = /[?&]haloq=([a-z]+)/.exec(location.search);
        if (_hqq) { setTimeout(function(){ try{ haloQSet(_hqq[1]) }catch(e){} }, 1000); }
        // 满屏模式不需要停帧（不截图，要它一直跑着把面板重画出来）
        var _imm = (mode === 'cockpitimm');
        // 截图用：让 iframe 里的 HALOFLUX 在 1.2s 后停帧，
        // 否则它的 rAF 永不空闲，Edge 的 --virtual-time-budget 会一直卡着不出图
        var _fr = document.getElementById('ckHalo');
        if (location.search.indexOf('hold=1') < 0) {
          // 截图模式才停帧：满屏要一直跑到探针取完样（1.8s）再停
          var _sa = _imm ? '2000' : '2400';
          var _iv2 = setInterval(function(){
            var s = _fr.getAttribute('src') || '';
            if (s.indexOf('native/index.html') >= 0 && s.indexOf('stopafter') < 0) {
              _fr.src = s + '&stopafter=' + _sa; clearInterval(_iv2);
            }
          }, 60);
        }
        __probe({stage:'branch-enter', mode:mode, nohalo:location.search.indexOf('nohalo')>=0});
        try{
          // ?delay=N（毫秒）—— 延后打开驾驶舱，用来验证"预热"是否把那 250ms 挪走了
          var _dl = /[?&]delay=(\d+)/.exec(location.search);
          if (_dl) {
            setTimeout(function(){
              try{ window.__mpReset && window.__mpReset() }catch(e){}
              cockpitToggle(true);
            }, parseInt(_dl[1],10));
          } else cockpitToggle(true);
          if (mode === 'cockpitrun' || mode === 'cockpitimm') {
            // 模拟一次正在进行的生成：验证"有任务时画面动起来、数字跳起来"
            ckBegin();
            var _n = 0;
            var _iv = setInterval(function(){ ckToken(1); if(++_n > 4000) clearInterval(_iv); }, 25);
            // 中间那块"代码屏"必须是模型真正在写的字，预览里灌一段仿真输出
            var _SAMPLE = ('## 美国历代总统故事（节选）\n\n| 序号 | 总统 | 任期 | 代表性事件 |\n'
              +'|------|------|------|------------|\n'
              +'| 1 | 乔治·华盛顿 | 1789-1797 | 主持制宪会议，确立总统任期传统 |\n'
              +'| 3 | 托马斯·杰斐逊 | 1801-1809 | 路易斯安那购地，国土翻倍 |\n'
              +'| 16 | 亚伯拉罕·林肯 | 1861-1865 | 颁布《解放宣言》，赢得内战 |\n'
              +'| 32 | 富兰克林·罗斯福 | 1933-1945 | 新政与二战，唯一四连任 |\n\n'
              +'接下来按时代分为建国初期、西进运动、内战与重建…');
            var _i = 0;
            var _iv2 = setInterval(function(){
              ckText(_SAMPLE.slice(_i, _i + 3)); _i += 3;
              if(_i >= _SAMPLE.length) clearInterval(_iv2);
            }, 30);
            setTimeout(function(){ ckEvent('search','检索记忆库 · 上一轮结论'); }, 300);
            setTimeout(function(){ ckTool('read_file','path=C:\\zenith\\workspace\\us_presidents.md'); }, 700);
            setTimeout(function(){ ckToolEnd('read_file', true); }, 1100);
            setTimeout(function(){ ckTool('write_file','path=C:\\zenith\\workspace\\out.md'); }, 1200);
          }
          // 预览用：波形要有历史点才看得出形状；真实运行时这些点来自真实请求
          CK.hist=[{tps:38.2,ttfb:1350,tokens:212},{tps:41.7,ttfb:980,tokens:180},
                   {tps:12.4,ttfb:4200,tokens:640},{tps:44.1,ttfb:1100,tokens:96},
                   {tps:36.8,ttfb:1240,tokens:308}];
          // 硬件历史波形同样只在预览里造点；运行时由 /api/cockpit 每秒真实采样填充
          for(var _k=0;_k<40;_k++){
            CK.hw.push({cpu:34+Math.sin(_k/5)*16+Math.random()*6,
                        gpu:52+Math.cos(_k/7)*22+Math.random()*8,
                        ram:61+Math.sin(_k/11)*7});
          }
          if (mode === 'cockpitimm') {
            // 满屏：进去之后那些面板必须还在按真读数跳动，所以这里模拟一次正在生成
            setTimeout(function(){ ckImmerse(true); }, 700);
          }
          if (mode === 'cockpit') {
            ckEvent('sys','驾驶舱已接入 · 采样本机真实指标');
            ckEvent('search','检索记忆库 · 模型切换');
            ckEvent('tool','调用 run_command');
            ckEvent('ok','完成 212 tok · 38.2 tok/s · 首字 1350ms');
            ckEvent('sys','空闲中 · 等待任务');
            ckPhase('IDLE');
          }
          var pre=document.createElement('pre'); pre.id='probe';
          var el=document.getElementById('cockpit');
          var st=document.getElementById('ckNet');
          var _snap=function(){
            var _po={
              on:el.classList.contains('on'),
              stats:document.getElementById('ckStats').children.length,
              feed:document.getElementById('ckFeed').children.length,
              tools:document.getElementById('ckTools').children.length,
              routes:document.getElementById('ckRoutes').children.length,
              agents:document.getElementById('ckAgents').children.length,
              code:(document.getElementById('ckCode').textContent||'').length,
              net:st?(st.width+'x'+st.height):null,
              phase:document.getElementById('ckPhase').textContent,
              haloOK:!!CK.haloOK,
              haloOn:(function(){var b=document.querySelector('.ck-viz-c');return b?b.classList.contains('halo-on'):null}()),
              haloSrc:((document.getElementById('ckHalo')||{}).src||'').split('/').pop().slice(0,46),
              haloDisp:(function(){var h=document.getElementById('ckHalo');return h?getComputedStyle(h).display:'no-el'}()),
              // 满屏：顶栏 / 八宫格 / 左右两栏 全让位，中栏独占整个窗口
              imm:el.classList.contains('ck-imm'),
              immTop:(function(){var t=document.querySelector('.ck-top');return t?getComputedStyle(t).display:'no-el'}()),
              immGrid:(function(){var g=document.querySelector('.ck-grid');return g?getComputedStyle(g).display:'no-el'}()),
              immSide:(function(){var v=document.querySelector('.ck-main .ck-viz:not(.ck-viz-c)');return v?getComputedStyle(v).display:'no-el'}()),
              immC:(function(){var c=document.querySelector('.ck-viz-c');if(!c)return null;var r=c.getBoundingClientRect();
                return Math.round(r.width)+'x'+Math.round(r.height)}()),
              immFr:(function(){var c=document.getElementById('ckHalo');if(!c)return null;var r=c.getBoundingClientRect();
                return Math.round(r.width)+'x'+Math.round(r.height)}()),
              immBtn:(function(){var b=document.getElementById('ckImmExit');return b?getComputedStyle(b).display:'no-el'}()),
              // 父页面这边的状态：拿到真读数没有、HALO 是不是被冻结了
              snapCPU:(function(){try{return (CK.snap&&CK.snap.cpu_pct!=null)?CK.snap.cpu_pct:'no-snap'}catch(e){return 'ERR'}})(),
              snapGPU:(function(){try{return (CK.snap&&CK.snap.gpu)?(CK.snap.gpu.util+'/'+CK.snap.gpu.total):'no-snap'}catch(e){return 'ERR'}})(),
              ckImm:!!CK.imm,
              haloPaused:!!CK.haloPaused,
              // 无边框：自绘标题栏占位，驾驶舱必须给它让出上面 30px，
              // 否则驾驶舱右上角的「✕ ESC」会压在标题栏那三个按钮上
              frCls:document.body.classList.contains('frameless'),
              wbDisp:(function(){var w=document.getElementById('winbar');
                return w?getComputedStyle(w).display:'no-el'})(),
              wbRect:(function(){var w=document.getElementById('winbar');if(!w)return null;
                var r=w.getBoundingClientRect();
                return Math.round(r.top)+','+Math.round(r.bottom)})(),
              ckTop:Math.round(el.getBoundingClientRect().top),
              ckEscRect:(function(){var b=document.querySelector('.ck-close');if(!b)return null;
                var r=b.getBoundingClientRect();
                return Math.round(r.top)+','+Math.round(r.bottom)})(),
              ckFloatRect:(function(){var b=document.querySelector('.ck-float');if(!b)return null;
                var r=b.getBoundingClientRect();return Math.round(r.top)+','+Math.round(r.bottom)})(),
              // iframe 里那些面板：钩子装上没、换了几个数、现在显示的是什么
              haloZX:(function(){
                try{
                  var f=document.getElementById('ckHalo');
                  var w=f&&f.contentWindow;
                  if(!w||!w.HALOFLUX||!w.HALOFLUX.zxstat)return {no:'no-halo-window'};
                  return w.HALOFLUX.zxstat();
                }catch(e){return {err:String(e&&e.message||e)}}
              })(),
              // iframe 里真实跑出来的帧率（性能护栏有没有把速度拉回来）
              haloPerf:(function(){
                try{
                  var f=document.getElementById('ckHalo');
                  var w=f&&f.contentWindow;
                  if(!w||!w.HALOFLUX||!w.HALOFLUX.perf)return {no:'no-perf'};
                  return w.HALOFLUX.perf();
                }catch(e){return {err:String(e&&e.message||e)}}
              })(),
              // 画质自适应内部状态：档位 / 连续判坏次数 / 目标帧率
              ckQ:(function(){
                try{
                  var L=HALO_LADDER[_ckQ.lv]||HALO_LADDER[1];
                  var _ck=document.getElementById('cockpit');
                  return {q:haloQ(), lv:_ckQ.lv, low:_ckQ.low, high:_ckQ.high,
                          cap:_ckQ.cap, lvpx:L.px, lvcap:L.cap,
                          on:!!CK.on, haloOK:!!CK.haloOK, phase:CK.phase,
                          warm:!!CK.haloWarm,
                          warmCls:_ck?_ck.classList.contains('ck-warm'):null};
                }catch(e){return {err:String(e&&e.message||e)}}
              })(),
              // 中央视觉的读数 HUD：行数、每行的标签和值、字号、可见性
              ckHud:(function(){
                try{
                  var h=document.getElementById('ckHud');
                  if(!h)return {no:'no-hud'};
                  var rows=[], ns=h.querySelectorAll('.hrow');
                  for(var i=0;i<ns.length;i++){
                    rows.push((ns[i].querySelector('span')||{}).textContent+'='+
                              (ns[i].querySelector('b')||{}).textContent);
                  }
                  var b=h.querySelector('.hrow b');
                  var fr=document.getElementById('ckHalo');
                  var tl=document.getElementById('hudL');
                  var rr=tl?tl.getBoundingClientRect():null;
                  var cs=tl?getComputedStyle(tl):null;
                  var par=getComputedStyle(h).parentElement?null:null;
                  return {n:ns.length, rows:rows,
                          op:getComputedStyle(h).opacity,
                          fs:b?getComputedStyle(b).fontSize:null,
                          tlRect:rr?(Math.round(rr.left)+','+Math.round(rr.top)+' '+
                                    Math.round(rr.width)+'x'+Math.round(rr.height)):null,
                          tlVis:cs?(cs.visibility+'/'+cs.display+'/z'+cs.zIndex+'/c'+cs.color):null,
                          hudZ:getComputedStyle(h).zIndex,
                          frZ:fr?getComputedStyle(fr).zIndex:null,
                          res:fr?(fr.style.getPropertyValue('--hres')||'1'):null,
                          frBox:fr?(fr.offsetWidth+'x'+fr.offsetHeight+' tf='+getComputedStyle(fr).transform):null,
                          stage:(function(){
                            try{var w=fr&&fr.contentWindow;
                                return (w&&w.HALOFLUX&&w.HALOFLUX.stage)?w.HALOFLUX.stage():null}
                            catch(e){return String(e)}
                          })(),
                          inner:(function(){
                            try{
                              var w=fr&&fr.contentWindow;
                              if(!w)return null;
                              var cv=w.document.getElementById('stage');
                              return {iw:w.innerWidth, ih:w.innerHeight,
                                      cw:cv?cv.width:null, ch:cv?cv.height:null};
                            }catch(e){return String(e)}
                          })(),
                          frRect:fr?(Math.round(fr.getBoundingClientRect().width)+'x'+
                                     Math.round(fr.getBoundingClientRect().height)):null};
                }catch(e){return {err:String(e)}}
              })(),
              // 主线程真实帧率：驾驶舱每帧要画 5~8 块 canvas，先看它自己吃掉多少
              mainPerf:(function(){
                try{ return window.__mainPerf || {no:'no-meter'} }catch(e){ return {err:String(e)} }
              })(),
              // 同步压测 iframe 内一帧的真实耗时（绕开无头模式对 rAF 的节流）
              haloBench:(function(){
                try{
                  var f=document.getElementById('ckHalo');
                  var w=f&&f.contentWindow;
                  if(!w||!w.HALOFLUX||!w.HALOFLUX.bench)return {no:'no-bench'};
                  return {ms:w.HALOFLUX.bench(10)};
                }catch(e){return {err:String(e&&e.message||e)}}
              })()
            };
            __probe(_po);
            pre.textContent=JSON.stringify(_po);
          };
          setTimeout(_snap,1800);
          // 后面再取两次：看面板是不是一直在按最新读数重画
          setTimeout(_snap,6000);
          setTimeout(_snap,11000);   // 稳定后的帧率：避开开场那一下的影响
          if(_imm){ setTimeout(_snap,10500) }
          if(_imm){
            // 排查用：绕过驾驶舱，直接从父页面往 iframe 里推一次真读数，
            // 用来区分"桥接层没接住"和"驾驶舱根本没推"
            setTimeout(function(){
              try{
                document.getElementById('ckHalo').contentWindow.postMessage(
                  {type:'halo.data',values:{cpu:61,gpu:44,ram:70,vram:6000,vramtot:8192,
                   vrampct:73,memgb:11.2,tokens:1200,tps:36.5,ttfb:300,ctx:2048,
                   ctxmax:8192,ctxpct:25,tools:1,agents:2}},'*');
                __probe({stage:'direct-push-sent'});
              }catch(e){ __probe({stage:'direct-push-err',err:String(e&&e.message||e)}) }
            },3000);
            setTimeout(function(){
              try{
                var _w=document.getElementById('ckHalo').contentWindow;
                __probe({stage:'after-direct',zx:_w.HALOFLUX?_w.HALOFLUX.zxstat():{no:1}});
              }catch(e){ __probe({stage:'after-direct-err',err:String(e&&e.message||e)}) }
            },4200);
          }
          pre.style.display='none'; document.body.appendChild(pre);
        }catch(e){ console.warn(e); }
        return;
      }
      // --fonts：探测本机到底有哪些字体可用（避免写了不存在的字体白忙）
      if (mode === 'fonts') {
        setTimeout(function () {
          var list = ['Bahnschrift','Segoe UI Variable Display','Segoe UI Variable Text',
                      'Cascadia Code','Cascadia Mono','Consolas','HarmonyOS Sans SC',
                      'MiSans','PingFang SC','Microsoft YaHei UI','Microsoft YaHei',
                      'JetBrains Mono','Sarasa Mono SC','DengXian','SimSun'];
          var out = {}, i;
          for (i = 0; i < list.length; i++) {
            try { out[list[i]] = document.fonts.check('16px "' + list[i] + '"') }
            catch (e) { out[list[i]] = 'ERR' }
          }
          var cs = getComputedStyle(document.body).fontFamily;
          var lg = document.querySelector('.logo');
          __probe({ fonts: out, bodyStack: cs,
                    logoFont: lg ? getComputedStyle(lg).fontFamily : null,
                    logoSpacing: lg ? getComputedStyle(lg).letterSpacing : null });
        }, 900);
        return;
      }
      // --maxfx：MAX 档全屏特效。手动搭同一套 DOM（不调 fireMaxFx，它会自毁），
      // 然后把动画定格在中段，这样截图能拍到"最饱满"的那一帧。
      if (mode === 'maxfx') {
        setTimeout(function () {
          var d = document.createElement('div');
          d.id = 'maxFx'; d.className = 'maxfx';
          d.innerHTML = '<div class="maxfx-glow"></div>' +
            '<div class="maxfx-ring r1"></div><div class="maxfx-ring r2"></div>' +
            '<div class="maxfx-edge"></div>' +
            '<div class="maxfx-core"><div class="maxfx-label">MAX</div>' +
            '<div class="maxfx-sub">REASONING · UNBOUND</div></div>';
          document.body.appendChild(d);
          setTimeout(function () {
            // 定格方式：直接砍掉动画、把每个元素摆到"最好看"的静态状态。
            // 用 paused + 负 delay 试过，虚拟时间下拿到的帧不稳定（有时整层 opacity 还是 0）。
            var nodes = d.querySelectorAll('*');
            for (var i = 0; i < nodes.length; i++) nodes[i].style.animation = 'none';
            d.style.animation = 'none';
            var gl = d.querySelector('.maxfx-glow');
            if (gl) { gl.style.opacity = '0.95'; gl.style.transform = 'scale(1.02)'; }
            var r1 = d.querySelector('.maxfx-ring.r1');
            if (r1) { r1.style.opacity = '0.85'; r1.style.transform = 'scale(1.3)'; }
            var r2 = d.querySelector('.maxfx-ring.r2');
            if (r2) { r2.style.opacity = '0.5'; r2.style.transform = 'scale(1.65)'; }
            var ed = d.querySelector('.maxfx-edge'); if (ed) ed.style.opacity = '1';
            var lb = d.querySelector('.maxfx-label'); if (lb) lb.style.opacity = '1';
            var sb = d.querySelector('.maxfx-sub'); if (sb) sb.style.opacity = '1';
            var g = d.querySelector('.maxfx-glow');
            var lb = d.querySelector('.maxfx-label');
            __probe({
              exists: true,
              rings: d.querySelectorAll('.maxfx-ring').length,
              glowOpacity: g ? getComputedStyle(g).opacity : null,
              label: lb ? lb.textContent : null,
              labelColor: lb ? getComputedStyle(lb).color : null,
              labelSpacing: lb ? getComputedStyle(lb).letterSpacing : null,
              accent: getComputedStyle(document.documentElement).getPropertyValue('--accent').trim(),
              hasCanvas: !!d.querySelector('canvas')
            });
          }, 160);
        }, 600);
        return;
      }
      // --codetest：实测代码高亮的 token 颜色有没有跟着主题变量走
      if (mode === 'codetest') {
        setTimeout(function () {
          try {
            var NL = String.fromCharCode(10);
            var src = ['```python',
                       'def greet(name):',
                       '    return f"hello {name}"',
                       '',
                       '# 这是一行注释',
                       'if __name__ == "__main__":',
                       '    print(greet("world"))',
                       '```'].join(NL);
            var ci = document.getElementById('chatInner');
            ci.innerHTML = '<div class="msg-container ai"><div class="msg-wrapper">' +
              '<div class="msg ai-msg">' + mdParse(src) + '</div></div></div>';
          } catch (e) { __probe({ err: 'render: ' + e }); return }
          setTimeout(function () {
            function col(sel) {
              var el = document.querySelector(sel);
              return el ? getComputedStyle(el).color : null;
            }
            var cb = document.querySelector('.code-block');
            var hl = document.querySelector('.hljs');
            __probe({
              theme: document.documentElement.dataset.theme,
              kw: col('.hljs-keyword'),
              str: col('.hljs-string'),
              fn: col('.hljs-title') || col('.hljs-title.function_'),
              num: col('.hljs-number'),
              cmt: col('.hljs-comment'),
              codeBg: cb ? getComputedStyle(cb).backgroundColor : null,
              hljsBg: hl ? getComputedStyle(hl).backgroundColor : null,
              pageBg: getComputedStyle(document.body).backgroundColor
            });
          }, 700);
        }, 1200);
        return;
      }
      // --drafts：草稿箱（存入 -> 列表 -> 插回输入框）
      if (mode === 'drafts') {
        __probe({ stage: 'drafts-enter' });
        setTimeout(function () {
          var inp = document.getElementById('userInput');
          try {
            if (inp.disabled) inp.disabled = false;
            inp.value = '把这段先存起来：明天要问的三件事';
            drfTake();
            drfOpen();
          } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            var out = { dfRows: document.querySelectorAll('.df-row').length };
            out.dfFirst = (function () {
              var a = document.querySelector('.df-row');
              return a ? a.textContent.replace(/\s+/g, ' ').slice(0, 50) : null;
            })();
            out.inputAfterTake = (inp.value || '').slice(0, 20);
            try { drfUse((drfAll()[0] || {}).id) } catch (e) {}
            out.inputAfterUse = (inp.value || '').slice(0, 40);
            out.stored = (function () { try { return drfAll().length } catch (e) { return -1 } })();
            __probe(out);
          }, 520);
        }, 900);
        return;
      }
      // --draftsview：只打开草稿箱看排版（不插回输入框）
      if (mode === 'draftsview') {
        setTimeout(function () {
          try {
            var inp = document.getElementById('userInput');
            if (inp.disabled) inp.disabled = false;
            var seeds = ['把这段先存起来：明天要问的三件事',
                         '帮我列一个本季度的复盘提纲，重点是数据和结论'];
            seeds.forEach(function (t) { inp.value = t; drfTake(); });
            drfOpen();
          } catch (e) { __probe({ err: String(e) }) }
        }, 900);
        return;
      }
      // --exp：导出中心（三种格式 + 选项）
      if (mode === 'exp') {
        var NL2 = String.fromCharCode(10);
        setTimeout(function () {
          try {
            sessions = [
              { id: 'e1', title: '向量库选型', timestamp: Date.now(),
                messages: [{ id: 'e1a', role: 'user', content: 'HNSW 和 IVF 怎么选' },
                           { id: 'e1b', role: 'assistant', ts: Date.now(),
                             content: '<think>先比较内存占用</think>HNSW 低延迟，IVF 省内存。' }] },
              { id: 'e2', title: '第二段对话', timestamp: Date.now() - 3600000,
                messages: [{ id: 'e2a', role: 'user', content: '帮我写个快排' }] }
            ];
            currentSessionId = 'e1';
            expOpen();
          } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            var out = {};
            out.info = (document.getElementById('expInfo') || {}).textContent;
            out.mdHead = (document.getElementById('expPrev') || {}).textContent.slice(0, 40);
            expSet('fmt', 'json');
            out.jsonHead = (document.getElementById('expPrev') || {}).textContent.slice(0, 24);
            expSet('fmt', 'html');
            out.htmlHead = (document.getElementById('expPrev') || {}).textContent.slice(0, 20);
            expSet('fmt', 'md');
            // 打开"含思考过程"，预览里应该出现 details
            EXP.think = true; expRender();
            out.withThink = (document.getElementById('expPrev') || {}).textContent.indexOf('<details>') >= 0;
            EXP.think = false; expRender();
            out.withoutThink = (document.getElementById('expPrev') || {}).textContent.indexOf('<details>') >= 0;
            // 范围：当前会话
            expSet('scope', 'cur');
            out.curInfo = (document.getElementById('expInfo') || {}).textContent.slice(0, 20);
            __probe(out);
          }, 560);
        }, 900);
        return;
      }
      // --bm：收藏夹（跨会话聚合 + 搜索 + 取消收藏）
      if (mode === 'bm') {
        __probe({ stage: 'bm-enter' });
        setTimeout(function () {
          try {
            sessions = [{ id: 'b1', title: '向量库选型', timestamp: Date.now(),
              messages: [{ id: 'b1m', role: 'assistant', ts: Date.now(), bookmark: true,
                           content: 'HNSW 适合低延迟高召回，IVF 更省内存。' },
                         { id: 'b1n', role: 'user', ts: Date.now(), content: '没收藏的' }] }];
            archived = [{ id: 'b2', title: '旧归档', timestamp: Date.now() - 86400000,
              messages: [{ id: 'b2m', role: 'assistant', ts: Date.now() - 86400000, bookmark: true,
                           content: '这是归档会话里的收藏。' }] }];
            bmOpen();
          } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            var out = { bmRows: document.querySelectorAll('.bm-row').length };
            out.bmCount = (document.getElementById('bmCount') || {}).textContent;
            var first = document.querySelector('.bm-row');
            out.bmFirst = first ? first.textContent.replace(/\s+/g, ' ').slice(0, 46) : null;
            // 搜索过滤
            var si = document.getElementById('bmSearch');
            si.value = 'HNSW'; bmRender();
            out.bmFiltered = document.querySelectorAll('.bm-row').length;
            si.value = ''; bmRender();
            // 取消一条收藏
            bmUnstar('b2', 'b2m');
            out.bmAfterUnstar = document.querySelectorAll('.bm-row').length;
            out.bmStored = bmAll().length;
            __probe(out);
          }, 520);
        }, 900);
        return;
      }
      // --fold：长回复折叠 + 智能标题
      if (mode === 'fold') {
        var NL = String.fromCharCode(10);
        setTimeout(function () {
          var long = '';
          for (var i = 0; i < 120; i++) long += '第 ' + (i + 1) + ' 段：这是一段用来把消息撑长的测试文字，重复很多次。' + NL;
          try {
            sessions = [{ id: 'fd1', title: '折叠测试', timestamp: Date.now(),
              messages: [{ id: 'fda', role: 'user', content: '帮我看看这段代码有什么问题' },
                         { id: 'fdb', role: 'assistant', ts: Date.now(), content: long },
                         { id: 'fdc', role: 'assistant', ts: Date.now(), content: '短回复不折' }] }];
            currentSessionId = 'fd1';
            renderCurrentSession();
          } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            var folded = document.querySelectorAll('.msg.mfold').length;
            var btn = document.querySelector('.mfold-btn');
            var h = 0;
            var f = document.querySelector('.msg.mfold');
            if (f) h = Math.round(f.getBoundingClientRect().height);
            __probe({
              foldCount: folded,
              foldH: h,
              foldBtn: btn ? btn.textContent.slice(0, 22) : null,
              t1: smartTitle('帮我看看这段代码有什么问题，一直报错'),
              t2: smartTitle('请问一下，Python 里的装饰器到底是怎么工作的？'),
              t3: smartTitle('```python' + NL + 'print(1)' + NL + '```' + NL + '麻烦你解释一下这个输出'),
              t4: smartTitle('嗯'),
              t5: smartTitle('我想问一下关于向量数据库选型的问题，HNSW 和 IVF 怎么选')
            });
          }, 600);
        }, 900);
        return;
      }
      // --mx：单条消息导出（四种格式都要能出内容）
      if (mode === 'mx') {
        __probe({stage:'mx-enter'});
        setTimeout(function () {
          try {
            sessions = [{ id: 'mx1', title: '导出测试', timestamp: Date.now(),
              messages: [{ id: 'mm1', role: 'assistant', ts: Date.now(),
                content: '<think>先想一下</think>这是正文第一行\n第二行' }] }];
            currentSessionId = 'mx1';
            mxOpen('mm1');
          } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            var out = { fmt: MX.fmt };
            var ta = document.getElementById('mxPre');
            out.md = (ta.value || '').slice(0, 44);
            mxSet('txt'); out.txt = (document.getElementById('mxPre').value || '').slice(0, 30);
            mxSet('quote'); out.quote = (document.getElementById('mxPre').value || '').slice(0, 26);
            mxSet('json'); out.json = (document.getElementById('mxPre').value || '').slice(0, 34);
            mxSet('md');
            out.meta = (document.getElementById('mxMeta') || {}).textContent;
            __probe(out);
          }, 500);
        }, 900);
        return;
      }
      // --sfind：全局搜索的四个过滤（角色 / 时间 / 归档 / 大小写）
      if (mode === 'sfind') {
        setTimeout(function () {
          try {
            sessions = [
              { id: 'f1', title: '项目 A', timestamp: Date.now(),
                messages: [
                  { id: 'm1', role: 'user', content: '项目 A 的进度如何', ts: Date.now() },
                  { id: 'm2', role: 'assistant', content: '项目 A 已经完成 60%', ts: Date.now() }
                ] },
              { id: 'f2', title: '旧项目', timestamp: Date.now() - 40 * 86400000,
                messages: [{ id: 'm3', role: 'user', content: '项目 B 先暂停', ts: Date.now() - 40 * 86400000 }] }
            ];
            archived = [{ id: 'f3', title: '归档项目', timestamp: Date.now(),
              messages: [{ id: 'm4', role: 'user', content: '项目 C 已归档', ts: Date.now() }] }];
            openGlobalSearch();
            runGlobalSearch('项目');
          } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            var all = document.querySelectorAll('.gs-item').length;
            var c1 = (document.getElementById('gsCnt') || {}).textContent;
            try { gsSet('role', 'me') } catch (e) {}
            var me = document.querySelectorAll('.gs-item').length;
            try { gsSet('role', 'all'); gsSet('time', '7') } catch (e) {}
            var t7 = document.querySelectorAll('.gs-item').length;
            try { gsSet('time', '0'); gsSet('arch', '0') } catch (e) {}
            var noArch = document.querySelectorAll('.gs-item').length;
            __probe({ sfAll: all, sfCnt: c1, sfMe: me, sfT7: t7, sfNoArch: noArch });
          }, 700);
        }, 900);
        return;
      }
      // --health：数据体检（造几种典型垃圾再看报告）
      if (mode === 'health') {
        setTimeout(function () {
          try {
            var b64 = 'data:image/png;base64,' + new Array(9000).join('A');
            sessions = [
              { id: 'h1', title: '带图的长对话', timestamp: Date.now() - 1000,
                messages: [{ role: 'user', content: '看图', images: [b64, b64] },
                           { role: 'assistant', content: '好的', _html: new Array(4000).join('x') }] },
              { id: 'h2', title: '空会话', timestamp: Date.now() - 2000, messages: [] },
              { id: 'h3', title: '三个月前', timestamp: Date.now() - 120 * 86400000,
                messages: [{ role: 'user', content: '旧' }] }
            ];
            archived = [];
            hcOpen();
          } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            var rows = document.querySelectorAll('.hc-row');
            var txt = [];
            for (var i = 0; i < rows.length; i++) txt.push(rows[i].textContent.replace(/\s+/g, ' ').slice(0, 46));
            __probe({
              hcRows: rows.length, hcTxt: txt,
              hcNum: (document.getElementById('hcNum') || {}).textContent,
              hcBad: document.querySelectorAll('.hc-row.bad').length
            });
            // 剥离图片，看释放
            try { hcStripImages() } catch (e) {}
            setTimeout(function () {
              __probe({ hcAfterStrip: (document.querySelectorAll('.hc-row')[1] || {}).textContent });
            }, 420);
          }, 700);
        }, 900);
        return;
      }
      // --tshare：配色分享码（编码 -> 解码 -> 应用 全链路）
      if (mode === 'tshare') {
        setTimeout(function () {
          var out = {};
          try {
            var map = {'--bg-color': '#0f1116', '--accent': '#8f3a4d', '--text-primary': '#c9d1dd'};
            var code = tsEncode(map);
            var back = tsDecode(code);
            out.code = code;
            out.len = code.length;
            out.roundtrip = JSON.stringify(back) === JSON.stringify(map);
            // 非法码必须被拒
            out.rejectPlain = tsDecode('hello world');
            var evil = '{"--bg-color":"red;}' + '<' + '/style><' + 'script>x<' + '/script>"}';
            out.rejectHtml = tsDecode('ZXT1.' + btoa(evil));
            // 真正应用一次
            ctSetStored(map); ctApplyAll(map);
            out.applied = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();
            tsOpen();
            setTimeout(function () {
              out.taVal = (document.getElementById('tsCode') || {}).value;
              __probe(out);
            }, 420);
          } catch (e) { __probe({ err: String(e) }) }
        }, 900);
        return;
      }
      // --snap：会话快照（造两个会话、留一版、打开列表）
      if (mode === 'snap') {
        setTimeout(function () {
          try {
            sessions = sessions || [];
            sessions.push({ id: 'snapa', title: '美国历代总统故事', timestamp: Date.now() - 60000,
              messages: [{ role: 'user', content: '讲讲美国历代总统' },
                         { role: 'assistant', content: '华盛顿…' }] });
            sessions.push({ id: 'snapb', title: 'Qwen 加载报错排查', timestamp: Date.now() - 30000,
              messages: [{ role: 'user', content: '为什么起不来' }] });
            snapTake('测试');
            snapOpen();
          } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            __probe({
              snRows: document.querySelectorAll('.sn-row').length,
              snFirst: (function () {
                var a = document.querySelector('.sn-row');
                return a ? a.textContent.replace(/\s+/g, ' ').slice(0, 60) : null;
              })(),
              snStored: (function () { try { return (LS.get('zx_snaps', []) || []).length } catch (e) { return -1 } })(),
              snModal: (function () {
                var m = document.querySelector('#snapModal .modal-content');
                if (!m) return null;
                var r = m.getBoundingClientRect();
                return Math.round(r.width) + 'x' + Math.round(r.height);
              })()
            });
          }, 500);
        }, 900);
        return;
      }
      // --ntf：通知中心（塞几条不同类型的通知再打开面板）
      if (mode === 'ntf') {
        setTimeout(function () {
          try {
            toast('模型服务已连接 · Qwen3.6-35B', 'success', 4000);
            toast('上下文用量已到 72%，建议新建对话', 'warn', 4000);
            toast('导出失败：磁盘空间不足', 'error', 4000);
            toast('已收藏', 'info', 4000);
          } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            try { ntfToggle() } catch (e) {}
            setTimeout(function () {
              __probe({
                ntfItems: document.querySelectorAll('.ntf-item').length,
                ntfBadge: (document.getElementById('ntfBadge') || {}).textContent,
                ntfOpen: (document.getElementById('ntfPop') || {}).className,
                ntfFirst: (function () {
                  var a = document.querySelector('.ntf-item');
                  return a ? a.textContent.slice(0, 40) : null;
                })(),
                ntfPop: (function () {
                  var p = document.getElementById('ntfPop');
                  if (!p) return null;
                  var r = p.getBoundingClientRect();
                  return Math.round(r.width) + 'x' + Math.round(r.height) +
                         '@' + Math.round(r.right) + ',' + Math.round(r.bottom);
                })()
              });
            }, 420);
          }, 500);
        }, 900);
        return;
      }
      // --logs：运行日志查看器
      if (mode === 'logs') {
        setTimeout(function () {
          try { lgOpen() } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            var body = document.getElementById('lgBody');
            var lines = document.querySelectorAll('.lg-line');
            var first = lines[0];
            __probe({
              lgLines: lines.length,
              lgStat: (document.getElementById('lgStat') || {}).textContent,
              lgText: first ? first.textContent.slice(0, 80) : null,
              lgBodyTxt: body ? body.textContent.slice(0, 140) : null,
              lgRaw: (function(){
                try{ return fetch('/api/logs?src=server&tail=5').then(function(r){return r.text()}) }
                catch(e){ return String(e) }
              })(),
              lgH: body ? Math.round(body.getBoundingClientRect().height) : null,
              lgModal: (function () {
                var m = document.querySelector('#logModal .modal-content');
                if (!m) return null;
                var r = m.getBoundingClientRect();
                return Math.round(r.width) + 'x' + Math.round(r.height);
              })()
            });
            // 再验一次级别过滤：只看 error
            try { lgLv('error') } catch (e) {}
            setTimeout(function () {
              __probe({ lgErrOnly: document.querySelectorAll('.lg-line').length });
            }, 320);
          }, 900);
        }, 600);
        return;
      }
      // --keys：快捷键绑定页（验证渲染、录制、冲突检测）
      if (mode === 'keys') {
        setTimeout(function () {
          var sm = document.getElementById('settingsModal');
          if (sm) sm.classList.add('active');
          try { activateTab('keys') } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            var rows = document.querySelectorAll('.kb-row');
            var keys = document.querySelectorAll('.kb-key');
            var builtin = document.querySelectorAll('.kb-key.builtin');
            var none = document.querySelectorAll('.kb-key.none');
            var first = document.querySelector('.kb-key[data-id]');
            // 模拟一次真实绑定：点键帽 -> 按 ctrl+alt+j
            var rec = null;
            if (first) {
              try { kbStartRec(first) } catch (e) {}
              try {
                document.dispatchEvent(new KeyboardEvent('keydown',
                  {key: 'j', ctrlKey: true, altKey: true, bubbles: true}));
              } catch (e) {}
              rec = {txt: first.textContent, cls: first.className};
            }
            var combo = null;
            try { combo = kbOf(first ? first.dataset.id : '') } catch (e) {}
            __probe({
              kbRows: rows.length, kbKeys: keys.length,
              kbBuiltin: builtin.length, kbNone: none.length,
              kbSec: document.querySelectorAll('.kb-sec').length,
              kbRec: rec, kbCombo: combo,
              kbMapSize: Object.keys(settings.keymap || {}).length,
              kbPretty: (function () { try { return kbPretty('ctrl+alt+j') } catch (e) { return null } })(),
              pane:(function(){
                var p=document.getElementById('tab-keys');
                if(!p)return {no:'no-pane'};
                var r=p.getBoundingClientRect();
                var par=p.parentElement, gp=par?par.parentElement:null;
                return {cls:p.className, disp:getComputedStyle(p).display,
                        h:Math.round(r.height), w:Math.round(r.width),
                        kids:p.children.length,
                        par:par?(par.tagName+'.'+par.className):null,
                        gp:gp?(gp.tagName+'.'+gp.className):null,
                        parH:par?Math.round(par.getBoundingClientRect().height):null,
                        parOverflow:par?getComputedStyle(par).overflow:null};
              })(),
              modal:(function(){
                var m=document.querySelector('#settingsModal .modal-content');
                if(!m)return null;
                var r=m.getBoundingClientRect();
                return Math.round(r.width)+'x'+Math.round(r.height);
              })()
            });
          }, 900);
        }, 700);
        return;
      }
      // --stats：使用统计页
      if (mode === 'stats') {
        setTimeout(function () {
          var sm = document.getElementById('settingsModal');
          if (sm) sm.classList.add('active');
          try { activateTab('stats') } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            var cards = document.querySelectorAll('.st-card');
            var vals = [], i;
            for (i = 0; i < cards.length; i++) {
              vals.push(((cards[i].querySelector('.k') || {}).textContent || '?') + '=' +
                        ((cards[i].querySelector('.v') || {}).textContent || '?'));
            }
            __probe({
              stCards: cards.length,
              stDays: document.querySelectorAll('.st-day').length,
              stHours: document.querySelectorAll('.st-h').length,
              stRows: document.querySelectorAll('.st-row').length,
              stTop: document.querySelectorAll('.st-brow').length,
              stVals: vals
            });
          }, 1500);
        }, 700);
        return;
      }
      // --theme=NAME：切到指定主题看一眼（验证新主题的配色是否立得住）
      if (mode === 'theme') {
        var _th = 'aurora';
        for (var _i = 0; _i < location.search.length; _i++) {}
        var _m = /[?&]th=([a-z]+)/.exec(location.search);
        if (_m) _th = _m[1];
        setTimeout(function () {
          try { setTheme(_th) } catch (e) { __probe({ err: String(e) }); return }
          setTimeout(function () {
            var cs = getComputedStyle(document.body);
            __probe({
              th: document.documentElement.dataset.theme,
              bg: cs.backgroundColor,
              fg: getComputedStyle(document.documentElement).getPropertyValue('--text-primary').trim(),
              accent: getComputedStyle(document.documentElement).getPropertyValue('--accent').trim(),
              selCount: document.querySelectorAll('.swatch.sel').length
            });
          }, 500);
        }, 600);
        return;
      }
      // --prompts：提示词模板库
      if (mode === 'prompts') {
        setTimeout(function () {
          try { plOpen() } catch (e) { __probe({ err: 'plOpen: ' + e }); return }
          setTimeout(function () {
            var cards = document.querySelectorAll('.pl-card');
            var chips = document.querySelectorAll('.pl-chip');
            var names = [], i;
            for (i = 0; i < Math.min(cards.length, 6); i++) {
              var t = cards[i].querySelector('.pl-title');
              names.push(t ? t.textContent.trim().slice(0, 16) : '?');
            }
            __probe({
              plCards: cards.length,
              plChips: chips.length,
              plTotal: (typeof plAll === 'function') ? plAll().length : -1,
              plHead: names,
              plModal: (function(){var m=document.getElementById('promptLibModal');
                return m ? getComputedStyle(m).display : null})()
            });
          }, 900);
        }, 700);
        return;
      }
      // --cmd / --cmdfilter：命令面板（Ctrl+Shift+P）。前者看全列表，后者验搜索过滤
      if (mode === 'cmd' || mode === 'cmdfilter') {
        setTimeout(function () {
          try { cpOpen() } catch (e) { __probe({ err: 'cpOpen: ' + e }); return }
          if (mode === 'cmdfilter') {
            setTimeout(function () {
              var inp = document.getElementById('cpInput');
              if (inp) { inp.value = '主题'; cpQuery('主题') }
            }, 280);
          }
          setTimeout(function () {
            var mask = document.getElementById('cpMask');
            var box = document.querySelector('.cp-box');
            var rows = document.querySelectorAll('.cp-row');
            var groups = document.querySelectorAll('.cp-group');
            var selRow = document.querySelector('.cp-row.sel');
            var names = [], i;
            for (i = 0; i < Math.min(rows.length, 10); i++) {
              var nm = rows[i].querySelector('.cp-name');
              names.push(nm ? nm.textContent : '?');
            }
            __probe({
              cpOpen: !!(window.CP && CP.open),
              mask: mask ? getComputedStyle(mask).display : null,
              box: box ? (Math.round(box.getBoundingClientRect().width) + 'x' +
                          Math.round(box.getBoundingClientRect().height)) : null,
              boxBg: box ? getComputedStyle(box).backgroundColor.slice(0, 40) : null,
              rows: rows.length,
              groups: groups.length,
              total: (document.getElementById('cpTotal') || {}).textContent,
              sel: selRow ? (selRow.querySelector('.cp-name') || {}).textContent : null,
              head: names
            });
          }, 950);
        }, 700);
        return;
      }
      // --cmdgroup：分组折叠 + 最近使用。跑完整条链：用一次 -> 重开看置顶 ->
      // 折一组 -> 行数变少 -> 展开恢复 -> 搜索时折叠必须被忽略。
      if (mode === 'cmdgroup') {
        setTimeout(function () {
          var o = {stage: 1};
          try { cpOpen() } catch (e) { __probe({err: 'cpOpen: ' + e}); return }
          setTimeout(function () {
            try {
              CP.sel = 0; cpRun();          // 用掉一条：新建对话
            } catch (e) { o.err1 = String(e) }
            setTimeout(function () {
              try {
                o.stage = 2;
                cpOpen();
                var g = document.querySelector('.cp-group');
                o.firstGroup = g ? g.textContent.replace(/\u25be/, '').trim() : null;
                var r0 = document.querySelector('.cp-row');
                o.firstRow = r0 ? r0.textContent.trim() : null;
                // 折叠"工具"组
                var gh = null, rowsBefore = document.querySelectorAll('.cp-row').length;
                var all = document.querySelectorAll('.cp-group');
                for (var i = 0; i < all.length; i++) {
                  if (all[i].textContent.indexOf('工具') >= 0) { gh = all[i]; break }
                }
                o.stage = 3;
                if (gh) gh.click();
                o.rowsBefore = rowsBefore;
                o.rowsAfterFold = document.querySelectorAll('.cp-row').length;
                o.foldHint = (document.querySelector('.cp-hint') || {}).textContent || null;
                o.stage = 4;
                // 渲染是整段重建的，旧节点已经 detach，必须重新找
                gh = null;
                var all2 = document.querySelectorAll('.cp-group');
                for (var j = 0; j < all2.length; j++) {
                  if (all2[j].textContent.indexOf('工具') >= 0) { gh = all2[j]; break }
                }
                if (gh) gh.click();
                o.rowsReopen = document.querySelectorAll('.cp-row').length;
                o.foldAgain = (document.querySelector('.cp-hint') || {}).textContent || null;
                // 搜索：折叠状态必须被无视
                o.stage = 5;
                cpQuery('主题');
                o.searchRows = document.querySelectorAll('.cp-row').length;
                o.searchGroups = document.querySelectorAll('.cp-group').length;
                o.searchFirst = (function () {
                  var r = document.querySelector('.cp-row .cp-name');
                  return r ? r.textContent : null;
                })();
                cpQuery('');
              } catch (e) { o.err2 = String(e && e.stack || e).slice(0, 300) }
              __probe(o);
            }, 420);
          }, 420);
        }, 700);
        return;
      }
      // --tabs：把设置里 8 个标签依次切一遍。每个标签各有自己的 refresh
      // （数据管理 renderStorageInfo / 多模态 loadMediaTab / 训练 refreshTrainStatus /
      // 记忆 renderMemoryList），任何一个空引用都表现为"这页打开是空白"。
      if (mode === 'tabs') {
        var sm0 = document.getElementById('settingsModal');
        if (sm0) sm0.classList.add('active');
        var TABS = ['model','ui','plugins','behavior','media','memory','train','data'];
        var out = [], ti = 0;
        function _step(){
          if (ti >= TABS.length) { __probe({tabs: out}); return }
          var name = TABS[ti++];
          var before = (window.__ERR || []).length;
          try { activateTab(name) } catch (e) {
            out.push({t: name, throw: String((e && e.message) || e)});
          }
          setTimeout(function () {
            var pane = document.getElementById('tab-' + name);
            var sb = pane ? pane.querySelector('*') : null;
            var errs = (window.__ERR || []).slice(before, before + 3);
            out.push({
              t: name,
              h: pane ? Math.round(pane.getBoundingClientRect().height) : null,
              kids: pane ? pane.children.length : null,
              errs: errs.length ? errs : undefined
            });
            _step();
          }, 420);
        }
        _step();
        return;
      }
      if (mode === 'settings' || mode === 'settingsui') {
        var sm = document.getElementById('settingsModal');
        if (sm) sm.classList.add('active');
        // settingsui：切到「界面外观」，用来看无边框 / 驾驶舱画质这些新加的项
        var _tab = (mode === 'settingsui') ? 'ui' : 'behavior';
        try{ activateTab(_tab); }catch(e){}
        try{ trustRefreshSetting(); }catch(e){ console.warn(e); }
        try{ haloQRefreshSetting(); }catch(e){}
        setTimeout(function(){
          var st = document.getElementById('settingsModal');
          if (!st) return;
          __probe({setTab:_tab,
            tabActive:(document.querySelector('.set-tab.active')||{}).textContent||null,
            hasHaloQ:!!document.getElementById('setHaloQ'),
            haloQVal:(document.getElementById('setHaloQ')||{}).value||null,
            opts:(function(){var s=document.getElementById('setHaloQ');
              if(!s)return null;var a=[],i;for(i=0;i<s.options.length;i++)a.push(s.options[i].value);
              return a})()});
        }, 900);
        return;
      }
      if (mode === 'cloudset') {
        try{
          var sm = document.getElementById('settingsModal');
          if (sm) sm.classList.add('active');
          try{ activateTab('behavior'); }catch(e){}
          cloudLoad().then(function(){
            var el = document.getElementById('cloudState');
            if (el && el.scrollIntoView) el.scrollIntoView({block:'center'});
          }).catch(function(){});
        }catch(e){ console.warn(e); }
        return;
      }
      if (mode === 'cloud') {
        var _go=function(){
          try{
            cloudOpenMgr();
            setTimeout(function(){
              var first=(CLOUD.providers&&CLOUD.providers[0]&&CLOUD.providers[0].id)||'';
              cloudPick(first);
            },150);
          }catch(e){ console.warn('cloud preview fail', e); }
        };
        try{ cloudLoad().then(_go).catch(_go); }catch(e){ _go(); }
        return;
      }
      if (mode === 'lock') {
        try{ lockShow('unlock'); }catch(e){ console.warn(e); }
        return;
      }
      if (mode === 'msgs') {
        // 功能自检：连跑两轮 buildRequestMessages，检查
        // ① system 是否逐字节一致（前缀缓存的前提）② 易变内容是否只挂在当前用户消息上
        (async function(){
          var out = {};
          try{
            var s1 = [{role:'user',content:'帮我看看这个报错是什么原因'},
                      {role:'ai',content:'是端口占用，杀掉旧进程再启动'}];
            var s2 = s1.concat([{role:'user',content:'那如果我不想杀进程呢'},
                                {role:'ai',content:'换一个端口启动'}]);
            var s3 = s2.concat([{role:'user',content:'第三个问题'}]);
            // 打开"注入当前时间"：它是每轮都变的内容，必须落在消息末尾而不是 system
            try{ settings.timeInject = true; }catch(e){}
            var m1 = await buildRequestMessages({messages:s1, meta:{}}, null);
            var m2 = await buildRequestMessages({messages:s2, meta:{}}, null);
            var m3 = await buildRequestMessages({messages:s3, meta:{}}, null);
            out.sys_same = JSON.stringify(m1[0].content) === JSON.stringify(m3[0].content);
            out.sys_len = (m1[0].content||'').length;
            out.roles1 = m1.map(function(x){return x.role}).join(',');
            out.roles3 = m3.map(function(x){return x.role}).join(',');
            out.tail3 = String(m3[m3.length-1].content||'').slice(-12);
            // 关键判据：上一轮的 system + 已完成的历史，必须与这一轮逐字节一致，
            // 否则 llama-server 的前缀缓存就废了
            var preOk = true, badAt = -1;
            for (var i=0;i<m2.length-2;i++){
              if (JSON.stringify(m2[i]) !== JSON.stringify(m3[i])) { preOk = false; badAt = i; break; }
            }
            out.prefix_stable = preOk;
            out.bad_at = badAt;
            out.types = m3.map(function(x){return Array.isArray(x.content)?'arr':typeof x.content}).join(',');
            out.time_in_sys = String(m3[0].content||'').indexOf('当前时间')>=0;
            out.time_in_last = String(m3[m3.length-1].content||'').indexOf('当前时间')>=0;
          }catch(e){ out.err = String(e && e.stack || e).slice(0,300); }
          var p = document.createElement('pre');
          p.id = 'probe'; p.style.display = 'none';
          p.textContent = JSON.stringify(out);
          document.body.appendChild(p);
        })();
        return;
      }
      if (mode === 'effort' || mode === 'effort1' || mode === 'effort36') {
        // 把推理等级弹层单独拎出来放大，好看清每一档到底长什么样
        var _p = (mode === 'effort') ? 4 : (mode === 'effort36') ? 3.6 : 1;
        var _pop = document.getElementById('effortPop');
        if (_pop) {
          // 只隐藏其它可见元素——千万别 innerHTML=''：弹层的 CSS 块就在 <body> 里，
          // 一把清空会把整块样式一起删掉，量出来的全是假的。
          Array.prototype.forEach.call(document.body.children, function(el){
            if (el !== _pop && el.tagName !== 'STYLE' && el.tagName !== 'SCRIPT') {
              el.style.display = 'none';
            }
          });
          var _w = document.createElement('div');
          _w.style.cssText = 'position:fixed;inset:0;display:flex;align-items:center;' +
                             'justify-content:center;background:#111114';
          // 注意：别用 zoom 放大。Chrome 在 zoom 子树里 getBoundingClientRect
          // 与 computed style 的缩放口径不一致，量出来的数是假的，直接按原尺寸量。
          _pop.style.cssText = 'position:static;display:block;width:400px';
          _w.appendChild(_pop);
          document.body.appendChild(_w);
          try { if (typeof bindEffortDrag === 'function') bindEffortDrag(); } catch(e){}
          try { settings.effort = _p; } catch(e){}
          try { renderEffort(_p); } catch(e){}
          _pop.classList.add('show');
          // 应用的初始化会再调一次 renderEffort()（用 settings.effort），
          // 所以把档位写进 settings，并在几个时点各补一次，防止被重置回「关」
          [80, 260, 700, 1400].forEach(function(ms){
            setTimeout(function(){
              try { settings.effort = _p; renderEffort(_p); } catch(e){}
              var _sp = document.querySelectorAll('#effortPop .effort-scale span');
              _sp.forEach(function(s, i){ s.classList.toggle('on', i === Math.round(_p)); });
            }, ms);
          });
        }
        var _po = {err:null};
        setTimeout(function(){
          try{
            var _r = function(el){
              if(!el) return null;
              var r = el.getBoundingClientRect();
              return [Math.round(r.left),Math.round(r.top),Math.round(r.width),Math.round(r.height)];
            };
            var _hb = document.getElementById('effortName');
            var _sc = [];
            document.querySelectorAll('#effortPop .effort-scale span').forEach(function(s){
              var cs = getComputedStyle(s);
              _sc.push({t:s.textContent, r:_r(s), on:s.className.indexOf('on')>=0,
                        color:cs.color, size:cs.fontSize, weight:cs.fontWeight,
                        shadow:cs.textShadow==='none'?'':cs.textShadow.slice(0,60),
                        m:s.matches('.effort-track.max-comet ~ .effort-scale span:last-child'),
                        par:s.parentElement.className,
                        prevPar:(function(){var pp=s.parentElement.previousElementSibling;
                          return pp?pp.className:null}())});
            });
            var _cx = function(el){ if(!el) return null;
              var r = el.getBoundingClientRect(); return Math.round((r.left+r.width/2)*10)/10; };
            var _tk = [], _lb = [];
            document.querySelectorAll('#effortTrack .effort-tick').forEach(function(el){
              var r = el.getBoundingClientRect(); _tk.push(Math.round((r.left+r.width/2)*10)/10);
            });
            document.querySelectorAll('#effortPop .effort-scale span').forEach(function(s){
              var r = s.getBoundingClientRect(); _lb.push(Math.round((r.left+r.width/2)*10)/10);
            });
            // 光（旋钮/燃烧核）与点（刻度点）必须与档位文字同轴：逐项算偏差
            var _d = [];
            for (var i=0;i<_tk.length && i<_lb.length;i++) _d.push(Math.round((_lb[i]-_tk[i])*10)/10);
            var _po2 = {
              tickC:_tk, labelC:_lb, delta:_d,
              knobC:_cx(document.getElementById('effortKnob')),
              knobVsTick: (function(){
                var kc=_cx(document.getElementById('effortKnob'));
                return (kc!=null && _tk.length)? Math.round((kc-_tk[_tk.length-1])*10)/10 : null;
              }()),
              knobVsLabel: (function(){
                var kc=_cx(document.getElementById('effortKnob'));
                return (kc!=null && _lb.length)? Math.round((kc-_lb[Math.round(_p)])*10)/10 : null;
              }())
            };
            var _trk = document.getElementById('effortTrack');
            var _knb = document.getElementById('effortKnob');
            var _spr = document.querySelector('#cometSparks .comet-spark');
            var _tr = _trk ? _trk.getBoundingClientRect() : null;
            var _po3 = (function(){
              if(!_tr) return {};
              var knobIn = _knb ? ((_knb.getBoundingClientRect().left
                        + _knb.getBoundingClientRect().width/2) - _tr.left) : null;
              var sparkIn = _spr ? (_spr.getBoundingClientRect().right - _tr.left) : null;
              var ion = getComputedStyle(_trk, '::before').right;
              return {
                trkW: Math.round(_tr.width*10)/10,
                kpos: getComputedStyle(_trk).getPropertyValue('--kpos').trim(),
                knobInTrack: knobIn!=null? Math.round(knobIn*10)/10 : null,
                sparkOriginInTrack: sparkIn!=null? Math.round(sparkIn*10)/10 : null,
                sparkCssRight: _spr ? getComputedStyle(_spr).right : null,
                sparkCssWidth: _spr ? getComputedStyle(_spr).width : null,
                sparkRectRaw: _spr ? [_spr.getBoundingClientRect().left,
                                      _spr.getBoundingClientRect().right,
                                      _spr.getBoundingClientRect().width] : null,
                trRectRaw: _tr ? [_tr.left, _tr.right, _tr.width] : null,
                sparkVsKnob: (sparkIn!=null&&knobIn!=null)? Math.round((sparkIn-knobIn)*10)/10 : null,
                ionRight: ion,
                sparkPos: _spr ? getComputedStyle(_spr).position : null,
                hostPos: (function(){ var h=document.getElementById('cometSparks');
                  return h ? getComputedStyle(h).position : null; })(),
                cssHas: (function(){
                  var els = document.querySelectorAll('style');
                  var info = [];
                  for (var q=0;q<els.length;q++){
                    info.push({len:(els[q].textContent||'').length,
                               head:(els[q].textContent||'').slice(0,50),
                               inHead: !!(els[q].parentElement &&
                                          els[q].parentElement.tagName === 'HEAD'),
                               par: els[q].parentElement ? els[q].parentElement.tagName : null});
                  }
                  return {els: info};
                })(),
                cssHasOld: (function(){
                  var has = {cometSparks:false, cometSpark:false, ionTail:false, knobBurn:false};
                  has.sheets = [];
                  for (var s=0; s<document.styleSheets.length; s++){
                    var one = {i:s, n:-1, err:null, has:0};
                    try{
                      var rs = document.styleSheets[s].cssRules;
                      one.n = rs ? rs.length : -1;
                      for (var i=0;i<rs.length;i++){
                        var t = rs[i].selectorText || '';
                        if (t.indexOf('.comet-sparks') >= 0) has.cometSparks = true;
                        if (t.indexOf('.comet-spark') >= 0) has.cometSpark = true;
                        if (t.indexOf('max-comet::before') >= 0) has.ionTail = true;
                        if (t.indexOf('max-comet .effort-knob') >= 0) has.knobBurn = true;
                      }
                    }catch(e){ one.err = String(e).slice(0,60); }
                    one.comet = 0; one.effort = 0; one.head = [];
                    try{
                      var rs2 = document.styleSheets[s].cssRules;
                      for (var j=0;j<rs2.length;j++){
                        var t2 = rs2[j].selectorText || '';
                        if (t2.indexOf('comet') >= 0) one.comet++;
                        if (t2.indexOf('effort') >= 0) one.effort++;
                        if (j < 3 || j > rs2.length-3) one.head.push(t2.slice(0,42));
                      }
                    }catch(e){}
                    has.sheets.push(one);
                  }
                  return has;
                }())
              };
            })();
            _po = Object.assign(_po3, _po2, {
              level:_p,
              headName:_hb?_hb.textContent:null, headRect:_r(_hb),
              headColor:_hb?getComputedStyle(_hb).color:null,
              headSize:_hb?getComputedStyle(_hb).fontSize:null,
              scale:_sc,
              pop:_r(document.getElementById('effortPop')),
              track:_r(document.getElementById('effortTrack')),
              knob:_r(document.getElementById('effortKnob')),
              fill:_r(document.getElementById('effortFill')),
              sparks:document.querySelectorAll('#cometSparks .comet-spark').length,
              maxComet:(function(){var t=document.getElementById('effortTrack');
                return t?t.className.indexOf('max-comet')>=0:null}())
            });
          }catch(e){ _po = {err:String(e&&e.stack||e).slice(0,400)}; }
          __probe(_po);
          var p = document.createElement('pre');
          p.id = 'probe'; p.style.display = 'none';
          p.textContent = JSON.stringify(_po);
          document.body.appendChild(p);
        }, 1600);
        return;
      }
      var ci = document.getElementById('chatInner');
      ci.innerHTML = '';

      function msg(role, text){
        renderMessage(role, text, 'p' + Math.random().toString(36).slice(2), {ts: Date.now()});
        return ci.lastElementChild;
      }
      function aiShell(){
        var c = document.createElement('div');
        c.className = 'msg-container ai';
        var w = document.createElement('div');
        w.className = 'msg-wrapper';
        c.appendChild(w); ci.appendChild(c);
        return w;
      }
      function steps(w){
        var tl = document.createElement('div');
        tl.className = 'step-timeline';
        w.appendChild(tl);
        var g = {tl: tl};
        pushStep(g, 'tool:list_dir', '查看目录', 'C:\\qwen\\workspace', 'ok');
        pushStep(g, 'tool:write_file', '写入文件', 'hello.py', 'ok');
        pushStep(g, 'tool:run_command', '执行命令', 'python hello.py', 'run');
        return tl;
      }

      msg('user', '帮我在 workspace 下建一个 hello.py，运行看看输出，然后解释一下代码。');

      var w1 = aiShell();
      steps(w1);
      var think = document.createElement('div');
      think.className = 'thinking';
      think.innerHTML = '<span class="think-toggle">思考过程 · 128 字 · 点击折叠</span>'
        + '<span class="think-body">先确认工作区是否存在，写文件时注意用 UTF-8；'
        + '执行完读取 stdout，确认输出是 hello world 再把结果告诉用户。</span>';
      w1.appendChild(think);
      toolCardGeneric(w1, 'run_command',
        {command: 'python C:\\qwen\\workspace\\hello.py', purpose: '运行刚写好的脚本'},
        {ok: true, output: 'hello world', seconds: 0.42});
      var aiMsg = document.createElement('div');
      aiMsg.className = 'msg ai-msg';
      aiMsg.innerHTML = mdParse(
        '已经建好并跑通了，输出是 **hello world**。\n\n' +
        '```python\n' +
        'def greet(name: str) -> str:\n' +
        '    return f"hello {name}"\n\n' +
        'if __name__ == "__main__":\n' +
        '    print(greet("world"))\n' +
        '```\n\n' +
        '关键点：`__name__ == "__main__"` 让脚本只在直接运行时执行，被 import 时不会打印。\n\n' +
        '> 提示：Windows 下从资源管理器双击运行，窗口会一闪而过。\n\n' +
        '| 步骤 | 命令 | 耗时 |\n|---|---|---|\n' +
        '| 写文件 | write_file | 0.1s |\n| 运行 | python hello.py | 0.4s |\n');
      w1.appendChild(aiMsg);
      createActionBar('x', w1, 'p-x', w1);
      var t1 = document.createElement('div');
      t1.className = 'msg-time'; t1.textContent = '21:18';
      w1.appendChild(t1);
      log.push('ai1');

      msg('user', '再帮我把它改成可以接收命令行参数。');
      var w2 = aiShell();
      var m2 = document.createElement('div');
      m2.className = 'msg ai-msg';
      m2.innerHTML = mdParse('好，改成用 `sys.argv` 读取参数，并给一个默认值：\n\n'
        + '```python\nimport sys\n\nname = sys.argv[1] if len(sys.argv) > 1 else "world"\nprint(f"hello {name}")\n```\n\n'
        + '现在 `python hello.py Ada` 会输出 `hello Ada`。');
      w2.appendChild(m2);
      createActionBar('y', w2, 'p-y', w2);




      var m = document.createElement('pre');
      m.id = 'measure'; m.style.display = 'none';
      (function(){
        var ci = document.getElementById('chatInner');
        var ai = ci.querySelector('.msg-container.ai .msg-wrapper');
        var cb = ci.querySelector('.code-block');
        var tc = ci.querySelector('.tool-card');
        var r = ci.getBoundingClientRect(), ra = ai ? ai.getBoundingClientRect() : null;
        var rc = cb ? cb.getBoundingClientRect() : null;
        var rt = tc ? tc.getBoundingClientRect() : null;
        m.textContent = 'win=' + window.innerWidth
          + ' inner=' + Math.round(r.left) + '/' + Math.round(r.width)
          + ' ai=' + (ra ? Math.round(ra.left) + '/' + Math.round(ra.width) : '-')
          + ' code=' + (rc ? Math.round(rc.left) + '/' + Math.round(rc.width) : '-')
          + ' card=' + (rt ? Math.round(rt.left) + '/' + Math.round(rt.width) : '-')
          + ' msgw=' + getComputedStyle(document.documentElement).getPropertyValue('--msg-width')
          + ' scrollbar=' + (window.innerWidth - document.documentElement.clientWidth);
      })();
      document.body.appendChild(m);

      var pre = document.createElement('pre');
      pre.id = 'probe';
      pre.style.display = 'none';
      document.body.appendChild(pre);
    }catch(e){
      var p = document.createElement('pre');
      p.id = 'err'; p.textContent = 'PREVIEW ERR: ' + (e && e.stack || e);
      document.body.appendChild(p);
    }
  });
})();
</script>
</body>
"""


SEED_AVATAR = ("<script>try{"
               "localStorage.setItem('zx_auth_uid','u_preview');"
               "var _d=JSON.stringify({name:'未命名用户',avatar:''});"
               "localStorage.setItem('zx_profile',_d);"
               "localStorage.setItem('zx_u_preview_profile',_d);"
               "}catch(e){}</script>")



def fh_read(fp):
    with open(fp, 'rb') as f:
        return f.read()

def load_html():
    """页面模板现在在 web/index.html；老布局是把字面量写在 ZenithX.py 里。"""
    p = os.path.join(HERE, "web", "index.html")
    if os.path.isfile(p):
        return io.open(p, encoding="utf-8").read()
    src = io.open(os.path.join(HERE, "ZenithX.py"), encoding="utf-8").read()
    tree = ast.parse(src)
    return [n.value.value for n in tree.body
            if isinstance(n, ast.Assign)
            and any(getattr(t, "id", None) == "html_content" for t in n.targets)][0]


def build_page(mode):
    page = qp.render_index(load_html())
    if mode == "avatar":
        # 必须在应用脚本执行前把脏数据写进 localStorage，否则复现不出来
        k = page.find("<head>")
        k = page.find(">", k) + 1 if k >= 0 else 0
        page = page[:k] + SEED_AVATAR + page[k:]
    # </body> 必须用 rfind：sessionToHtml 的 JS 字符串里也有闭合标签，
    # naive replace 会把 FILL 插进脚本字符串中间导致主脚本块被截断
    i = page.rfind("</body>")
    if i < 0:
        raise SystemExit("page has no </body>")
    page = page[:i] + FILL + page[i + len("</body>"):]
    return page


def main():
    # 表驱动：一行一个模式，避免嵌套三元表达式数括号数到眼花
    _MODES = [
        ("models", "--models"), ("avatar", "--avatar"), ("msgs", "--msgs"),
        ("frame", "--frame"), ("cockpitmulti", "--cockpitmulti"),
        ("cockpitimm", "--cockpitimm"), ("cockpitrun", "--cockpitrun"),
        ("cockpit", "--cockpit"), ("effort36", "--effort36"),
        ("effort1", "--effort1"), ("effort", "--effort"), ("halo", "--halo"),
        ("cloudset", "--cloudset"), ("cloud", "--cloud"), ("lock", "--lock"),
        ("empty", "--empty"), ("sh", "--sh"), ("focus", "--focus"), ("prompts", "--prompts"), ("theme", "--theme"), ("stats", "--stats"), ("keys", "--keys"), ("logs", "--logs"), ("ntf", "--ntf"), ("snap", "--snap"), ("tshare", "--tshare"), ("health", "--health"), ("sfind", "--sfind"), ("mx", "--mx"), ("drafts", "--drafts"), ("draftsview", "--draftsview"), ("fold", "--fold"), ("bm", "--bm"), ("exp", "--exp"), ("codetest", "--codetest"), ("maxfx", "--maxfx"), ("fonts", "--fonts"),
        ("cmdfilter", "--cmdfilter"), ("cmd", "--cmd"), ("cmdgroup", "--cmdgroup"), ("setsearch", "--setsearch"), ("diff", "--diff"), ("fw", "--fw"), ("tpl", "--tpl"), ("bulk", "--bulk"), ("rate", "--rate"), ("cx", "--cx"), ("xp", "--xp"), ("calc", "--calc"), ("an", "--an"), ("prev", "--prev"), ("rev", "--rev"), ("pltag", "--pltag"), ("exp2", "--exp2"), ("jk", "--jk"), ("dfimp", "--dfimp"), ("gsnote", "--gsnote"), ("w10", "--w10"), ("sdc", "--sdc"), ("ttsctl", "--ttsctl"), ("snapr", "--snapr"), ("ntfgo", "--ntfgo"), ("trate", "--trate"), ("plpin", "--plpin"), ("expmem", "--expmem"), ("tf", "--tf"), ("tagc", "--tagc"), ("mute", "--mute"), ("card", "--card"), ("thumb", "--thumb"), ("hudact", "--hudact"), ("n16", "--n16"), ("n18", "--n18"), ("n19", "--n19"), ("n19rev", "--n19rev"), ("n20", "--n20"), ("n20rev", "--n20rev"), ("n20lib", "--n20lib"), ("n20card", "--n20card"), ("zx7", "--zx7"), ("zxpages", "--zxpages"), ("zxfps", "--zxfps"), ("zxcap", "--zxcap"), ("zxmascot2", "--zxmascot2"), ("zxreset", "--zxreset"), ("zxweb", "--zxweb"), ("zxskel", "--zxskel"), ("zxmascot", "--zxmascot"), ("zxfix", "--zxfix"), ("zxtheme", "--zxtheme"), ("zxlock", "--zxlock"), ("zxasset", "--zxasset"), ("zx8", "--zx8"), ("zxclose", "--zxclose"), ("zx7shot", "--zx7shot"), ("zx7sel", "--zx7sel"), ("zxthink3", "--zxthink3"), ("zxthink2", "--zxthink2"), ("zxcode", "--zxcode"), ("zxgal2", "--zxgal2"), ("zxgal", "--zxgal"), ("zxthink", "--zxthink"), ("zxbtn", "--zxbtn"), ("zxw", "--zxw"), ("zxchat", "--zxchat"), ("pin17", "--pin17"), ("merge17", "--merge17"),
        ("tabs", "--tabs"), ("settingsui", "--settingsui"), ("settings", "--settings"),
    ]
    mode = "chat"
    for _name, _flag in _MODES:
        if _flag in sys.argv:
            mode = _name
            break
    out = os.path.join(HERE, "_preview_%s.png" % mode)
    if mode in ("cockpit", "cockpitrun", "cockpitmulti", "cockpitimm"):
        # 驾驶舱的数字必须来自真实采样：先把采样线程跑起来并等它采一轮
        try:
            import time as _t
            import ZenithX as _Z
            threading.Thread(target=_Z._metrics_sampler, daemon=True).start()
            _t.sleep(4.5)
        except Exception as e:
            print("sampler:", e)
    page = build_page(mode)

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _body(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    self.rfile.read(n)
            except Exception:
                pass

        def _send(self, b, ctype="text/html; charset=utf-8"):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b)
            self.close_connection = True

        def _json(self, o):
            self._send(json.dumps(o).encode(), "application/json")

        def do_GET(self):
            p = self.path.split("?")[0]
            try: print('[req]', p, flush=True)
            except Exception: pass
            if p.startswith('/vendor/') or p.startswith('/models/'):
                rel = p.lstrip('/')
                # 模型在 zx_data/models（dev 数据目录），vendor 在根目录
                fp = os.path.join(HERE, 'zx_data', rel) if rel.startswith('models/') else os.path.join(HERE, rel)
                if os.path.exists(fp) and os.path.isfile(fp):
                    ext = rel.rsplit('.', 1)[-1].lower()
                    ct = {'js': 'application/javascript', 'glb': 'model/gltf-binary',
                          'wasm': 'application/wasm', 'json': 'application/json',
                          'html': 'text/html; charset=utf-8', 'css': 'text/css'}.get(ext, 'application/octet-stream')
                    return self._send(fh_read(fp), ct)
                return self._json({'error': 'not found'}, 404)
            if p.startswith('/media/'):
                name = os.path.basename(p)
                fp = os.path.join(HERE, 'zx_data', 'media', name)
                if os.path.exists(fp):
                    ext = name.rsplit('.', 1)[-1].lower()
                    ct = {'png':'image/png','jpg':'image/jpeg','jpeg':'image/jpeg',
                          'webp':'image/webp','gif':'image/gif','avif':'image/avif',
                          'mp4':'video/mp4','webm':'video/webm'}.get(ext, 'application/octet-stream')
                    return self._send(fh_read(fp), ct)
                return self._json({'error': 'not found'}, 404)
            if p == '/__ready':
                print('[READY-FIRED]', flush=True)
            if p == '/__fill':
                print('[FILL-RAN] readyState=' + str(self.command) + ' path-ok', flush=True)
            if p in ("/", "/index.html"):
                try: io.open(os.path.join(HERE, "_served.html"), "w", encoding="utf-8").write(page)
                except Exception: pass
                return self._send(page.encode("utf-8"))
            if p == "/logo":
                # 缺这条路由的话，预览里所有 <img src="/logo?v=N"> 都是 404 ——
                # 错误捕获器会把它当成"资源加载失败"，噪声盖住真 bug
                _la = os.environ.get("LOCALAPPDATA", "")
                for _cand in (os.path.join(_la, "ZENITH-X", "data", "logo_zenith_256.png")
                              if _la else "",
                              os.path.join(HERE, "..", "zenith.ico"),
                              os.path.join(HERE, "vendor", "logo.png")):
                    if os.path.isfile(_cand):
                        with open(_cand, "rb") as fh:
                            return self._send(fh.read(),
                                              "image/x-icon" if _cand.endswith(".ico") else "image/png")
                return self._send(b"", "image/png")
            if p.startswith("/haloflux/static/"):
                fp = os.path.join(HERE, "vendor", "haloflux", "static", os.path.basename(p))
                if os.path.exists(fp):
                    with open(fp, "rb") as fh:
                        return self._send(fh.read(), "image/png" if fp.endswith(".png") else "image/jpeg")
                return self._json({"error": "nf"}, 404)
            if p.startswith("/haloflux/"):
                # 原生 HALOFLUX：驾驶舱中央那颗大风车就是这个（真实文件，不是替身）
                rel = p[len("/haloflux/"):].split("?")[0]
                fp = os.path.join(HERE, "vendor", "haloflux", *rel.split("/"))
                if os.path.isfile(fp):
                    with open(fp, "rb") as fh:
                        data = fh.read()
                    ct = ("text/html; charset=utf-8" if fp.endswith(".html")
                          else "application/javascript; charset=utf-8" if fp.endswith(".js")
                          else "application/octet-stream")
                    return self._send(data, ct)
                return self._json({"error": "nf"})
            if p == "/api/logs":
                try:
                    import ZenithX as _Z
                    _src = "server"
                    if "src=" in self.path:
                        _src = self.path.split("src=")[1].split("&")[0]
                    _n = 200
                    if "tail=" in self.path:
                        try:
                            _n = int(self.path.split("tail=")[1].split("&")[0])
                        except Exception:
                            _n = 200
                    return self._json(_Z._logs_tail(_src, _n))
                except Exception as e:
                    return self._json({"ok": False, "error": str(e), "lines": []})
            if p == "/api/cockpit":
                # ZX_PREVIEW_METRICS=1：直接给一份"像真的一样"的快照，
                # 免得为了预览还要把整个 ZenithX 拉起来（慢且会卡住探针）
                if os.environ.get("ZX_PREVIEW_METRICS") == "1":
                    return self._json({"ok": True,
                                       "model": "Qwen3.6-35B-A3B-Uncensored.gguf",
                                       "running": True, "ctx_size": 65536, "port": 8801,
                                       "gpu": {"name": "NVIDIA GeForce RTX 4060",
                                               "used": 6144, "total": 8192,
                                               "util": 45, "temp": 58},
                                       "cpu_pct": 62, "ram_pct": 71,
                                       "ram_used_gb": 12.4, "ram_total_gb": 31.9,
                                       "sampled_at": 0})
                try:
                    import ZenithX as _Z
                    return self._json(_Z.cockpit_snapshot())
                except Exception:
                    return self._json({"ok": True, "model": "preview", "running": True,
                                       "ctx_size": 65536,
                                       "gpu": {"name": "", "used": 0, "total": 0, "util": 0, "temp": 0},
                                       "cpu_pct": 0, "ram_pct": 0, "ram_used_gb": 0, "ram_total_gb": 0})
            if p == "/api/status":
                return self._json({"running": True, "ctx_size": 65536,
                                   "model": "Qwen3.6-35B-A3B-Uncensored", "port_open": True})
            if p == "/api/kb/list":
                # REFERENCE INDEX 面板读的就是这个：预览里给一批文档 id 当点阵素材
                return self._json({"ok": True, "docs": [
                    {"id": "d%d" % i, "title": "笔记 %d" % i} for i in range(37)]})
            if p == "/api/auth/state":
                return self._json({"ok": True, "needs_setup": False, "user_count": 1,
                                   "trust": {"enabled": True, "valid": True, "reason": "ok",
                                             "owner": "11", "os_user": "owner"}})
            if p == "/api/cloud/state":
                return self._json({"ok": True, "enabled": True, "configured": True,
                                   "provider": "p1", "model": "deepseek-chat",
                                   "protocol": "openai", "base_url": "https://api.deepseek.com/v1",
                                   "providers": [
                                     {"id": "p1", "name": "DeepSeek", "protocol": "openai",
                                      "base_url": "https://api.deepseek.com/v1",
                                      "key_masked": "sk-1a2b…9f3c", "has_key": True,
                                      "models": ["deepseek-chat", "deepseek-reasoner"]},
                                     {"id": "p2", "name": "Anthropic Claude", "protocol": "anthropic",
                                      "base_url": "https://api.anthropic.com",
                                      "key_masked": "sk-an…Ab12", "has_key": True,
                                      "models": ["claude-sonnet-4-5", "claude-opus-4-1"]},
                                     {"id": "p3", "name": "本机 Ollama", "protocol": "openai",
                                      "base_url": "http://127.0.0.1:11434/v1",
                                      "key_masked": "", "has_key": False, "models": ["qwen3:8b"]}],
                                   "presets": [
                                     {"name": "DeepSeek", "protocol": "openai",
                                      "base_url": "https://api.deepseek.com/v1", "hint": "deepseek-chat"},
                                     {"name": "智谱 GLM", "protocol": "openai",
                                      "base_url": "https://open.bigmodel.cn/api/paas/v4", "hint": "glm-4.6"},
                                     {"name": "Moonshot Kimi", "protocol": "openai",
                                      "base_url": "https://api.moonshot.cn/v1", "hint": "kimi-k2"},
                                     {"name": "阿里百炼（兼容模式）", "protocol": "openai",
                                      "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "hint": "qwen-max"},
                                     {"name": "火山方舟", "protocol": "openai",
                                      "base_url": "https://ark.cn-beijing.volces.com/api/v3", "hint": "doubao"},
                                     {"name": "硅基流动", "protocol": "openai",
                                      "base_url": "https://api.siliconflow.cn/v1", "hint": "开源模型"},
                                     {"name": "OpenRouter", "protocol": "openai",
                                      "base_url": "https://openrouter.ai/api/v1", "hint": "模型超市"},
                                     {"name": "Anthropic Claude", "protocol": "anthropic",
                                      "base_url": "https://api.anthropic.com", "hint": "claude-sonnet"},
                                     {"name": "本机 Ollama", "protocol": "openai",
                                      "base_url": "http://127.0.0.1:11434/v1", "hint": "本地引擎"}]})
            if qp.handle(self, p):
                return
            self._json({"ok": True})

        def do_POST(self):
            p = self.path.split("?")[0]
            n = 0
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except Exception:
                pass
            raw = self.rfile.read(n).decode("utf-8", "replace") if n else ""
            if p == "/__probe":
                # 页面把自检结果 POST 回来。
                # 为什么不用 --dump-dom：驾驶舱里那个原生 HALOFLUX 的 iframe 一直在跑 rAF，
                # Edge 的 --dump-dom 遇上它会卡住不退出，只能让页面主动回传。
                PROBE_BOX.append(raw)
                return self._json({"ok": True})
            if p.startswith("/api/plugins") and qp.handle(self, p):
                return
            self._json({"ok": True})

    srv = ThreadingHTTPServer(("127.0.0.1", 8801), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    _hold_flag = ""
    for _a in sys.argv:
        if _a == "--hold" or _a.startswith("--hold="):
            _hold_flag = "hold=1"
    # --winfr：模拟真实无边框窗口（URL 带 win=fr 才会画自绘标题栏）
    _winfr = "win=fr" if "--winfr" in sys.argv else ""
    _hqv = ""; _dlv = ""
    for _a in sys.argv:
        if _a.startswith("--haloq="):
            _hqv = _a.split("=", 1)[1]
        elif _a.startswith("--delay="):
            _dlv = _a.split("=", 1)[1]
    url = "http://127.0.0.1:8801/" + (
        "?" + "&".join([x for x in ("nohalo=1" if "--nohalo" in sys.argv else "",
                                    "nodata=1" if "--nodata" in sys.argv else "",
                                    ("haloq=" + _hqv) if _hqv else "",
                                    ("delay=" + _dlv) if _dlv else "",
                                    _hold_flag, _winfr) if x])
        if ("--nohalo" in sys.argv or "--nodata" in sys.argv or _hqv or _dlv
            or _hold_flag or _winfr)
        else "") + "#" + mode
    # 驾驶舱要等原生 HALOFLUX 的 iframe 起来并完成握手，虚拟时间得给够
    # 注意：虚拟时间给太大（>=9s）时 Edge + 连续 rAF 会卡住不退出，5000 是实测安全值
    vtb = "5000"
    _win = "1440,940"
    for _i, _a in enumerate(sys.argv):
        if _a == "--win" and _i + 1 < len(sys.argv):
            _win = sys.argv[_i + 1].replace("x", ",")
    import tempfile as _tf
    profile = _tf.mkdtemp(prefix="zxprev_")
    # --hold N：真跑 N 秒再收工（不截图、不压缩虚拟时间）。
    # 满屏模式要验证"面板一直在按真读数重画"，虚拟时间下会卡死，只能真跑。
    _hold = 0
    for _a in sys.argv:
        if _a == "--hold":
            _hold = 14
        elif _a.startswith("--hold="):
            try:
                _hold = int(_a.split("=", 1)[1])
            except Exception:
                _hold = 14
    cmd = [EDGE, "--headless=new", "--disable-gpu", "--hide-scrollbars",
           "--no-first-run", "--no-default-browser-check", "--disable-sync",
           "--disable-background-networking", "--disable-component-update",
           "--disable-default-apps", "--disable-extensions", "--no-pings",
           "--metrics-recording-only", "--safebrowsing-disable-auto-update",
           "--disable-features=Translate,OptimizationHints,MediaRouter",
           "--window-size=" + _win, "--force-device-scale-factor=1",
           "--user-data-dir=" + profile]
    if not _hold:
        if "--realtime" not in sys.argv:
            cmd.append("--virtual-time-budget=" + vtb)
        cmd.append("--screenshot=" + out)
    cmd.append(url)
    try:
        if _hold:
            _p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                _p.wait(timeout=_hold)
            except subprocess.TimeoutExpired:
                _p.kill()
            print("[t] held %ds" % _hold)
        else:
            subprocess.run(cmd, capture_output=True, timeout=300)
            print("[t] shot done")
    except subprocess.TimeoutExpired:
        print("shot: TIMEOUT")
    dom = ""
    if "--dump" in sys.argv:
        try:
            d = subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-first-run",
                                "--virtual-time-budget=" + vtb, "--window-size=" + _win,
                                "--force-device-scale-factor=1",
                                "--user-data-dir=" + profile + "_dump",
                                "--dump-dom", url], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=120)
            dom = d.stdout or ""
        except subprocess.TimeoutExpired:
            print("dump: TIMEOUT")
        if dom:
            io.open(os.path.join(HERE, "_dump.html"), "w", encoding="utf-8").write(dom)
            import re as _re
            m = _re.search(r"<title>(.*?)</title>", dom)
            print("DUMP title:", m.group(1) if m else "(none)", "len:", len(dom))
    if not PROBE_BOX:
        import time as _t2
        _t2.sleep(2.0)      # 等页面把自检结果 POST 回来
    for _raw in PROBE_BOX:
        print("probe(post) =", _raw)
    if "--dump" in sys.argv:
        if "--dbgdom" in sys.argv:
            print("DBG domlen=%d probe=%d ckHalo=%d cockpit=%d err=%s" % (
                len(dom), dom.find('id="probe"'), dom.find('ckHalo'),
                dom.find('id="cockpit"'), (d.stderr or "")[:300]))
        for tag in ("probe", "measure", "layout", "err"):
            i = dom.find('id="%s"' % tag)
            if i >= 0:
                seg = dom[i:i + 500]
                print(tag, "=", seg.split(">", 1)[1].split("</pre>")[0])
    srv.shutdown()
    print("shot:", out, os.path.getsize(out) if os.path.exists(out) else "MISSING")


if __name__ == "__main__":
    main()
