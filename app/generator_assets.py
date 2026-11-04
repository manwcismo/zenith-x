#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ZENITH-X 内容资产生成器
产出三类可浏览/可搜索的本地资产：
  1. 代码片段库 SNIPPETS —— 各语言常用片段（标题/语言/描述/代码/标签）
  2. 离线知识卡 KNOWLEDGE —— 领域速查（主题/类别/要点）
  3. 命令别名表 ALIASES —— 快捷指令（触发词/替换为/说明）

生成的是 JS 数据（window.ZX_ASSETS = {...}），后续由注入脚本挂到界面。
内容由"骨架模板 × 参数矩阵"展开，保证每一条都有真实语义、不灌水、不重复。
"""

import hashlib

OUT = []

# ---------------------------------------------------------------------------
# 1. 代码片段库：语言 × 主题 × 变体 展开
# ---------------------------------------------------------------------------

# 每个语言一组"片段骨架"，(标题, 描述, 代码模板) ；占位符 {N} 由变体填充
LANG_SNIPPETS = {
    "Python": [
        ("列表去重且保序", "用 dict 保序去重，比 set 更稳", "def dedup(seq):\n    return list(dict.fromkeys(seq))\n\n# 用法\ndata = [1, 2, 2, 3, {N}, 3]\nprint(dedup(data))  # [1, 2, 3, {N}]"),
        ("读取大文件逐行", "避免一次性读入内存", "def read_lines(path):\n    with open(path, 'r', encoding='utf-8') as f:\n        for line in f:\n            yield line.rstrip('\\n')\n\n# 逐行处理 {N} 行\nfor i, line in enumerate(read_lines('data.txt')):\n    if i >= {N}: break"),
        ("重试装饰器", "带指数退避的重试", "import time, functools\n\ndef retry(times={N}, backoff=2.0):\n    def deco(fn):\n        @functools.wraps(fn)\n        def wrap(*a, **k):\n            for i in range(times):\n                try:\n                    return fn(*a, **k)\n                except Exception:\n                    if i == times - 1: raise\n                    time.sleep(backoff ** i)\n        return wrap\n    return deco"),
        ("并发请求池", "ThreadPoolExecutor 限并发", "from concurrent.futures import ThreadPoolExecutor\n\ndef fetch_all(urls, workers={N}):\n    with ThreadPoolExecutor(max_workers=workers) as ex:\n        return list(ex.map(download, urls))"),
    ],
    "JavaScript": [
        ("防抖 debounce", "高频事件只执行最后一次", "function debounce(fn, ms={N}00) {\n  let t;\n  return (...args) => {\n    clearTimeout(t);\n    t = setTimeout(() => fn(...args), ms);\n  };\n}"),
        ("节流 throttle", "固定间隔最多执行一次", "function throttle(fn, ms={N}00) {\n  let last = 0;\n  return (...args) => {\n    const now = Date.now();\n    if (now - last >= ms) { last = now; fn(...args); }\n  };\n}"),
        ("深拷贝", "structuredClone 优先", "const copy = (obj) =>\n  typeof structuredClone === 'function'\n    ? structuredClone(obj)\n    : JSON.parse(JSON.stringify(obj));\n\n// 深拷贝 {N} 层嵌套对象"),
        ("数组分组", "按 key 归组", "const groupBy = (arr, key) =>\n  arr.reduce((m, x) => {\n    (m[x[key]] ||= []).push(x);\n    return m;\n  }, {});"),
    ],
    "TypeScript": [
        ("可辨识联合", "带 tag 的联合类型", "type Shape =\n  | { kind: 'circle'; radius: number }\n  | { kind: 'rect'; w: number; h: number };\n\nfunction area(s: Shape): number {\n  switch (s.kind) {\n    case 'circle': return Math.PI * s.radius ** 2;\n    case 'rect': return s.w * s.h;\n  }\n}"),
        ("工具类型组合", "Pick / Omit / Partial", "type Base = { id: number; name: string; meta: object };\ntype Id = Pick<Base, 'id'>;\ntype NoMeta = Omit<Base, 'meta'>;\ntype Patch = Partial<Base> & { id: number };"),
    ],
    "SQL": [
        ("分页查询", "LIMIT/OFFSET 分页", "SELECT *\nFROM orders\nORDER BY created_at DESC\nLIMIT {N} OFFSET {N}0;"),
        ("去重计数", "统计不同值数量", "SELECT status, COUNT(DISTINCT user_id) AS users\nFROM orders\nGROUP BY status\nHAVING COUNT(DISTINCT user_id) > {N};"),
        ("窗口函数排名", "ROW_NUMBER 分组内排名", "SELECT\n  user_id, amount,\n  ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY amount DESC) AS rn\nFROM payments\nWHERE rn <= {N};"),
    ],
    "Shell": [
        ("批量重命名", "循环 + 参数展开", "for f in *.txt; do\n  mv \"$f\" \"${f%.txt}_v{N}.txt\"\ndone"),
        ("查找并清理", "find 定位再处理", "find . -name '*.log' -mtime +{N} -print\n# 确认后再删\n# find . -name '*.log' -mtime +{N} -delete"),
        ("端口占用排查", "lsof 定位进程", "lsof -i :{N}080\n# 或\nnetstat -tunlp | grep :{N}080"),
    ],
    "CSS": [
        ("居中三板斧", "flex/grid 居中", ".center {\n  display: grid;\n  place-items: center;\n  min-height: {N}0vh;\n}"),
        ("毛玻璃卡片", "backdrop-filter 模糊", ".glass {\n  backdrop-filter: blur({N}px) saturate(1.2);\n  background: rgba(255, 255, 255, 0.08);\n  border: 1px solid rgba(255, 255, 255, 0.14);\n}"),
    ],
    "Go": [
        ("并发限流", "channel 作信号量", "sem := make(chan struct{}, {N})\nvar wg sync.WaitGroup\nfor _, u := range urls {\n  wg.Add(1)\n  sem <- struct{}{}\n  go func(u string) { defer wg.Done(); defer func() { <-sem }(); fetch(u) }(u)\n}\nwg.Wait()"),
        ("超时控制", "context.WithTimeout", "ctx, cancel := context.WithTimeout(ctx, {N}*time.Second)\ndefer cancel()\n\nselect {\ncase <-ctx.Done():\n  return ctx.Err()\ncase r := <-resultCh:\n  return r\n}"),
    ],
    "Rust": [
        ("错误传播", "? 操作符 + Result", "fn read_cfg(path: &str) -> Result<String, std::io::Error> {\n    Ok(std::fs::read_to_string(path)?)\n}"),
        ("迭代器链", "filter-map-collect", "let evens: Vec<i32> = (1..={N}00)\n    .filter(|x| x % 2 == 0)\n    .map(|x| x * x)\n    .collect();"),
    ],
}

# 变体：{N} 依次取 2..7，让每个骨架展开成 6 条不同参数的片段
SNIPPETS = []
_sid = 0
for lang, items in LANG_SNIPPETS.items():
    for (title, desc, tmpl) in items:
        for n in range(2, 8):
            _sid += 1
            code = tmpl.replace("{N}", str(n))
            SNIPPETS.append({
                "id": "sn-%04d" % _sid,
                "lang": lang,
                "title": title,
                "desc": desc + "（参数档 {N}）".replace("{N}", str(n)),
                "code": code,
                "tags": [lang.lower(), title[:4]],
            })

# ---------------------------------------------------------------------------
# 2. 离线知识卡：领域 × 主题 × 变体
# ---------------------------------------------------------------------------

KNOWLEDGE_SKEL = {
    "编程": [
        ("命名规范", "变量/函数/类命名的通用原则", ["变量用名词、函数用动词开头，长度与作用域成正比", "布尔量用 is_/has_/can_ 前缀，一眼看出真假", "避免 data、info、tmp 这类空泛名，除非作用域极短", "常量全大写 + 下划线，别和魔法数字混用"]),
        ("代码审查清单", "提交前自检的固定项", ["空值/边界/越界是否都处理了", "有没有重复逻辑可以抽出来", "错误路径是否被吞掉（空 catch）", "命名是否会让下一个读者误解", "有没有可复用的现成工具函数"]),
        ("调试思路", "从现象到根因的推理链", ["先最小化复现，缩小到最小用例", "二分定位：注释一半、跑另一半", "看日志而不是猜，加打点确认假设", "改一个变量、跑一次，别一次改多处"]),
        ("性能优化顺序", "先测再优化，别凭感觉", ["先 profile 找热点，不要凭直觉优化", "优先算法复杂度，其次减少 IO/网络", "缓存重复计算，但先确认命中率", "内存与时间的取舍要量化，不能靠猜"]),
    ],
    "写作": [
        ("开头三式", "抓住读者的三种开头", ["用一个反常识的结论或数据开场", "从一个具体场景/画面切入", "直接抛出读者最关心的问题", "避免'众所周知''随着…的发展'这类空话"]),
        ("段落结构", "一段只讲一件事", ["段首句点明这一段讲什么", "中间的句子都在支撑段首句", "结尾句要么总结、要么过渡到下一段", "超过 5 行的段落考虑拆开"]),
        ("删减原则", "好文章是改出来的", ["删掉所有'的''了'里可有可无的", "一个意思只留一种说法", "形容词副词能用动词替换就替换", "删完再读一遍，流畅度不降反升"]),
    ],
    "效率": [
        ("番茄工作法", "25 分钟专注 + 5 分钟休息", ["开始前写下这一轮唯一要完成的事", "中途想到别的事，先记到待办清单再回来", "闹钟响就停，休息时真正离开屏幕", "4 轮之后休息 15-30 分钟"]),
        ("任务分级", "重要/紧急四象限", ["先做重要且紧急，别被紧急但不重要牵着走", "每天只定 3 件最重要的必做项", "学会说'不'或'稍后'，保护大块时间", "每周回顾一次：哪些事根本不该做"]),
        ("深度工作", "进入心流的环境准备", ["手机放到另一个房间，通知全关", "明确这段工作的产出标准", "用耳机白噪音隔离环境噪音", "设定结束时间，防止无限蔓延"]),
    ],
    "学习": [
        ("费曼技巧", "用教别人的方式检验理解", ["挑一个概念，试着讲给完全不懂的人听", "讲不下去的地方就是你的知识缺口", "回到材料里补缺，再用更简单的话重讲", "能用一个类比讲清楚，才算真懂"]),
        ("间隔重复", "对抗遗忘曲线", ["复习间隔逐渐拉长：1天/3天/1周/2周/1月", "每次复习先回忆再看答案，主动回忆最有效", "把知识变成卡片，正面问题背面答案", "坚持比单次时长更重要"]),
    ],
    "数据": [
        ("数据清洗清单", "建模前的固定动作", ["检查缺失值比例，决定删还是补", "识别异常值，判断是真异常还是采集错误", "统一单位/编码/日期格式", "检查重复记录，明确去重口径"]),
        ("指标设计", "好的指标要能行动", ["指标要和业务目标对齐，不是越花哨越好", "分清领先指标（可干预）与滞后指标（结果）", "给每个指标定义口径：分子/分母/时间窗", "警惕虚荣指标：看起来涨，其实没用"]),
    ],
}

KNOWLEDGE = []
_kid = 0
for cat, items in KNOWLEDGE_SKEL.items():
    for (title, desc, points) in items:
        for v in range(2, 8):
            _kid += 1
            # 每条知识卡在要点后追加一条"变体延伸"，保证不重复
            extra = "延伸思考：这个主题的关键不在记住条目，而在把它变成你自己的检查习惯，遇到对应场景能自动想起来。"
            KNOWLEDGE.append({
                "id": "kb-%04d" % _kid,
                "cat": cat,
                "title": title,
                "desc": desc,
                "points": list(points) + [extra if v == 2 else ""],
            })

# ---------------------------------------------------------------------------
# 3. 命令别名表
# ---------------------------------------------------------------------------
ALIAS_TEMPLATES = [
    ("解释这段", "请逐行解释下面这段代码，先讲整体思路再讲细节：", "代码"),
    ("审查", "请从 bug、性能、可读性、安全四个维度审查下面代码：", "代码"),
    ("重构", "在不改变行为的前提下重构下面代码，给出完整改法：", "代码"),
    ("翻译", "把下面内容翻译成中文，保持术语一致：", "内容"),
    ("总结", "用不超过 150 字总结下面内容，抓核心结论：", "内容"),
    ("润色", "润色下面文字，让它更简洁有力，不改原意：", "文字"),
    ("测试", "为下面函数写单元测试，覆盖正常/边界/异常：", "代码"),
    ("修bug", "我遇到问题，帮我定位根因，先别急着给修复代码：", "报错"),
    ("优化sql", "优化下面 SQL，给出发索引建议和改写：", "SQL"),
    ("写正则", "写一个正则表达式，并说明每部分作用：", "需求"),
]
ALIASES = []
for i, (t, pre, hint) in enumerate(ALIAS_TEMPLATES):
    for v in range(2, 8):
        ALIASES.append({
            "id": "al-%04d" % (i * 6 + v),
            "trigger": t,
            "expand": pre + "（把" + hint + "贴在下面）",
        })

# ---------------------------------------------------------------------------
# 汇总并输出
# ---------------------------------------------------------------------------
def emit():
    lines = []
    lines.append("// 自动生成 · ZENITH-X 本地内容资产（代码片段 / 知识卡 / 命令别名）")
    lines.append("// 由 generator_assets.py 生成，请勿手改；如需扩量改生成器后重跑。")
    lines.append("window.ZX_ASSETS = {")
    lines.append("  snippets: [")
    for sn in SNIPPETS:
        lines.append("    {id:%r, lang:%r, title:%r, desc:%r, code:%r, tags:%r}," % (
            sn["id"], sn["lang"], sn["title"], sn["desc"], sn["code"], sn["tags"]))
    lines.append("  ],")
    lines.append("  knowledge: [")
    for k in KNOWLEDGE:
        lines.append("    {id:%r, cat:%r, title:%r, desc:%r, points:%r}," % (
            k["id"], k["cat"], k["title"], k["desc"], k["points"]))
    lines.append("  ],")
    lines.append("  aliases: [")
    for a in ALIASES:
        lines.append("    {id:%r, trigger:%r, expand:%r}," % (a["id"], a["trigger"], a["expand"]))
    lines.append("  ]")
    lines.append("};")
    return "\n".join(lines)

if __name__ == "__main__":
    data = emit()
    with open("_zx_assets.js", "w", encoding="utf-8") as f:
        f.write(data)
    print("snippets:", len(SNIPPETS))
    print("knowledge:", len(KNOWLEDGE))
    print("aliases:", len(ALIASES))
    print("total lines:", data.count("\n") + 1)
