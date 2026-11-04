#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""吃掉棋盘格残留：靠"两档交替"这个特征
棋盘 = 240±10 与 205±10 两档中性灰交错；角色里的白（拉绳/眼高光）是单一色，
旁边没有对比档，所以不会被误删。
"""
from PIL import Image
import os

OUT = r'C:/zenith/app/zx_data/media'
NAMES = ['mascot_full_open.png', 'mascot_full_blink.png', 'mascot_full_poke.png']


def neutral(c, lo, hi):
    r, g, b, a = c
    if a == 0:
        return False
    if max(r, g, b) - min(r, g, b) > 10:
        return False
    v = (r + g + b) / 3
    return lo <= v <= hi


def eat_checker(path, rounds=14):
    im = Image.open(path).convert('RGBA')
    px = im.load(); w, h = im.size
    total = 0
    for rd in range(rounds):
        kill = []
        for y in range(h):
            for x in range(w):
                c = px[x, y]
                is_hi = neutral(c, 228, 250)     # 亮档
                is_lo = neutral(c, 196, 222)     # 暗档
                if not (is_hi or is_lo):
                    continue
                # 邻域里要有"另一档"——棋盘的本质特征
                other = False
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        if dx == 0 and dy == 0:
                            continue
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < w and 0 <= ny < h:
                            nc = px[nx, ny]
                            if is_hi:
                                if neutral(nc, 196, 222):
                                    other = True; break
                            else:
                                if neutral(nc, 228, 250):
                                    other = True; break
                    if other:
                        break
                if other:
                    kill.append((x, y))
        for x, y in kill:
            c = px[x, y]; px[x, y] = (c[0], c[1], c[2], 0)
        total += len(kill)
        print('  round', rd, 'ate', len(kill))
        if not kill:
            break
    im.save(path, 'PNG')
    print('  total', total)


for n in NAMES:
    print('eat', n)
    eat_checker(os.path.join(OUT, n))

tiles = []
for name in NAMES:
    im = Image.open(os.path.join(OUT, name))
    bg = Image.new('RGB', im.size, (16, 18, 22))
    bg.paste(im, (0, 0), im)
    bg.thumbnail((260, 390))
    tiles.append(bg)
W = sum(t.width for t in tiles) + 30
H = max(t.height for t in tiles) + 10
sheet = Image.new('RGB', (W, H), (16, 18, 22))
x = 5
for t in tiles:
    sheet.paste(t, (x, 5)); x += t.width + 10
sheet.save(r'C:/zenith/app/_full_sheet.jpg', quality=90)
print('done')
