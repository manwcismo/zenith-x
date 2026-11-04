# claude-style · 移植说明（NOTES）

把 Claude Code 的设计语言落到「千问助手」现有 DOM 上。目标文件是
`C:\qwen\app\QwenApp.py` 里 L1333 起的模块级字符串 `html_content`，本皮肤只吃它已有的类名与 CSS 变量。

---

## 0 · 交付物

| 文件 | 内容 | 体积 |
| --- | --- | --- |
| `style.css` | 生产样式表：245 条样式规则 + 4 条 `@font-face` | 42881 字节 / 1033 行 |
| `tokens.json` | 设计令牌（深/浅各 34 个色 + 圆角/阴影/字体/字号阶梯/行高/间距节奏） | 17.9 KB |
| `NOTES.md` | 本文 | — |
| `fonts/` | InterVariable.woff2 · NotoSerifVariable.woff2 · JetBrainsMonoVariable.ttf · JetBrainsMonoItalicVariable.ttf（**复制**自源包，未改动） | 825 KB |
| `claude-mark.svg` | 品牌标记（随包附带，CSS 未强依赖） | 1.9 KB |

---

## 1 · 生效方式与作用域

```css
html[data-theme="claude"]                                  /* 深色，默认 */
html[data-theme="claude"][data-claude-palette="light"]      /* 浅色 */
```

* **深色优先**：`html[data-theme="claude"]` 单开一套暖炭灰画布；浅色要再挂一个属性 `data-claude-palette="light"`。
* **不越界**：`data-theme` 为 `dark / light / amoled / ocean` 时，除 4 条 `@font-face` 外本文件对页面零影响
  （自检：所有样式规则的每个逗号分支都以 `html[data-theme="claude"]` 开头，见 §4）。
* **为什么浅色要额外属性**：千问的 `setTheme()`（L3595）与设置里的 4 个色板按钮（L1889-1892）只认
  `dark/light/amoled/ocean` 四个字符串，没有"某个主题内部再分深浅"的机制。所以皮肤自带一个纯数据开关：
  宿主只需要写一次 `document.documentElement.dataset.claudePalette = 'light'`（或在设置里加一个 swatch），
  CSS 不用改一行。**这是唯一的集成契约；皮肤本身不含任何 JS。**
* **字体加载前提**：`url("fonts/…")` 是相对 `style.css` 所在 URL 解析的，
  页面由 `do_GET`（L5903）用 http.server 提供，所以要求宿主能把 `style.css` 同目录下的 `fonts/` 子目录也暴露成静态资源。
  若走 `file://` 或内联注入（`<style>` 内联或把 CSS 文本塞进页面），相对 URL 会指向页面自身路径而 404——
  此时应改用绝对 URL 或在宿主侧做一次路径重写。

---

## 2 · 规则 → 选择器 对照

以下按 `style.css` 的 14 节顺序列出，选择器已剥掉统一的 `html[data-theme="claude"]` 前缀。

**0 · 字体（真实可变字体，随插件分发；只有这一节在作用域之外）** — 4 条规则

`@font-face`

**1 · 令牌层 · 深色（默认）** — 1 条规则

`html[data-theme="claude"]`（仅自定义属性声明，不写具体选择器）

**2 · 令牌层 · 浅色（暖米白纸感，不是白）** — 1 条规则

`html[data-theme="claude"]`（仅自定义属性声明，不写具体选择器）

**3 · 基础：画布、排版基线** — 8 条规则

`body` · `::selection` · `.msg ::selection` · `.msg::selection` · `button:focus-visible` · `a:focus-visible` · `input:focus-visible` · `textarea:focus-visible` · `select:focus-visible` · `[tabindex]:focus-visible` · `::-webkit-scrollbar` · `::-webkit-scrollbar-track` · `::-webkit-scrollbar-thumb` · `::-webkit-scrollbar-thumb:hover`

**4 · 侧边栏** — 36 条规则

`.sidebar` · `.logo` · `.logo .badge` · `.brand-mark` · `.new-chat-btn` · `.new-chat-btn:hover` · `.side-tools` · `.side-tools button` · `.side-tools button:hover` · `.search-box` · `.search-box input` · `.search-box input::placeholder` · `.search-box input:focus` · `.search-box::before` · `.group-label` · `.history-list` · `.history-group` · `.history-item` · `.history-item:hover` · `.history-item.active` · `.history-item .actions button:hover` · `.history-item .pin-mark` · `.agent-perm` · `.agent-perm-btn` · `.agent-perm-btn:hover` · `.agent-perm-btn.t1` · `.agent-perm-btn.t2` · `.agent-perm-menu` · `.apm-item` · `.apm-item .t` · `.apm-item .s` · `.sidebar-footer` · `.sidebar-footer:hover` · `.avatar` · `.username` · `.user-status`

