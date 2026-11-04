#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最终清理：靠近透明区的浅中性色（棋盘缝隙），按"到透明区的距离"限定范围
拉绳/眼高光离透明区远，不在范围内 → 保住。"""
from PIL import Image
import os
from collections import deque

OUT = r'C:/zenith/app/zx_data/media'
NAMES = ['mascot_full_open.png', 'mascot_full_blink.png', 'mascot_full_poke.png']


def clean(path, max_depth=7, rounds=6):
    im = Image.open(path).convert('RGBA')
    px = im.load(); w, h = im.size

    def pale(c):
        r, g, b, a = c
        if a == 0:
            return False
        if max(r, g, b) - min(r, g, b) > 14:
            return False
        return (r + g + b) / 3 > 193

    total = 0
    for rd in range(rounds):
        # BFS：每个不透明像素到最近透明像素的距离（只算到 max_depth 为止）
        depth = bytearray(w * h)          # 0 = 未访问/透明
        q = deque()
        for y in range(h):
            for x in range(w):
                if px[x, y][3] == 0:
                    q.append((x, y))
        dist = {}
        kill = []
        seen = set()
        while q:
            x, y = q.popleft()
            d = dist.get((x, y), 0)
            if d >= max_depth:
                continue
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < w and 0 <= ny < h and (nx, ny) not in seen and px[nx, ny][3] != 0:
                    seen.add((nx, ny))
                    dist[(nx, ny)] = d + 1
                    if pale(px[nx, ny]):
                        kill.append((nx, ny))
                    q.append((nx, ny))
        for x, y in kill:
            c = px[x, y]; px[x, y] = (c[0], c[1], c[2], 0)
        total += len(kill)
        print('  round', rd, 'cleaned', len(kill))
        if not kill:
            break
    im.save(path, 'PNG')
    print('  total', total)


for n in NAMES:
    print('clean', n)
    clean(os.path.join(OUT, n))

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
