# -*- coding: utf-8 -*-
"""权限档位（permission tier）的唯一定义处。

以前 VIEW_ONLY / WORKSPACE / FULL 在 agent_tools、file_tools、screen_tools、
media_tools 里各写一份，改一处漏三处。现在全部从这里 import，
两边名字保持一致，ZenithX.py 继续用 agent_tools.normalize_tier / TIER_NAMES 也不会坏。
"""

VIEW_ONLY = 0      # 只能看：不执行命令、不改文件
WORKSPACE = 1      # 只能在工作区目录内动手
FULL = 2           # 全盘（每次都要用户确认）

TIER_NAMES = {
    VIEW_ONLY: "仅可查看",
    WORKSPACE: "工作区内修改",
    FULL: "完全权限",
}

TIER_DESC = {
    VIEW_ONLY: "只能和我聊天、分析你粘贴的内容；不允许执行任何命令或改动文件。",
    WORKSPACE: "可以在工作区目录内执行命令（读写该目录下的文件）。",
    FULL: "可以执行任意命令。",
}

ALL_TIERS = (VIEW_ONLY, WORKSPACE, FULL)


def normalize_tier(v):
    """把配置里的档位值收成 0/1/2；认不出来的一律落到最保守的只读。"""
    try:
        n = int(v)
    except Exception:
        return VIEW_ONLY          # 默认最保守
    return n if n in ALL_TIERS else VIEW_ONLY