**5 · 顶栏** — 5 条规则

`.top-bar` · `.top-bar button` · `.top-bar button:hover` · `.top-bar button.active` · `.top-title`

**6 · 消息流与正文排版** — 37 条规则

`.chat-history` · `.chat-inner` · `[data-density="compact"] .chat-history` · `[data-density="compact"] .chat-inner` · `.msg-wrapper` · `.msg` · `.msg.user-msg` · `.msg.ai-msg` · `.msg.ai-msg.error` · `[data-density="compact"] .msg.user-msg` · `.msg p` · `.msg p:last-child` · `.msg ul` · `.msg ol` · `.msg li` · `.msg li::marker` · `.msg hr` · `.msg h1` · `.msg h2` · `.msg h3` · `.msg h4` · `.msg h1:first-child` · `.msg h2:first-child` · `.msg h3:first-child` · `.msg blockquote` · `.msg blockquote p` · `.msg a` · `.msg a:hover` · `.msg img` · `.msg mark` · `.msg strong` · `.msg-time` · `.bm-tag` · `.kbd` · `.att-chip` · `.msg-actions` · `.msg-actions button` · `.msg-actions button:hover` · `.msg-actions button.active`

**7 · 代码与表格** — 17 条规则

`.msg code:not(.hljs)` · `.msg pre` · `.msg pre code` · `.code-block` · `.code-header` · `.code-header span` · `.code-block pre` · `.code-block code` · `.code-actions button` · `.code-actions button:hover` · `.msg .hljs` · `.md-table-wrap` · `table` · `.msg table` · `.msg th` · `.msg td` · `.msg tbody tr:nth-child(even)`

**8 · 思考块与工具卡** — 16 条规则

`.thinking` · `.thinking:hover` · `.thinking .think-toggle` · `.thinking .think-toggle::before` · `[data-density="compact"] .thinking` · `.tool-card` · `.tool-card-hd` · `.tool-card-hd .st` · `.tool-card-hd .st.ok` · `.tool-card-hd .st.err` · `.tool-card-hd .st.deny` · `.tool-card pre` · `.cmd-box` · `.cmd-purpose` · `.cmd-deny` · `.cmd-warn`

**9 · 输入区** — 25 条规则

`.input-area` · `.input-box` · `.input-box:focus-within` · `.input-toolbar` · `.input-toolbar button` · `.input-toolbar button:hover` · `.input-toolbar button.on` · `.input-row` · `.input-row textarea` · `.input-row textarea::placeholder` · `.send-btn` · `.send-btn:hover:not(:disabled)` · `.send-btn:active` · `.send-btn:disabled` · `.send-btn.stop` · `.input-meta` · `.progress-line` · `.progress-line .bar` · `.stream-caret` · `.mode-banner` · `.slash-menu` · `.slash-item` · `.slash-item:hover` · `.slash-item.sel` · `.slash-item .cmd` · `.slash-item .desc`

**10 · 弹窗与设置** — 46 条规则

`.modal` · `.modal-content` · `.modal-content h3` · `.modal-close` · `.modal-close:hover` · `.modal-content label` · `.modal-content input[type=text]` · `.modal-content input[type=number]` · `.modal-content input[type=password]` · `.modal-content textarea` · `.modal-content select` · `.modal-content input:focus` · `.modal-content textarea:focus` · `.modal-content select:focus` · `.settings-tabs` · `.settings-tabs button` · `.settings-tabs button:hover` · `.settings-tabs button.active` · `.range-row .val` · `.switch-row` · `.switch-row .lbl` · `.switch-row .sub` · `.toggle` · `.toggle.on` · `.toggle::after` · `.toggle.on::after` · `.swatch` · `.swatch.sel` · `.modal-actions button` · `.modal-actions button.cancel` · `.modal-actions button.save` · `.modal-actions button.save:hover` · `.modal-actions button.danger` · `.hint-box` · `.edit-area` · `.edit-btns .ok` · `.edit-btns .no` · `.prompt-item` · `.prompt-item:hover` · `.prompt-item h4` · `.prompt-item h4 .cat` · `.prompt-item p` · `.prompt-item .p-actions button` · `.stat-card` · `.stat-card .num` · `.stat-card .lbl` · `.stats-chart` · `.mem-item` · `.mem-item .k` · `.wf-editor` · `.train-log` · `.shortcut-row` · `.gen-stats`

