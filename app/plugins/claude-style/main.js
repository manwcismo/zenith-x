// Claude Code Style —— 把 claude 主题挂进千问现有的主题行（深/浅两档）。
// 依赖（千问自身在 </body> 之前定义；本脚本 defer，执行时已可用）：
//   setTheme(th, el) / applyAppearance() / settings.theme
// 浅色不走 settings.theme（那只能存一个字符串），改用 data-claude-palette 属性 + 独立 localStorage 键。
(function () {
  'use strict';

  var KEY = 'qwen_claude_palette';
  var root = document.documentElement;

  function readPalette() {
    try { return localStorage.getItem(KEY) === 'light' ? 'light' : 'dark'; } catch (e) { return 'dark'; }
  }
  function applyPalette(mode) {
    if (mode === 'light') root.setAttribute('data-claude-palette', 'light');
    else root.removeAttribute('data-claude-palette');
  }

  function pick(mode, el) {
    if (typeof window.setTheme !== 'function') {
      root.dataset.theme = 'claude';
    } else {
      window.setTheme('claude', el);
    }
    try { localStorage.setItem(KEY, mode); } catch (e) { /* 隐私模式下忽略 */ }
    applyPalette(mode);
    syncSel();
  }

  function syncSel() {
    var row = themeRow();
    if (!row) return;
    var onClaude = root.dataset.theme === 'claude';
    var pal = readPalette();
    var all = row.querySelectorAll('.swatch[data-th]');
    for (var i = 0; i < all.length; i++) {
      var t = all[i].getAttribute('data-th');
      var sel = false;
      if (t === 'claude') sel = onClaude && pal === 'dark';
      else if (t === 'claude-light') sel = onClaude && pal === 'light';
      else sel = !onClaude && t === root.dataset.theme;
      all[i].classList.toggle('sel', sel);
    }
  }

  function themeRow() {
    var rows = document.querySelectorAll('.swatch-row');
    for (var i = 0; i < rows.length; i++) {
      if (rows[i].querySelector('.swatch[data-th]')) return rows[i];
    }
    return null;
  }

  function mkSwatch(row, th, color, title, mode) {
    var b = document.createElement('button');
    b.className = 'swatch';
    b.setAttribute('data-th', th);
    b.title = title;
    b.style.background = color;
    b.addEventListener('click', function () { pick(mode, b); });
    row.appendChild(b);
  }

  function addSwatches() {
    var row = themeRow();
    if (!row) return false;
    if (!row.querySelector('.swatch[data-th="claude"]')) mkSwatch(row, 'claude', '#d97757', 'Claude（暖纸感）', 'dark');
    if (!row.querySelector('.swatch[data-th="claude-light"]')) mkSwatch(row, 'claude-light', '#faf9f5', 'Claude 浅色（米白纸）', 'light');
    if (root.dataset.theme === 'claude') applyPalette(readPalette());
    syncSel();
    return true;
  }

  function boot() {
    if (addSwatches()) return;
    var tries = 0;
    var timer = setInterval(function () {
      if (addSwatches() || ++tries > 40) clearInterval(timer);
    }, 100);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
