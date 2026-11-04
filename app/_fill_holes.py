#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""补上鼻尖那个"透明洞"。
真相：抠图把鼻尖的深色小点当背景抠掉了，alpha≈0，界面底色透出来 → 看着像黑点。
做法：在脸部区域找"被不透明皮肤包围的小洞"，用周围肤色填充 RGB 并把 alpha 拉到 255，
      边缘按距离羽化（避免硬边）。"""
from PIL import Image, ImageDraw, ImageFilter
import statistics, os
from collections import deque

DEV = r'C:/zenith/app/zx_data/media'
ALT = r'C:/Users/adong/AppData/Local/ZENITH-X/data/media'
NAMES = ['mascot_full_open.png', 'mascot_full_blink.png', 'mascot_full_poke.png']
# 脸部搜索窗（360x538 坐标系）
WIN = (118, 160, 172, 215)


def find_holes(im):
    px = im.load(); w, h = im.size
    x0, y0, x1, y1 = WIN
    seen = bytearray(w * h)
    holes = []
    for yy in range(y0, y1):
        for xx in range(x0, x1):
            if seen[yy * w + xx]:
                continue
            if px[xx, yy][3] > 90:
                continue
            q = deque([(xx, yy)]); seen[yy * w + xx] = 1
            comp = [(xx, yy)]
            while q:
                cx, cy = q.popleft()
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = cx + dx, cy + dy
                    if x0 <= nx < x1 and y0 <= ny < y1 and not seen[ny * w + nx] and px[nx, ny][3] <= 90:
                        seen[ny * w + nx] = 1
                        q.append((nx, ny)); comp.append((nx, ny))
            if not (2 <= len(comp) <= 120):
                continue
            xs = [p[0] for p in comp]; ys = [p[1] for p in comp]
            # 周围必须是皮肤（不透明 + 偏亮偏暖），否则是脸外的透明区
            opaque = 0; bright = 0; total = 0
            for yy2 in range(min(ys) - 3, max(ys) + 4):
                for xx2 in range(min(xs) - 3, max(xs) + 4):
                    if not (0 <= xx2 < w and 0 <= yy2 < h):
                        continue
                    if min(xs) <= xx2 <= max(xs) and min(ys) <= yy2 <= max(ys):
                        continue
                    r, g, b, a = px[xx2, yy2]
                    total += 1
                    if a > 200:
                        opaque += 1
                        if (r * 299 + g * 587 + b * 114) / 1000 > 180:
                            bright += 1
            if total and opaque / total > 0.85 and bright / total > 0.6:
                holes.append({'pts': comp, 'bbox': (min(xs), min(ys), max(xs), max(ys)),
                              'size': len(comp)})
    holes.sort(key=lambda h: -h['size'])
    return holes


def fill_hole(im, hole):
    px = im.load(); w, h = im.size
    x0, y0, x1, y1 = hole['bbox']
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    rad = max(2.6, max(x1 - x0, y1 - y0) / 2 + 1.4)

    # 环形取肤色（不透明 + 亮）
    skin = []
    R = int(rad + 10)
    for yy in range(int(cy) - R, int(cy) + R + 1):
        for xx in range(int(cx) - R, int(cx) + R + 1):
            if not (0 <= xx < w and 0 <= yy < h):
                continue
            d = ((xx - cx) ** 2 + (yy - cy) ** 2) ** 0.5
            if d < rad + 2:
                continue
            r, g, b, a = px[xx, yy]
            if a > 200 and (r * 299 + g * 587 + b * 114) / 1000 > 190:
                skin.append((r, g, b))
    if not skin:
        return None
    sr = int(statistics.median([c[0] for c in skin]))
    sg = int(statistics.median([c[1] for c in skin]))
    sb = int(statistics.median([c[2] for c in skin]))

    pad = int(rad + 3)
    for yy in range(int(cy) - pad, int(cy) + pad + 1):
        for xx in range(int(cx) - pad, int(cx) + pad + 1):
            if not (0 <= xx < w and 0 <= yy < h):
                continue
            d = ((xx - cx) ** 2 + (yy - cy) ** 2) ** 0.5
            t = max(0.0, min(1.0, (rad + 1.2 - d) / 2.2))
            if t <= 0:
                continue
            r, g, b, a = px[xx, yy]
            # 洞内补肤色并拉满 alpha；边缘按 t 羽化，避免硬边
            na = int(a + (255 - a) * t)
            nr = int(r + (sr - r) * t)
            ng = int(g + (sg - g) * t)
            nb = int(b + (sb - b) * t)
            px[xx, yy] = (nr, ng, nb, na)

    # 极淡阴影，留一点鼻子的层次
    layer = Image.new('RGBA', im.size, (0, 0, 0, 0))
    d2 = ImageDraw.Draw(layer)
    d2.ellipse([cx - rad * 0.5, cy - rad * 0.1, cx + rad * 0.5, cy + rad * 0.6],
               fill=(120, 84, 74, 13))
    layer = layer.filter(ImageFilter.GaussianBlur(1.0))
    im = Image.alpha_composite(im, layer)
    return {'center': (round(cx, 1), round(cy, 1)), 'rad': round(rad, 1),
            'skin': (sr, sg, sb), 'size': hole['size']}


if __name__ == '__main__':
    for n in NAMES:
        p = os.path.join(DEV, n)
        im = Image.open(p).convert('RGBA')
        holes = find_holes(im)
        print(n, 'holes:', [h['bbox'] for h in holes[:3]])
        for h in holes[:3]:
            info = fill_hole(im, h)
            print('   filled', info)
        im.save(p, 'PNG', optimize=True)
        im.save(os.path.join(ALT, n), 'PNG', optimize=True)

    # 验收：三张脸部特写，合成到界面底色
    tiles = []
    for n in NAMES:
        im = Image.open(os.path.join(DEV, n))
        bg = Image.new('RGB', im.size, (16, 18, 22))
        bg.paste(im, (0, 0), im)
        box = (112, 158, 186, 222)
        c = bg.crop(box).resize(((box[2]-box[0])*5, (box[3]-box[1])*5), Image.LANCZOS)
        tiles.append(c)
    W = sum(t.width for t in tiles) + 20
    H = max(t.height for t in tiles) + 10
    sheet = Image.new('RGB', (W, H), (16, 18, 22))
    x = 5
    for t in tiles:
        sheet.paste(t, (x, 5)); x += t.width + 5
    sheet.save(r'C:/zenith/app/_nose_sheet.jpg', quality=92)
    print('sheet', sheet.size)