**11 · 浮层：右键菜单 / 划选按钮 / 查找条 / 提示条 / 拖放遮罩** — 26 条规则

`.ctx-menu` · `.sel-float` · `.find-bar` · `.ctx-menu button` · `.ctx-menu button:hover` · `.ctx-menu button.danger` · `.ctx-menu hr` · `.sel-float button` · `.sel-float button:hover` · `.sel-float button+button` · `.find-bar input` · `.find-bar input:focus` · `.find-bar .count` · `.find-bar button` · `.find-bar button:hover` · `.toast` · `.toast.success` · `.toast.error` · `.toast.info` · `.scroll-fab` · `.scroll-fab:hover` · `.scroll-fab .cnt` · `.drop-mask` · `.drop-mask .inner` · `.status-bar` · `.status-bar button` · `.status-bar button:hover` · `.status-bar .dot`

**12 · 首页（welcome + 快捷卡片）** — 9 条规则

`.welcome-wrap` · `.welcome-logo` · `.welcome-title` · `.welcome-sub` · `.quick-grid` · `.quick-card` · `.quick-card:hover` · `.quick-card h5` · `.quick-card p`

**13 · 浅色专属：语法高亮转暖纸色** — 14 条规则

`.code-block` · `.code-header` · `.msg .hljs` · `.hljs-comment` · `.hljs-quote` · `.hljs-keyword` · `.hljs-selector-tag` · `.hljs-literal` · `.hljs-doctag` · `.hljs-tag` · `.hljs-string` · `.hljs-regexp` · `.hljs-number` · `.hljs-symbol` · `.hljs-bullet` · `.hljs-title` · `.hljs-section` · `.hljs-attr` · `.hljs-attribute` · `.hljs-property` · `.hljs-name` · `.hljs-built_in` · `.hljs-type` · `.hljs-class .hljs-title` · `.hljs-meta` · `.hljs-params` · `.hljs-deletion` · `.hljs-addition` · `.hljs-emphasis` · `.hljs-strong`

---

## 3 · 覆盖的千问 CSS 变量（27 个，逐个标注出处行号）

皮肤**先改变量、再补选择器**：下面这 27 个变量一改，千问原有组件规则基本不用重写。

| 变量 | QwenApp.py 行 | 皮肤里的取值 |
| --- | --- | --- |
| `--font-family` | L1345 | font-family:var(--cl-sans)，Inter + 雅黑补中文 |
| `--mono-font` | L1346 | JetBrainsMono 可变字体 |
| `--radius-lg` | L1347 | 16px → 10px |
| `--radius-md` | L1347 | 10px → 8px |
| `--radius-sm` | L1347 | 6px → 4px |
| `--radius-pill` | L1723 | 999px → 8px（#codex-theme 里全局套给 button，这条一改全站按钮圆角就统一了） |
| `--bg-color` | L1351 | 画布 |
| `--chat-bg` | L1351 | 会话列画布 |
| `--sidebar-bg` | L1351 | 侧栏画布 |
| `--user-bubble` | L1352 | 蓝 #4d6bfe → 暖灰 plate |
| `--ai-bubble` | L1352 | → transparent（AI 回复走无框正文） |
| `--text-primary` | L1353 | 正文墨色 |
| `--text-secondary` | L1353 | 次要文字 |
| `--text-faint` | L1353 | 第三档文字（比原 #555 更亮，暖底上才读得清） |
| `--border-color` | L1354 | 统一 1px 描边（深色下是 9% 白） |
| `--input-bg` | L1354 | 输入卡填充 |
| `--hover-bg` | L1354 | hover 洗色 |
| `--modal-bg` | L1355 | 弹窗/菜单填充 |
| `--code-bg` | L1355 | 代码块填充 |
| `--code-header` | L1355 | 代码块顶栏填充 |
| `--success-color` | L1356 | 暖绿 |
| `--danger-color` | L1356 | 暖红 |
| `--warn-color` | L1356 | 暖琥珀 |
| `--shadow` | L1357 | 只保留一层克制的分层阴影 |
| `--glass` | L1357 | 半透明洗色（同时被当作边框色使用） |
| `--accent` | L1386 | 蓝 → 陶土橙 #d97757（压过 [data-accent] 的六种取值） |
| `--accent-soft` | L1386 | 主色的 16% 洗色 |

