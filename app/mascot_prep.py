#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""吉祥物表情变体预处理：裁水印 → 自动抠图 → 无人机分离。可重复运行。"""
from PIL import Image
import math
from collections import deque
import os, sys

GEN = r'C:/Users/adong/WorkBuddy/2026-11-01-17-04-07/generated-images'
OUT = r'C:/zenith/app/zx_data/media'
JOBS = [
    (os.path.join(GEN, 'Cute_anime_chibi_girl_mascot_f_2026-11-01T13-14-32.png'), 'mascot_open.png'),
    (os.path.join(GEN, 'Same_exact_character__same_pos_2026-11-01T23-32-30.png'), 'mascot_blink.png'),
    (os.path.join(GEN, 'Same_exact_character__same_pos_2026-11-01T23-32-52.png'), 'mascot_poke.png'),
]

def cutout(im):
    """裁水印 + 边界洪泛抠图 + 清封闭棋盘簇。返回 RGBA。"""
    im = im.convert('RGB').crop((0, 0, im.width, im.height - 72))
    px = im.load(); w, h = im.size
    # 自动采样边界色作为背景色阶
    shades = []
    for x in range(0, w, 48):
        for y in (1, h - 2):
            shades.append(px[x, y])
    for y in range(0, h, 48):
        for x in (1, w - 2):
            shades.append(px[x, y])
    uniq = []
    for c in shades:
        if not any(math.dist(c, u) < 22 for u in uniq):
            uniq.append(c)
    def bgish(c, tol=34):
        return min(math.dist(c, s) for s in uniq) < tol
    mask = bytearray(w * h)
    q = deque()
    for x in range(w):
        for y in (0, h - 1):
            if bgish(px[x, y]) and not mask[y * w + x]: mask[y * w + x] = 1; q.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            if bgish(px[x, y]) and not mask[y * w + x]: mask[y * w + x] = 1; q.append((x, y))
    while q:
        x, y = q.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and not mask[ny * w + nx] and bgish(px[nx, ny]):
                mask[ny * w + nx] = 1; q.append((nx, ny))
    out = Image.new('RGBA', (w, h))
    op = out.load()
    for y in range(h):
        for x in range(w):
            c = px[x, y]
            if mask[y * w + x]: op[x, y] = (c[0], c[1], c[2], 0)
            else: op[x, y] = (c[0], c[1], c[2], 255)
    # 清封闭棋盘簇（>40px 连通块）
    def bgish2(c, tol=40):
        return c[3] == 255 and min(math.dist(c[:3], s) for s in uniq) < tol
    seen = bytearray(w * h)
    for y0 in range(h):
        for x0 in range(w):
            if bgish2(op[x0, y0]) and not seen[y0 * w + x0]:
                qq = deque([(x0, y0)]); seen[y0 * w + x0] = 1; comp = [(x0, y0)]
                while qq:
                    x, y = qq.popleft()
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < w and 0 <= ny < h and not seen[ny * w + nx] and bgish2(op[nx, ny]):
                            seen[ny * w + nx] = 1; qq.append((nx, ny)); comp.append((nx, ny))
                if len(comp) > 40:
                    for x, y in comp:
                        c = op[x, y]; op[x, y] = (c[0], c[1], c[2], 0)
    return out

def components(im):
    """不透明像素的连通分量。返回 [(size, bbox, set)]，按大小降序。"""
    px = im.load(); w, h = im.size
    seen = bytearray(w * h)
    comps = []
    for y0 in range(h):
        for x0 in range(w):
            if px[x0, y0][3] > 0 and not seen[y0 * w + x0]:
                q = deque([(x0, y0)]); seen[y0 * w + x0] = 1
                pts = []
                while q:
                    x, y = q.popleft(); pts.append((x, y))
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < w and 0 <= ny < h and not seen[ny * w + nx] and px[nx, ny][3] > 0:
                            seen[ny * w + nx] = 1; q.append((nx, ny)); pts.append((nx, ny))
                xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
                comps.append((len(pts), (min(xs), min(ys), max(xs), max(ys)), set(pts)))
    comps.sort(key=lambda c: -c[0])
    return comps

def main():
    imgs = {}
    for src, name in JOBS:
        im = cutout(Image.open(src))
        im.save(os.path.join(OUT, name), 'PNG')
        imgs[name] = im
        print('cutout', name, im.size)
    # 无人机分离：从 open 变体找"左侧孤立分量"（非最大分量、中心在左侧 40%、y 中带）
    base = imgs['mascot_open.png']
    comps = components(base)
    assert len(comps) >= 2, 'components=%d' % len(comps)
    char_comp = comps[0]
    drone_comp = None
    for size, bbox, pts in comps[1:]:
        x0, y0, x1, y1 = bbox
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if cx < base.width * 0.4 and base.height * 0.3 < cy < base.height * 0.85 and size > 300:
            drone_comp = (size, bbox, pts); break
    assert drone_comp, 'drone not found'
    size, (x0, y0, x1, y1), pts = drone_comp
    print('drone bbox', (x0, y0, x1, y1), 'size', size)
    # 抠出无人机（带 8px 边距）
    m = 8
    crop = base.crop((max(0, x0 - m), max(0, y0 - m), min(base.width, x1 + m), min(base.height, y1 + m)))
    crop.save(os.path.join(OUT, 'drone.png'), 'PNG')
    # 三个变体都抹掉无人机区域（各变体先找自己的左侧孤立分量，精确抹除）
    for name, im in imgs.items():
        px = im.load()
        cs = components(im)
        removed = 0
        for csize, bbox, pts in cs[1:]:
            bx0, by0, bx1, by1 = bbox
            bcx, bcy = (bx0 + bx1) / 2, (by0 + by1) / 2
            if bcx < im.width * 0.4 and im.height * 0.3 < bcy < im.height * 0.85 and csize > 300:
                for (x, y) in pts:
                    px[x, y] = (0, 0, 0, 0); removed += 1
        print(name, 'drone pixels removed:', removed)
        im.save(os.path.join(OUT, name), 'PNG')
    print('done')

if __name__ == '__main__':
    main()
