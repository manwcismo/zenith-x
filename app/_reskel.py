# -*- coding: utf-8 -*-
"""重切 2D 骨骼部件 v2。

上一版的毛病：裁框贴着角色轮廓切，边缘留下硬邦邦的直角；身体框太窄把左胳膊
裁没了；头部框只剩一张脸特写。这一版把裁框撑到透明背景里，再只对"接缝边"
做 alpha 羽化 —— 头压在身体上、马尾压在头上，渐隐的那一边正好露出下层
同样的像素，拼起来就像一张完整的立绘。

同时输出一张组装预览图，改完不用开浏览器就能先看对不对。
"""
import os
from PIL import Image, ImageChops

SRC = r"C:/zenith/app/zx_data/media/mascot_full_open.png"
OUTS = [
    r"C:/zenith/app/zx_data/media",
    r"C:/Users/adong/AppData/Local/ZENITH-X/data/media",
]
K = 0.365                     # 360x538 -> 131x197
STAGE = (131, 197)

# name, 原图裁框, 羽化宽度(左,上,右,下), 页面落点(left,top)
PARTS = [
    ('body',   (35, 210, 325, 538), (14,  0, 14,  0), (13, 77)),
    ('head',   (45,   0, 315, 250), (12, 12, 12, 26), (16,  0)),
    ('tail_l', (5,  150, 135, 340), (10, 40, 10, 10), (2,  55)),
    ('tail_r', (225, 140, 358, 340), (10, 40, 10, 10), (82, 51)),
]


def feather(im, fl, ft, fr, fb):
    """矩形边界渐隐：距离边界 d 的像素 alpha 乘 d/width。"""
    im = im.convert('RGBA')
    w, h = im.size
    mask = Image.new('L', (w, h), 255)
    mp = mask.load()
    for y in range(h):
        for x in range(w):
            v = 255
            if fl and x < fl:
                v = min(v, int(255 * x / fl))
            if fr and x >= w - fr:
                v = min(v, int(255 * (w - 1 - x) / fr))
            if ft and y < ft:
                v = min(v, int(255 * y / ft))
            if fb and y >= h - fb:
                v = min(v, int(255 * (h - 1 - y) / fb))
            mp[x, y] = v
    a = ImageChops.multiply(im.getchannel('A'), mask)
    im.putalpha(a)
    return im


def main():
    orig = Image.open(SRC).convert('RGBA')
    stage = Image.new('RGBA', STAGE, (28, 29, 34, 255))
    report = []
    for name, box, fw, pos in PARTS:
        part = feather(orig.crop(box), *fw)
        big = 'skel_%s.png' % name
        small = 'skel_%s_s.png' % name
        sw, sh = max(1, round(part.width * K)), max(1, round(part.height * K))
        sm = part.resize((sw, sh), Image.LANCZOS)
        for d in OUTS:
            part.save(os.path.join(d, big))
            sm.save(os.path.join(d, small))
        # 组装预览：按 DOM 顺序叠（body -> head -> 两条马尾）
        layer = Image.new('RGBA', STAGE, (0, 0, 0, 0))
        layer.alpha_composite(sm, pos)
        stage.alpha_composite(layer)
        report.append('%-8s box=%s page=%dx%d at (%d,%d)' %
                      (name, box, sw, sh, pos[0], pos[1]))
    # 第二张头：眯眼笑表情，点她的时候短暂换上（同一裁框/同一羽化，接缝不变）
    blink = Image.open(os.path.join(os.path.dirname(SRC), 'mascot_full_blink.png')).convert('RGBA')
    hb = dict((p[0], p) for p in PARTS)['head']
    hp = feather(blink.crop(hb[1]), *hb[2])
    hs = hp.resize((round(hp.width * K), round(hp.height * K)), Image.LANCZOS)
    for d in OUTS:
        hs.save(os.path.join(d, 'skel_head_happy_s.png'))

    for d in OUTS:
        stage.convert('RGB').resize((STAGE[0] * 3, STAGE[1] * 3), Image.LANCZOS).save(
            os.path.join(d, '_skel_preview.png'))
    print('\n'.join(report))
    print('head_happy: skel_head_happy_s.png (%dx%d)' % hs.size)
    print('preview: _skel_preview.png')


if __name__ == '__main__':
    main()