**故意不覆盖的两个**：

| 变量 | 行 | 原因 |
| --- | --- | --- |
| `--fs-base` | L1348 | 由 `applyAppearance()` 写成 html 内联样式（L3588），是用户设置项（13–19px） |
| `--msg-width` | L1348 | 同上（L3589），用户设置内容列宽 |

内联样式的优先级高于任何样式表规则，硬抢会破坏设置中心里的两个滑杆，所以皮肤只认它们、不改它们。

新增的 45 个 `--cl-*` 私有令牌**不覆盖宿主任何东西**（前缀 `cl`，与 `--radius-*`、`--dsw-*` 都不撞名），
仅服务本皮肤自己的表面、描边、字体栈、行高与节奏。

---

## 4 · 自检结论

### 4.1 没有使用 DSH 专有类名 ✅

* 全文检索 `dsh-`、`claude-style-`、`.dsh`：**0 命中**。
* 命中的 119 个类名全部能在 `QwenApp.py` 里找到（`.sidebar / .logo / .history-item / .msg / .user-msg / .ai-msg /
  .code-block / .code-header / .thinking / .tool-card / .input-box / .send-btn / .modal-content / .settings-tabs /
  .welcome-wrap / .quick-card …`）。
* 剩下的引用只有两类，都不是 DSH 的：`hljs-*`（站点从 CDN 加载的 highlight.js 自带类，只覆盖颜色不覆盖结构），
  以及 `.ok/.err/.deny` 这类复合后缀（`.tool-card-hd .st.ok`）。
* 原文里的私有令牌名 `--dsh-claude-*` / `--dsw-alias-*` **一个都没有沿用**，全部改写为 `--cl-*`，避免与宿主将来的令牌空间冲突。

### 4.2 其它硬约束

| 检查项 | 结果 |
| --- | --- |
| `@import` 远程资源 | 0（字体走本地 `@font-face`，4 条，`font-display: swap` 齐全） |
| `http://` / `https://` / `javascript:` | 0 命中 |
| 引入 JS | 无。文件里没有任何脚本、没有 `@keyframes` 新动画（沿用千问自己的 fadeIn/popIn/toastIn） |
| 作用域泄漏 | 0：245 条样式规则的每个逗号分支都以 `html[data-theme="claude"]` 开头 |
| 花括号平衡 | 平衡（扫描到结尾 depth = 0，中途无负值） |
| format 标注 | `format("woff2")` ×2、`format("truetype")` ×2，与文件后缀一致 |
| 死选择器 | 已删 `.attach-chip`（宿主里只有 CSS 定义、DOM 从不生成；真实存在的是 `.att-chip`） |

---

## 5 · 与宿主的冲突、降级与刻意取舍

1. **`#codex-theme` 已经抢过一次，皮肤必须靠特异性赢回来。**
   QwenApp.py L1716-1826 里有一段旧主题，其中一批规则**没有限定主题**，会作用到 claude 上：
   `button{border-radius:var(--radius-pill)}`、`.msg{padding:0}`、`.ai-msg{background:transparent}`、
   `.modal-content{border-radius:20px}` 等。
   破解办法不是 `!important`，而是让每条规则多带一个属性计数：`html[data-theme="claude"] .msg` = (0,2,1) > `.msg` = (0,1,0)。
   于是同样一条 `.msg` 在不同主题下互不干扰。
2. **`[data-density="compact"]` 会被压掉，已经补回来。**
   紧凑模式的规则是后代属性选择器（`[data-density="compact"] .chat-inner`），加上作用域前缀后我自己的基础规则会赢。
   所以额外写了 3 条 `[data-density="compact"]` 的 scoped 版本（消息间距、气泡内边距、侧栏留白），紧凑模式照旧生效。
3. **`--radius-pill` 的连锁反应。**
   旧主题把 `--radius-pill` 定成 999px 并全局套给 `button`。在 claude 作用域里改成 8px 之后，
   搜索框、历史会话项、顶栏按钮、弹窗按钮的圆角**自动**统一到"偏小且一致"，不用逐个组件改。
4. **highlight.js 的冷灰底。**
   CDN 上的 atom-one-dark 给 `code.hljs` 铺 `#282c34` 且 `.hljs` 只有 (0,1,0)。
   用 `.msg .hljs{background:transparent;color:var(--cl-code-body)}` 把它压掉，代码块才露出暖底；
   浅色下再整套换色（14 条，只改颜色不改结构），避免暖米白画布上落一坨冷灰。
