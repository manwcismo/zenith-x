#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全身吉祥物预处理 v2：修掉"脸被当棋盘删掉"的问题
关键：棋盘是中性灰（三通道极差很小），肤色明显偏暖（R 远大于 B），
所以判定必须同时满足"接近某背景色"和"三通道极差 < 10"，否则肤/发高光会被误吃。
封闭簇清理再加两个闸：块面积上限、块内背景色占比下限。"""
from PIL import Image
import math
from collections import deque
import os

GEN = r'C:/Users/adong/WorkBuddy/2026-11-01-17-04-07/generated-images'
OUT = r'C:/zenith/app/zx_data/media'
JOBS = [
    ('Same_character__same_face_desi_2026-11-02T05-39-58.png', 'mascot_full_open.png'),
    ('Same_exact_character__same_ful_2026-11-02T05-40-26.png', 'mascot_full_blink.png'),
    ('Same_exact_character__same_ful_2026-11-02T05-40-49.png', 'mascot_full_poke.png'),
]


def cutout(im):
    im = im.convert('RGB').crop((0, 0, im.width, im.height - 80))
    px = im.load(); w, h = im.size
    shades = []
    for x in range(0, w, 37):
        for y in (1, h - 2):
            shades.append(px[x, y])
    for y in range(0, h, 37):
        for x in (1, w - 2):
            shades.append(px[x, y])
    uniq = []
    for c in shades:
        if not any(math.dist(c, u) < 24 for u in uniq):
            uniq.append(c)
    print('  bg shades:', uniq[:4], '... total', len(uniq))

    def neutral(c):
        return max(c) - min(c) < 10

    def bgish(c, tol=26):
        return neutral(c) and min(math.dist(c, s) for s in uniq) < tol

    mask = bytearray(w * h)
    q = deque()
    for x in range(w):
        for y in (0, h - 1):
            if bgish(px[x, y]) and not mask[y * w + x]:
                mask[y * w + x] = 1; q.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            if bgish(px[x, y]) and not mask[y * w + x]:
                mask[y * w + x] = 1; q.append((x, y))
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
            op[x, y] = (c[0], c[1], c[2], 0) if mask[y * w + x] else (c[0], c[1], c[2], 255)

    # 封闭棋盘缝隙：面积小 + 块内几乎全是背景色，才清（保护脸/腿/高光）
    def bgish2(c, tol=30):
        return c[3] == 255 and neutral(c[:3]) and min(math.dist(c[:3], s) for s in uniq) < tol
    seen = bytearray(w * h)
    cleared = 0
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
                if 40 < len(comp) <= 3000:
                    for x, y in comp:
                        c = op[x, y]; op[x, y] = (c[0], c[1], c[2], 0)
                    cleared += len(comp)
    print('  seam pixels cleared:', cleared)
    return out


def bbox(im, thr=8):
    px = im.load(); w, h = im.size
    xs, ys = [], []
    for y in range(h):
        for x in range(w):
            if px[x, y][3] > thr:
                xs.append(x); ys.append(y)
    return (min(xs), min(ys), max(xs), max(ys))


def main():
    imgs = {}
    for src, name in JOBS:
        print('processing', name)
        imgs[name] = cutout(Image.open(os.path.join(GEN, src)))
    bx = bbox(imgs['mascot_full_open.png'])
    m = 10
    box = (max(0, bx[0] - m), max(0, bx[1] - m),
           min(imgs['mascot_full_open.png'].width, bx[2] + m),
           min(imgs['mascot_full_open.png'].height, bx[3] + m))
    print('unified box', box)
    for name, im in imgs.items():
        c = im.crop(box)
        c.save(os.path.join(OUT, name), 'PNG')
        print('saved', name, c.size)
    tiles = []
    for name in ['mascot_full_open.png', 'mascot_full_blink.png', 'mascot_full_poke.png']:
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
    print('sheet', sheet.size)


if __name__ == '__main__':
    main()
