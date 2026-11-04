# -*- coding: utf-8 -*-
"""一键切换 GPT-OSS 的运行档位。

  快档（默认）：ctx 65536 / parallel 1 —— 单请求 prefill 约 3000 tok/s，长文档读得快
  并发档      ：ctx 98304 / parallel 2 —— 两个会话同时跑约 2 倍吞吐，但单请求 prefill 减半

用法： python 切换档位.py fast | conc | show
"""
import io, json, os, sys, time

P = os.path.join(r'C:\zenith\app\zx_data', 'profile_GPT_OSS_20B_无审查.json')
MODES = {
    'fast': {'ctx_size': 65536, 'parallel': 1, 'desc': 'OpenAI 开源权重 · MXFP4 · 64K · 快档(单请求最快)'},
    'conc': {'ctx_size': 98304, 'parallel': 2, 'desc': 'OpenAI 开源权重 · MXFP4 · 96K · 并发档(2 路)'},
}

def load():
    return json.load(io.open(P, encoding='utf-8'))

def save(d):
    json.dump(d, io.open(P, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)

def show():
    d = load()
    mode = 'fast' if (d.get('ctx_size') == 65536 and d.get('parallel') == 1) else \
           ('conc' if (d.get('ctx_size') == 98304 and d.get('parallel') == 2) else '自定义')
    print('当前档位: %s  ctx=%s parallel=%s' % (mode, d.get('ctx_size'), d.get('parallel')))

def main():
    if len(sys.argv) < 2 or sys.argv[1] == 'show':
        show(); return
    m = sys.argv[1]
    if m not in MODES:
        print('用法: python 切换档位.py fast|conc|show'); return
    d = load()
    d.update(MODES[m])
    save(d)
    print('已切换为 %s 档：ctx=%s parallel=%s' % (m, d['ctx_size'], d['parallel']))
    print('在千问里点一下「模型」按钮重新选当前模型即可生效（会重启推理服务）。')

if __name__ == '__main__':
    main()