5. **`<canvas>` 冲突与降级。**
   全站唯一的画布是「使用统计」里的 `<canvas class="stats-chart">`（L5235 附近的 `drawStatsChart()`）。
   * 柱色是 `getComputedStyle(document.documentElement).getPropertyValue('--accent')` → **自动跟随皮肤主色**，无需处理。
   * 柱顶数字 `#888`、日期轴 `#666`、空格子 `rgba(128,128,128,.2)` 写死在 JS 里，CSS 无法着色。
     降级：容器（背景/描边/圆角）归皮肤，画布内文字保持宿主的灰——这两档灰在深色暖炭与浅色米白上都能读，不做额外处理。
6. **位图 logo 无法换色。** `brand-mark` / `welcome-logo` 用的是 `/logo?v=3`（Python 端生成的 PNG），
   皮肤只能调尺寸、圆角和透明度，不能把它染成陶土橙。若将来要品牌化，得在 Python 侧换图，不属于 CSS 范围。
7. **`.think-body` 是个不存在的类。**
   宿主的 `thinkBlockHTML()`（L4124-4126）把思考文本直接塞进 `.thinking`，从不生成 `.think-body`。
   所以皮肤只样式化 `.thinking` 与 `.think-toggle`，不依赖那些死规则。
8. **AI 回复没有头像和名字，用户气泡是 `.msg.user-msg`。**
   结构决定了"卡片式气泡"不成立：皮肤用 **无框正文（AI）+ 暖灰 plate（用户）** 这一对，圆角 10px、右下角 4px，
   比原主题的聊天蓝更安静。发送按钮保持圆形——它是图标按钮，不是表面。
9. **闭合类选择器被压掉的两处（已修）。**
   宿主有两处靠「双类」改变同一元素、而我按单类覆盖同一批属性：
   `.sidebar.collapsed{width:0;padding:0;border-right:none}`（(0,2,0)）与 `.thinking.collapsed{padding:8px 14px}`（(0,2,0)），
   都被我的 `html[data-theme="claude"] .sidebar` / `.thinking`（(0,2,1)）压掉——侧栏会收不起来、折叠的思考块不再收紧。
   已整条镜像成 scoped 版本。这类冲突没法靠"少写规则"避免，只能拿宿主的复合选择器逐条核一遍。
10. **焦点描边刻意不用主色。**
   STYLE.md 明确要求焦点用墨色（深色下反相为象牙白），所以 `input-box:focus-within`、搜索框、弹窗输入框
   全部走 `--cl-focus-halo` 的 1px 光环 + 描边提亮，主色只留给真正的主操作（发送、保存、激活态）。

---

## 6 · 遗留验证（未做成的那一步）

想做一次 headless 截图做像素级核对，用真实宿主 CSS 拼了验证页（把 `QwenApp.py` L1343-1826 的三个
`<style>` 块逐字提取出来 + 手写同结构 DOM + 一个 atom-one-dark 的桩样式表，保证加载顺序与线上一致：
宿主 → hljs → 本皮肤）。**但浏览器起不来**：

```
Start-Process : Access is denied
crashpad_client_win.cc:456 OpenProcess: 拒绝访问。 (0x5)
```

本会话的沙箱不允许拉起新的浏览器进程，审批又被关闭，无法提权。所以：

* **已做**：静态核对（作用域零泄漏、选择器与宿主类名双向比对、变量与行号逐条比对、花括号平衡、禁用项检索）。
* **未做**：真机像素核对（配色对比度、字体实际回退、WebView2 下的可变字体渲染）。
* 建议的验收动作：宿主注入后，在设置里把 `data-theme` 切到 `claude`，确认三处——① 侧栏与画布的分界要是一条"高光细线"而不是深色描边；
  ② 用户气泡不再是蓝的；③ 代码块里那层冷灰底消失、露出暖炭色。浅色则再挂 `data-claude-palette="light"`。

---

## 7 · 只读声明

`C:\qwen` 下**未做任何写入**。全程只有两类只读操作：`Get-Content` / `Select-String` 读 `QwenApp.py`，
以及把源包 `lib/fonts\*.woff2|*.ttf` 与 `lib/claude-mark.svg` **复制**到本插件目录（源文件保持原样）。
所有写入都落在 `C:\Users\adong\Desktop\qwen-plugins-build\plugins\claude-style\`。
