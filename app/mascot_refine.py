#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对已抠好的全身图做二次精修：
   1) 与透明区相邻的浅中性色像素（白边）逐轮清除
   2) 残留的浅色棋盘块（大块但几乎全亮中性）清除
   3) 保护：脸部高光不在透明边界上，且要求同时"很亮 + 中性"，不会误伤眼睛高光
"""
from PIL import Image
import os
from collections import deque

OUT = r'C:/zenith/app/zx_data/media'
NAMES = ['mascot_full_open.png', 'mascot_full_blink.png', 'mascot_full_poke.png']


def is_pale(c):
    r, g, b, a = c
    if a == 0:
        return False
    if max(r, g, b) - min(r, g, b) > 14:      # 中性灰白
        return False
    return (r + g + b) / 3 > 185


def refine(path):
    im = Image.open(path).convert('RGBA')
    px = im.load(); w, h = im.size

    # ① 白边：与透明相邻的浅中性像素，迭代 3 轮
    for _ in range(3):
        kill = []
        for y in range(h):
            for x in range(w):
                if is_pale(px[x, y]):
                    t = 0
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < w and 0 <= ny < h and px[nx, ny][3] == 0:
                            t += 1
                    if t >= 2:
                        kill.append((x, y))
        for x, y in kill:
            c = px[x, y]; px[x, y] = (c[0], c[1], c[2], 0)
        print('  edge round', _, 'killed', len(kill))
        if not kill:
            break

    # ② 封闭浅色块：块内 ≥92% 是浅中性色、面积 ≤ 12000
    seen = bytearray(w * h)
    cleared = 0
    for y0 in range(h):
        for x0 in range(w):
            if px[x0, y0][3] and not seen[y0 * w + x0] and is_pale(px[x0, y0]):
                q = deque([(x0, y0)]); seen[y0 * w + x0] = 1; comp = [(x0, y0)]
                pale = 0; total = 0
                while q:
                    x, y = q.popleft()
                    total += 1
                    if is_pale(px[x, y]):
                        pale += 1
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < w and 0 <= ny < h and not seen[ny * w + nx] and px[nx, ny][3]:
                            seen[ny * w + nx] = 1; q.append((nx, ny)); comp.append((nx, ny))
                if total <= 12000 and pale * 100.0 / total >= 92:
                    for x, y in comp:
                        c = px[x, y]; px[x, y] = (c[0], c[1], c[2], 0)
                    cleared += total
    print('  pale patches cleared', cleared)
    im.save(path, 'PNG')


for n in NAMES:
    print('refine', n)
    refine(os.path.join(OUT, n))

# 出验收图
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
