# -*- coding: utf-8 -*-
"""联网搜索与网页读取（web_search / fetch_url）。

为什么单独一个模块：
    她能读写文件、能跑命令、能看屏幕，但一直是个"关在屋里"的助手 ——
    知识停在训练截止那天。这个模块给她一双脚：出门查资料、把看到的带回来。

设计上的几条硬规矩：

1. **只用国内可达的引擎，且按语言分流。** 默认百度为中文第一顺位
   （中文长尾语义最准，查史料类问题能直接命中纪念馆/公祭网这类一手来源），
   360 做备用；英文查询反而走 Bing（它对英文不改写，对中文却会硬改成
   "南京旅游攻略"，实测连"南京大屠杀 遇难人数"都能返回南京市百科）。
   DuckDuckGo / Google 在国内直连不通，不做默认。全部解析 HTML，不要 API Key。

2. **必须带 Cookie。** 裸请求百度会被判成爬虫，回一个 1.4KB 的"安全验证"页；
   Bing 同样会降级成残缺结果。所以每个引擎第一次调用前先访问一次首页把
   BAIDUID 之类的 cookie 种下，之后复用同一个 opener，并做最小间隔节流。

3. **不引入第三方依赖。** urllib + re 就够，避免为了搜索让用户装包。
   HTML 解析故意写得"松"：选择器变了就退到更粗的规则，宁可摘要短一点，
   也不要整条结果消失。

4. **SSRF 防护。** fetch_url 是模型可调的，绝不能让它去摸 127.0.0.1 上的
   本机服务（模型端口、ComfyUI、本地管理接口）。解析域名后逐个 IP 检查，
   私有段/环回/链路本地一律拒绝。

5. **缓存 10 分钟 + 节流。** 用户流量敏感，同一句话问两遍不该出两次门；
   连续快速请求也正是触发验证码的最主要原因。

6. **搜索是只读行为。** 不改本机任何文件，因此不需要逐次弹窗确认；
   但开关默认跟随「联网搜索」设置项，关掉后工具根本不会暴露给模型。
"""

import re
import gzip
import json
import time
import socket
import ipaddress
import threading
import http.cookiejar
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout

from zx_tiers import VIEW_ONLY

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")

MAX_FETCH_BYTES = 2 * 1024 * 1024      # 单页最多读 2MB，防被大文件拖死
CACHE_TTL = 600                        # 10 分钟
CACHE_MAX = 80
DEFAULT_COUNT = 6
SEARCH_TIMEOUT = 8
SEARCH_BUDGET = 20                     # 一次搜索的总时间预算（秒）
FETCH_TIMEOUT = 20
MIN_INTERVAL = 0.8                     # 同一引擎两次请求的最小间隔（秒）

_CACHE = {}
_CACHE_LOCK = threading.Lock()


# ---------------- 基础网络 ----------------

class WebError(Exception):
    pass


def _cache_get(key):
    with _CACHE_LOCK:
        item = _CACHE.get(key)
        if not item:
            return None
        ts, data = item
        if time.time() - ts > CACHE_TTL:
            _CACHE.pop(key, None)
            return None
        return data


def _cache_put(key, data):
    with _CACHE_LOCK:
        if len(_CACHE) >= CACHE_MAX:
            oldest = min(_CACHE.items(), key=lambda kv: kv[1][0])[0]
            _CACHE.pop(oldest, None)
        _CACHE[key] = (time.time(), data)


def _is_public_host(host):
    """拒绝环回 / 私网 / 链路本地 / 保留地址。模型能调的东西必须挡死内网。"""
    if not host:
        return False
    h = host.strip("[]").lower()
    if h in ("localhost", "localhost.localdomain") or h.endswith(".local"):
        return False
    try:
        infos = socket.getaddrinfo(h, None)
    except Exception:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except Exception:
            continue
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            return False
    return True


def _ascii_url(url):
    """把 URL 里的非 ASCII 部分（中文路径/中文查询词）转成百分号编码。

    不加这层，用户贴一个中文链接（百科词条特别常见）就会在
    http.client 拼请求行时抛 UnicodeEncodeError('ascii' codec...)，
    报错信息跟"网址有问题"毫无关系，模型和用户都看不懂。
    """
    try:
        parts = urllib.parse.urlsplit(url)
    except Exception:
        return url
    if not parts.netloc:
        return url
    netloc = parts.netloc
    try:
        netloc = netloc.encode("idna").decode("ascii")
    except Exception:
        pass
    path = urllib.parse.quote(parts.path, safe="/%:@&=+$,;~!*'()")
    query = urllib.parse.quote(parts.query, safe="=&%:@+,;~/?:[]")
    frag = urllib.parse.quote(parts.fragment, safe="=&%:@+,;~/?:[]")
    return urllib.parse.urlunsplit((parts.scheme, netloc, path, query, frag))


def _check_url(url):
    """只放行 http/https 的公网地址。"""
    try:
        p = urllib.parse.urlsplit(url)
    except Exception:
        raise WebError("地址格式不对：%s" % url)
    if p.scheme not in ("http", "https"):
        raise WebError("只支持 http/https 地址")
    if not p.hostname:
        raise WebError("地址里没有主机名：%s" % url)
    if not _is_public_host(p.hostname):
        raise WebError("这个地址指向本机或内网，我不会去访问：%s" % p.hostname)
    return p


def _decode(raw, headers):
    """按 header 里的 charset 解码；没写就试 utf-8，再退 gb18030。

    很多国内站点 header 写 gb2312 但正文其实是 gbk 超集，
    直接按 gb2312 解会丢掉一部分字，所以这类一律改试 gb18030。
    """
    enc = ""
    try:
        m = re.search(r"charset=([\w-]+)", (headers.get("Content-Type") or "").lower())
        enc = m.group(1) if m else ""
    except Exception:
        enc = ""
    if not enc:
        m = re.search(rb'charset=["\']?([\w-]+)', raw[:4000], re.I)
        enc = m.group(1).decode("ascii", "ignore") if m else ""
    candidates = []
    if enc:
        if enc.lower() in ("gb2312", "gbk", "gb18030"):
            candidates = ["gb18030", "gbk"]
        else:
            candidates = [enc]
    candidates += ["utf-8", "gb18030"]
    for c in candidates:
        try:
            return raw.decode(c)
        except Exception:
            continue
    return raw.decode("utf-8", "replace")


# 每个引擎一套独立 cookie 罐 + opener，并记录上次请求时间用于节流
_ENGINE_IO = {}
_IO_LOCK = threading.Lock()

# ---------------- 运行期配置（代理 / 区域） ----------------
# 主程序在启动时、用户改设置时各调一次 configure()。
# 不直接 import 主程序，避免循环依赖（其他 *_tools 模块也是这个规矩）。
_CONF = {"proxy": "", "region": "auto"}
_CONF_LOCK = threading.Lock()

# 全球可达性探测结果缓存：不能每次搜索都拿 4 秒去试 Google
_GLOBAL = {"ts": 0.0, "ok": False, "via": ""}


def normalize_proxy(p):
    """把用户填的代理收成 urllib 认得的完整 URL。

    只支持 http/https 代理。socks5 需要额外装 PySocks，
    这里直接拒绝并让上层提示 —— 比让她悄悄连不上要好。
    """
    p = (p or "").strip()
    if not p:
        return ""
    if p.lower().startswith("socks"):
        return ""
    if "://" not in p:
        p = "http://" + p
    try:
        u = urllib.parse.urlsplit(p)
        if not u.hostname or not u.port:
            return ""
        if u.scheme not in ("http", "https"):
            return ""
    except Exception:
        return ""
    return p


def configure(proxy="", region="auto"):
    """更新代理与区域设置。代理一变，旧的连接池和冷却表全部作废。"""
    proxy = normalize_proxy(proxy)
    region = region if region in ("auto", "cn", "global") else "auto"
    with _CONF_LOCK:
        changed = _CONF["proxy"] != proxy
        _CONF["proxy"] = proxy
        _CONF["region"] = region
    if changed:
        with _IO_LOCK:
            _ENGINE_IO.clear()
        with _COOL_LOCK:
            _COOL.clear()
        _GLOBAL.update(ts=0.0, ok=False, via="")


def current_config():
    with _CONF_LOCK:
        return {"proxy": _CONF["proxy"], "region": _CONF["region"]}


def global_ready(timeout=4, force=False):
    """能不能访问真正的全球站点（拿 Google 当探针）。

    这台机器上 Google / DuckDuckGo / Wikipedia / BBC 全部直连超时，
    只有 GitHub、Hacker News、arXiv 这类能通。所以"全球搜索"不是开关，
    是 **网络环境的客观事实**：没代理就是没有，别假装有。
    探测结果缓存 5 分钟，避免每次搜索都白等 4 秒。
    """
    now = time.time()
    if not force and _GLOBAL["ts"] and now - _GLOBAL["ts"] < 300:
        return _GLOBAL["ok"], _GLOBAL["via"]
    with _CONF_LOCK:
        proxy = _CONF["proxy"]
    ok, via = False, ""
    try:
        st = _io_for("__probe__", None, UA, proxy)
        req = urllib.request.Request("https://www.google.com/generate_204")
        with st["opener"].open(req, timeout=timeout) as r:
            r.read(64)
            ok = 200 <= getattr(r, "status", 200) < 400
    except Exception:
        ok = False
    if ok:
        via = ("代理 " + proxy) if proxy else "直连"
    _GLOBAL.update(ts=now, ok=ok, via=via)
    return ok, via


def _io_for(name, warm_url=None, ua=None, proxy=None):
    """拿到该引擎专用的 opener；第一次使用时顺手访问首页种 cookie。

    这步是必需的，不是可选的优化：没 cookie 的百度会直接返回验证页，
    Bing 会退化成残缺结果。失败也不抛错 —— 有些引擎不种 cookie 也能用，
    让它带着空罐子去试，真失败再由上层报错。

    key 里带上代理：换了出口 IP，旧 cookie 和旧连接都该丢掉重来。
    """
    if proxy is None:
        with _CONF_LOCK:
            proxy = _CONF["proxy"]
    key = "%s|%s" % (name, proxy or "-")
    with _IO_LOCK:
        st = _ENGINE_IO.get(key)
        if st is not None and st["warm_tried"]:
            return st
    jar = http.cookiejar.CookieJar()
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    handlers.append(urllib.request.HTTPCookieProcessor(jar))
    opener = urllib.request.build_opener(*handlers)
    opener.addheaders = [
        ("User-Agent", ua or UA),
        ("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"),
        ("Accept-Language", "zh-CN,zh;q=0.9,en;q=0.6"),
        ("Accept-Encoding", "gzip, deflate"),
        ("Connection", "close"),
    ]
    st = {"jar": jar, "opener": opener, "last": 0.0, "warm_tried": True,
          "warm_ok": False, "lock": threading.Lock(), "proxy": proxy or ""}
    if warm_url:
        try:
            req = urllib.request.Request(warm_url)
            with opener.open(req, timeout=3) as r:
                # 必须把响应读完。只读前 2KB 就断开的话，百度首页后半程才下的
                # BAIDUID_BFESS 拿不到 —— 少了这个风控 cookie，搜索请求会被
                # 直接判成爬虫，回一个 1.4KB 的「百度安全验证」页（实测）。
                r.read(512 * 1024)
            st["warm_ok"] = True
        except Exception:
            pass
        # warm 本身也是一次请求，把节流起点推到现在，
        # 否则紧接着的搜索几乎是零间隔，等于刚进门就猛敲门
        st["last"] = time.time()
    with _IO_LOCK:
        _ENGINE_IO[key] = st
    return st


def _throttle(st):
    """同一引擎两次请求至少隔 MIN_INTERVAL 秒。"""
    with st["lock"]:
        wait = MIN_INTERVAL - (time.time() - st["last"])
        if wait > 0:
            time.sleep(wait)
        st["last"] = time.time()


# 代理"刚被证实不通"的时间点。配错端口是常事（7890 / 10809 / 1080 各家用得都不一样），
# 而一个错的代理会让**所有**请求都撞在同一堵墙上 —— 国内引擎明明直连好好的，
# 却因为走了一个死代理全部失败。所以失败一次就记住，两分钟内不再试它。
_PROXY_STATE = {"broken_until": 0.0, "broken_url": "", "last_note": ""}


def _looks_like_conn_error(e):
    msg = str(e).lower()
    return any(k in msg for k in ("refused", "10061", "timed out", "timeout",
                                  "连接", "拒绝", "unreachable", "proxy"))


def proxy_broken_note():
    """给上层的提示：最近踩到坏代理了吗。"""
    if time.time() < _PROXY_STATE["broken_until"]:
        return ("代理 %s 连不上，已临时改走直连。"
                "请检查端口填得对不对（Clash 常用 7890，v2rayN 常用 10809）。"
                % (_PROXY_STATE["broken_url"] or "?"))
    return ""


def _open(url, timeout, name=None, warm_url=None, max_bytes=MAX_FETCH_BYTES, ua=None, proxy=None):
    _check_url(url)
    if proxy is None:
        with _CONF_LOCK:
            proxy = _CONF["proxy"]
    # 最近证实不通的代理先别用，直连保住可用性
    if proxy and time.time() < _PROXY_STATE["broken_until"]:
        proxy = ""
    try:
        return _open_once(url, timeout, name, warm_url, max_bytes, ua, proxy)
    except WebError as e:
        if proxy and _looks_like_conn_error(e):
            _PROXY_STATE.update(broken_until=time.time() + 120,
                                broken_url=proxy,
                                last_note="代理不可达，已回退直连")
            try:
                return _open_once(url, timeout, name, warm_url, max_bytes, ua, "")
            except WebError:
                raise e
        raise


def _open_once(url, timeout, name=None, warm_url=None, max_bytes=MAX_FETCH_BYTES, ua=None, proxy=""):
    if name:
        st = _io_for(name, warm_url, ua, proxy)
        _throttle(st)
        opener = st["opener"]
    else:
        handlers = []
        if proxy:
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        opener = urllib.request.build_opener(*handlers)
        opener.addheaders = [("User-Agent", ua or UA),
                             ("Accept-Language", "zh-CN,zh;q=0.9,en;q=0.6"),
                             ("Accept-Encoding", "gzip, deflate"),
                             ("Connection", "close")]
    req = urllib.request.Request(_ascii_url(url))
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read(max_bytes)
            if "gzip" in (r.headers.get("Content-Encoding") or "").lower():
                try:
                    raw = gzip.decompress(raw)
                except Exception:
                    pass
            final = r.geturl() or url
            try:
                _check_url(final)
            except WebError:
                final = url
            return final, _decode(raw, r.headers)
    except WebError:
        raise
    except Exception as e:
        raise WebError("%s" % e)


def http_get(url, timeout=SEARCH_TIMEOUT, max_bytes=MAX_FETCH_BYTES):
    """GET 一个普通页面（不绑定搜索引擎的 cookie 罐）。"""
    return _open(url, timeout, max_bytes=max_bytes)


# ---------------- HTML 处理 ----------------

def _strip_tags(s):
    s = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", s or "")
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    for a, b in (("&nbsp;", " "), ("&ensp;", " "), ("&emsp;", " "),
                 ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"),
                 ("&quot;", '"'), ("&#39;", "'"), ("&middot;", "·"),
                 ("&#0183;", "·"), ("&ldquo;", "“"), ("&rdquo;", "”")):
        s = s.replace(a, b)
    s = re.sub(r"&#x?[0-9a-fA-F]{1,6};", " ", s)
    s = re.sub(r"[\u200b\u200e\u200f\ufeff]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _clean_url(u, base=""):
    u = (u or "").strip()
    if not u:
        return ""
    if u.startswith("//"):
        u = "https:" + u
    elif u.startswith("/") and base:
        u = base.rstrip("/") + u
    return u


def _clip(s, n):
    s = s or ""
    return s if len(s) <= n else s[:n].rstrip() + "…"


def _host_of(url):
    try:
        h = urllib.parse.urlsplit(url).hostname or ""
        return h[4:] if h.startswith("www.") else h
    except Exception:
        return ""


# ---------------- 各引擎解析 ----------------

def _parse_baidu(html):
    out = []
    blocks = re.split(r'<div[^>]*class="[^"]*c-container[^"]*"', html)[1:]
    for b in blocks:
        m = re.search(r"<h3[^>]*>(.*?)</h3>", b, re.S)
        if not m:
            continue
        a = re.search(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', m.group(1), re.S)
        if not a:
            continue
        title = _strip_tags(a.group(2))
        url = _clean_url(a.group(1), "https://www.baidu.com")
        if not title or not url:
            continue
        # 广告位常带"广告"角标，直接丢
        if "广告" in title or "推广" in title[:6]:
            continue
        snip = ""
        for pat in (r'<div[^>]*class="[^"]*c-abstract[^"]*"[^>]*>(.*?)</div>',
                    r'<span[^>]*class="[^"]*content-right[^"]*"[^>]*>(.*?)</span>',
                    r'<div[^>]*class="[^"]*c-span-last[^"]*"[^>]*>(.*?)</div>'):
            mm = re.search(pat, b, re.S)
            if mm:
                snip = _strip_tags(mm.group(1))
                if snip:
                    break
        out.append({"title": title, "url": url, "snippet": _clip(snip, 260),
                    "engine": "百度"})
    return out


def _parse_bing(html):
    out = []
    blocks = re.split(r'<li class="b_algo"', html)[1:]
    for b in blocks:
        b = b.split("</li>")[0]
        a = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, re.S)
        if not a:
            continue
        title = _strip_tags(a.group(2))
        url = _clean_url(a.group(1))
        if not title or not url:
            continue
        snip = ""
        mm = re.search(r'<p[^>]*class="[^"]*b_lineclamp[^"]*"[^>]*>(.*?)</p>', b, re.S) \
            or re.search(r"<p[^>]*>(.*?)</p>", b, re.S)
        if mm:
            snip = _strip_tags(mm.group(1))
        out.append({"title": title, "url": url, "snippet": _clip(snip, 260),
                    "engine": "Bing"})
    return out


def _parse_so360(html):
    out = []
    blocks = re.split(r'<li class="res-list', html)[1:]
    for b in blocks:
        m = re.search(r'<h3[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, re.S)
        if not m:
            continue
        url = _clean_url(m.group(1), "https://www.so.com")
        title = _strip_tags(m.group(2))
        if not title or not url:
            continue
        if "ai.so.com/search" in url:       # AI 聚合页不是真正的来源
            continue
        # 360 的图片/视频/地图站内搜索：点了跳到的是 360 自己的聚合页，
        # 不是能引用的一手来源，留着只会挤占位置
        if re.search(r"(image|video|map|pic)\.so\.com/", url):
            continue
        # 只滤掉纯站内跳转，垂搜入口（新闻/文库）本身有内容，留着当来源
        if re.search(r"(news|wenku)\.so\.com/(ns|s)\?", url) and "so.com/link" in url:
            continue
        snip = ""
        mm = re.search(r'<p[^>]*class="[^"]*res-desc[^"]*"[^>]*>(.*?)</p>', b, re.S) \
            or re.search(r'<p[^>]*class="[^"]*res-comm-con[^"]*"[^>]*>(.*?)</p>', b, re.S)
        if mm:
            snip = _strip_tags(mm.group(1))
        if not snip:
            # 没有专门的摘要容器时，退一步把整块去掉标题后的文字当摘要。
            # 360 有一部分结果的摘要是散在 div 里的，宁可用得糙一点，
            # 也别让模型只看到一行光秃秃的标题。
            rest = re.sub(r'(?s)<h3.*?</h3>', " ", b)
            rest = _strip_tags(rest)
            rest = re.sub(r"^(\.\.\.|…)+", "", rest).strip()
            if len(rest) > 30:
                snip = rest
        out.append({"title": title, "url": url, "snippet": _clip(snip, 260),
                    "engine": "360"})
    return out


def _parse_sogou(html):
    out = []
    blocks = re.split(r'<div class="vrwrap"', html)[1:]
    for b in blocks:
        m = re.search(r'<h3[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, re.S)
        if not m:
            continue
        url = _clean_url(m.group(1), "https://www.sogou.com")
        title = _strip_tags(m.group(2))
        if not title or not url:
            continue
        snip = ""
        for pat in (r'<p[^>]*class="[^"]*str_info[^"]*"[^>]*>(.*?)</p>',
                    r'<div[^>]*class="[^"]*str-text-info[^"]*"[^>]*>(.*?)</div>',
                    r'<div[^>]*class="[^"]*fz-mid[^"]*"[^>]*>(.*?)</div>'):
            mm = re.search(pat, b, re.S)
            if mm:
                snip = _strip_tags(mm.group(1))
                if snip:
                    break
        out.append({"title": title, "url": url, "snippet": _clip(snip, 260),
                    "engine": "搜狗"})
    return out


UA_MOBILE = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/122.0.0.0 Mobile Safari/537.36")


def _parse_so360_m(html):
    """360 移动版（m.so.com）。

    这是目前最可靠的一条中文路：响应快、几乎不封、结果对题，而且
    **真实地址就明明白白写在 data-url 的 u 参数里**（URL 编码过），
    解一下就能拿到原站链接，不必再发请求去跟跳转。
    """
    out = []
    blocks = re.split(r'<h3 class="res-title"', html)[1:]
    for b in blocks:
        m = re.search(r"^[^>]*>(.*?)</h3>", b, re.S)
        if not m:
            continue
        title = _strip_tags(m.group(1))
        if not title or "相关书籍" in title or "相关视频" in title or "相关人物" in title:
            continue
        url = ""
        # 优先 data-url 里的 u=，其次 alink 的 href
        for pat in (r'data-url="([^"]+)"', r'class=["\']?alink["\']?[^>]*href="([^"]+)"',
                    r'href="([^"]*m\.so\.com/jump[^"]*)"'):
            mm = re.search(pat, b)
            if not mm:
                continue
            cand = mm.group(1).replace("&amp;", "&")
            real = _unwrap_so360(cand)
            if real:
                url = real
                break
        if not url:
            continue
        # ai.so.com 是 360 自己的 AI 聚合页，不是来源网页
        if "ai.so.com" in url or "so.com/search" in url:
            continue
        # 摘要：res-con 里的文字。要先把「6个回答 / 2020年12月13日」这行
        # 元信息摘掉，再把 alink 里的正文留下 —— 360 移动版经常把摘要
        # 直接塞在链接文字里，不去掉 href 就等于把摘要丢了。
        snip = ""
        mm = re.search(r'<div class="res-con"[^>]*>(.*?)</div>', b, re.S)
        if mm:
            seg = re.sub(r"(?is)<p[^>]*class=\"?info\"?[^>]*>.*?</p>", " ", mm.group(1))
            snip = _strip_tags(seg)
            snip = re.sub(r"\d+个回答|[\d]{4}年[\d]{1,2}月[\d]{1,2}日|来源[:：]", " ", snip).strip()
        out.append({"title": title, "url": url, "snippet": _clip(snip, 260),
                    "engine": "360"})
    return out


def _unwrap_so360(u):
    """把 m.so.com/jump?u=<编码后的原址> 拆成原址。"""
    if not u:
        return ""
    if "so.com/jump" in u or "so.com/link" in u:
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)
            real = (qs.get("u") or [""])[0]
            if real.startswith("http"):
                return real
        except Exception:
            pass
        return ""
    return u


def _parse_bing_rss(html):
    """Bing 的官方 RSS 输出（format=rss）。

    不用 key、没有风控、结构是标准 RSS —— 英文查询走这条最稳。
    中文它照样会改写意图，所以只在英文时排第一。
    """
    out = []
    for it in re.findall(r"<item>(.*?)</item>", html, re.S):
        t = re.search(r"<title>(.*?)</title>", it, re.S)
        l = re.search(r"<link>(.*?)</link>", it, re.S)
        d = re.search(r"<description>(.*?)</description>", it, re.S)
        if not (t and l):
            continue
        out.append({"title": _strip_tags(t.group(1)),
                    "url": l.group(1).strip(),
                    "snippet": _clip(_strip_tags(d.group(1)) if d else "", 260),
                    "engine": "Bing"})
    return out


def _parse_quark(html):
    """夸克搜索（quark.sm.cn，阿里系移动端）。

    目前中文最好的一条路：结果里给的是**真实原站直链**
    （今日头条、百度百科、各政府站），不是跳转壳；
    页面也几乎不弹人机验证。结构上每条是一个 .qk-card 卡片。
    """
    out = []
    blocks = re.split(r'<div class="qk-card', html)[1:]
    for b in blocks:
        # 标题锚点：class 里带 titleLink 的那个 <a>
        a = re.search(r'<a[^>]*href="(https?://[^"]+)"[^>]*class="[^"]*titleLink[^"]*"', b) \
            or re.search(r'<a[^>]*class="[^"]*titleLink[^"]*"[^>]*href="(https?://[^"]+)"', b)
        url = a.group(1) if a else ""
        if not url:
            # 退一步：块里第一个外链，但仍要排除夸克站内的搜索/跳转
            for m in re.finditer(r'href="(https?://[^"]+)"', b):
                u = m.group(1)
                if "quark.sm.cn" in u or "sm.cn/s?" in u:
                    continue
                url = u
                break
        if not url or "quark.sm.cn" in url:
            continue
        # 标题
        mt = re.search(r'<div class="qk-title-text[^"]*"[^>]*>(.*?)</div>', b, re.S) \
            or re.search(r'<div class="qk-title[^"]*"[^>]*>(.*?)</div>', b, re.S)
        title = _strip_tags(mt.group(1)) if mt else ""
        if not title:
            continue
        # 摘要
        snip = ""
        for pat in (r'<div class="qk-desc[^"]*"[^>]*>(.*?)</div>',
                    r'<div class="qk-summary[^"]*"[^>]*>(.*?)</div>',
                    r'<div class="[^"]*qk-content[^"]*"[^>]*>(.*?)</div>'):
            mm = re.search(pat, b, re.S)
            if mm:
                snip = _strip_tags(mm.group(1))
                if snip:
                    break
        out.append({"title": title, "url": url, "snippet": _clip(snip, 260),
                    "engine": "夸克"})
    return out


def _parse_google(html):
    """Google 结果页。

    没有稳定的 class 可用（Google 天天改），所以按结构找：
    每个结果都是一个 <h3>，它的前面不远处就是承载真实链接的 <a>。
    往回最多看 400 字符，够覆盖 Google 现在嵌套的那层 div。
    """
    out = []
    for m in re.finditer(r"<h3[^>]*>(.*?)</h3>", html, re.S):
        title = _strip_tags(m.group(1))
        if not title:
            continue
        back = html[max(0, m.start() - 400):m.start()]
        a = None
        for am in re.finditer(r'<a[^>]+href="([^"]+)"', back):
            a = am
        if not a:
            continue
        url = a.group(1)
        if not url.startswith("http") or "google." in url:
            continue
        # 摘要：标题之后那一段，去掉导航噪音
        tail = html[m.end():m.end() + 900]
        snip = ""
        ms = re.search(r'<div[^>]*class="[^"]*VwiC3b[^"]*"[^>]*>(.*?)</div>', tail, re.S) \
            or re.search(r"<span[^>]*>(.*?)</span>", tail, re.S)
        if ms:
            snip = _strip_tags(ms.group(1))
        out.append({"title": title, "url": url, "snippet": _clip(snip, 260),
                    "engine": "Google"})
    return out


def _parse_ddg(html):
    """DuckDuckGo 的 html 版（html.duckduckgo.com），不是 JS 版。"""
    def _unwrap(u):
        # 链接形如 //duckduckgo.com/l/?uddg=<百分号编码的原址>
        if "uddg=" in u:
            try:
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)
                real = (qs.get("uddg") or [""])[0]
                if real.startswith("http"):
                    return real
            except Exception:
                pass
        return u

    out = []
    for m in re.finditer(
            r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            html, re.S):
        title = _strip_tags(m.group(2))
        url = _unwrap(m.group(1).replace("&amp;", "&"))
        if not title or not url.startswith("http"):
            continue
        tail = html[m.end():m.end() + 1200]
        ms = re.search(r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div|td)>', tail, re.S)
        snip = _strip_tags(ms.group(1)) if ms else ""
        out.append({"title": title, "url": url, "snippet": _clip(snip, 260),
                    "engine": "DuckDuckGo"})
    return out


def _api_wikipedia(query, count, timeout):
    """维基百科搜索 API。返回 JSON，比爬页面稳得多。"""
    url = ("https://en.wikipedia.org/w/api.php?action=query&list=search"
           "&srsearch=%s&srlimit=%d&format=json&utf8=1"
           % (urllib.parse.quote_plus(query), max(1, min(10, count))))
    _, body = _open(url, timeout, name="wiki")
    d = json.loads(body)
    out = []
    for it in (d.get("query") or {}).get("search", []):
        title = it.get("title") or ""
        if not title:
            continue
        out.append({
            "title": title,
            "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_")),
            "snippet": _clip(_strip_tags(it.get("snippet") or ""), 260),
            "engine": "Wikipedia",
        })
    return out


def _api_hn(query, count, timeout):
    """Hacker News（Algolia 官方接口）——全球技术圈在聊什么。"""
    url = ("https://hn.algolia.com/api/v1/search?query=%s&tags=story"
           "&restrictSearchableAttributes=title&hitsPerPage=%d"
           % (urllib.parse.quote_plus(query), max(1, min(15, count))))
    _, body = _open(url, timeout, name="hn")
    d = json.loads(body)
    out = []
    for h in (d.get("hits") or []):
        title = h.get("title") or h.get("story_title") or ""
        if not title:
            continue
        u = h.get("url") or ("https://news.ycombinator.com/item?id=%s" % h.get("objectID"))
        meta = "Hacker News · %s points · %s comments" % (
            h.get("points") or 0, h.get("num_comments") or 0)
        # 带上讨论正文（如果有）。只写"3 points · 0 comments"的话，
        # 相关性判断拿不到任何实词，会把整批结果误判成跑偏。
        story = _strip_tags(h.get("story_text") or "")
        snip = (story + " · " + meta) if story else meta
        out.append({"title": title, "url": u, "snippet": _clip(snip, 260),
                    "engine": "Hacker News"})
    return out


def _api_arxiv(query, count, timeout):
    """arXiv 论文检索。给"全球数据"补上学术这一块。"""
    url = ("https://export.arxiv.org/api/query?search_query=all:%s&max_results=%d"
           % (urllib.parse.quote_plus(query), max(1, min(10, count))))
    _, body = _open(url, timeout, name="arxiv")
    out = []
    for m in re.finditer(r"<entry>(.*?)</entry>", body, re.S):
        blk = m.group(1)
        t = re.search(r"<title>(.*?)</title>", blk, re.S)
        i = re.search(r"<id>(.*?)</id>", blk, re.S)
        s = re.search(r"<summary>(.*?)</summary>", blk, re.S)
        if not (t and i):
            continue
        out.append({
            "title": _strip_tags(t.group(1)),
            "url": i.group(1).strip(),
            "snippet": _clip(_strip_tags(s.group(1)), 260) if s else "",
            "engine": "arXiv",
        })
    return out


_ENGINES = {
    # ---- 全球（需要代理才通，没代理会被 global_ready 拦下） ----
    "google": {"search": "https://www.google.com/search?q={q}&hl=en&num={n}",
               "home": "", "parse": _parse_google, "ua": "desktop", "global": True},
    "ddg":    {"search": "https://html.duckduckgo.com/html/?q={q}",
               "home": "", "parse": _parse_ddg, "ua": "desktop", "global": True},
    "wiki":   {"search": "", "home": "", "api": _api_wikipedia, "global": True},
    # ---- 全球但直连可通（API，无风控） ----
    "hn":     {"search": "", "home": "", "api": _api_hn, "global": True, "direct": True},
    "arxiv":  {"search": "", "home": "", "api": _api_arxiv, "global": True, "direct": True},
    # ---- 国内 ----
    "quark":  {"search": "https://quark.sm.cn/s?q={q}",
               "home": "", "parse": _parse_quark, "ua": "mobile"},
    "so360m": {"search": "https://m.so.com/s?q={q}",
               "home": "", "parse": _parse_so360_m,
               "ua": "mobile"},
    "bingrss": {"search": "https://www.bing.com/search?q={q}&format=rss",
                "home": "", "parse": _parse_bing_rss, "ua": "mobile"},
    "sogou": {"search": "https://www.sogou.com/web?query={q}",
              "home": "https://www.sogou.com/", "parse": _parse_sogou},
    "baidu": {"search": "https://www.baidu.com/s?wd={q}&ie=utf-8&rn={n}",
              "home": "https://www.baidu.com/", "parse": _parse_baidu},
    "bing":  {"search": "https://cn.bing.com/search?q={q}&form=QBRE&setlang=zh-CN",
              "home": "https://cn.bing.com/", "parse": _parse_bing},
    "so360": {"search": "https://www.so.com/s?q={q}",
              "home": "", "parse": _parse_so360},
}


def _has_cjk(text):
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


# 技术/学术查询的特征词。HN 和 arXiv 是垂直源，不是通用搜索 ——
# 拿它们去查"世界杯冠军是谁"，只会端出一堆毫不相干的论文，
# 那比"没查到"更糟。所以先判断查询性质，再决定要不要动用它们。
_TECH_HINTS = (
    "python", "javascript", "typescript", "rust", "golang", "java", "c++", "sql",
    "react", "vue", "node", "docker", "kubernetes", "linux", "git", "api",
    "llm", "gpt", "transformer", "attention", "neural", "model", "dataset",
    "benchmark", "algorithm", "library", "framework", "compiler", "database",
    "paper", "arxiv", "research", "thesis", "quantum", "protein", "genome",
    "cuda", "gpu", "inference", "training", "embedding", "diffusion",
    "编程", "代码", "算法", "论文", "模型", "框架", "数据集", "编译",
)


def _is_techy(query):
    q = (query or "").lower()
    return any(w in q for w in _TECH_HINTS)


_DEBUG = False


def _engine_order(query, region=None):
    """按「查询语言 + 区域偏好 + 网络实况」决定出手顺序。

    先说不带引号的那件事：**这台机器没有翻墙**。
    实测直连可达的只有 GitHub / Hacker News / arXiv / Nature / The Verge，
    Google、DuckDuckGo、Wikipedia、BBC、路透、NYT 全部超时或被重置。
    所以"全球搜索"不是勾个开关就有的，它取决于有没有代理：
      · 配了代理且探针能打到 Google → 才把 google/ddg/wiki 排进去
      · 没代理 → 用能直连的 hn/arxiv 顶上，通用全球搜索如实告知做不到

    region 语义：
      cn      只用国内链路（最快最稳，但只有中文互联网）
      global  优先全球；没有代理时退到 hn/arxiv + 国内兜底，并明确标注
      auto    中文问题走国内（中文语义只有国内引擎懂），英文问题走全球
    """
    with _CONF_LOCK:
        region = region or _CONF["region"]
    if region not in ("auto", "cn", "global"):
        region = "auto"

    gok = False
    if region != "cn":
        try:
            gok, _ = global_ready()
        except Exception:
            gok = False

    # 国内链路：360 移动版最快最稳（真实地址就在 data-url 的 u 参数里），
    # Bing RSS 兜底（0.4 秒、几 KB、从不弹验证码）
    cn_chain = ("so360m", "quark", "so360", "bingrss")

    if region == "cn":
        return cn_chain
    if region == "global":
        if gok:
            return ("google", "ddg", "wiki", "hn", "arxiv", "bingrss")
        # 没有代理：能直连的全球源先上，剩下用国内引擎兜底（结果会标 weak/区域提示）
        return ("hn", "arxiv", "bingrss", "so360m")
    # auto
    if _has_cjk(query):
        # 中文问题：**先问懂中文的引擎**。
        # 实测 Bing 对"实体+属性"型中文查询会系统性改写：
        #   "北京 地铁 最新线路" → 北京市百科 / 北京旅游攻略
        #   "南京大屠杀 遇难人数" → 南京市百科
        # 它只有 0.4 秒这一条优点，但快而错没有意义。所以 Bing 退到保底位。
        # 有代理时插 google/ddg 看"外网怎么说"，仍排在中文引擎之后。
        if gok:
            return ("so360m", "google", "quark", "ddg", "so360", "bingrss")
        return ("so360m", "quark", "bingrss", "so360")
    # 英文问题：有代理就让 google 先上；没代理时**不要**把 Bing 排第一 ——
    # 实测 www.bing.com 解析到中国 CDN，把 "transformer attention mechanism"
    # 直接本地化成知乎/CSDN/菜鸟教程。要全球数据，就得先问能连通的全球源
    # （HN、arXiv 都是官方 API，稳定且真·全球），Bing 退居通用兜底。
    if gok:
        return (("google", "ddg", "hn", "wiki", "bingrss") if _is_techy(query)
                else ("google", "ddg", "wiki", "bingrss"))
    # 没代理时：
    #   技术/学术类 → 先问 HN 和 arXiv（真·全球，且直连可通）
    #   其他        → 老实走 Bing（中国区，但至少是通用搜索），
    #                 不要把"世界杯冠军"塞进 arXiv 里找一个不相干的答案
    if _is_techy(query):
        return ("hn", "arxiv", "bingrss", "so360m")
    return ("bingrss", "so360m", "quark")


# 引擎冷却：连着失败就歇一会儿。
# 风控不是"永久拒绝"，而是"这段时间别来"；继续硬敲只会让整次搜索在
# 四个引擎上轮流等超时（实测 23 秒），用户看到的是"卡住了"。
_COOL = {}
_COOL_LOCK = threading.Lock()
COOL_FAILS = 1          # 失败一次就冷却
COOL_SECONDS = 90       # 冷却时长


def _engine_cooling(name):
    with _COOL_LOCK:
        c = _COOL.get(name)
        return bool(c and c[1] > time.time())


def _engine_note(name, ok):
    with _COOL_LOCK:
        fails, until = _COOL.get(name, (0, 0.0))
        if ok:
            _COOL[name] = (0, 0.0)
            return
        fails += 1
        if fails >= COOL_FAILS:
            _COOL[name] = (fails, time.time() + COOL_SECONDS)
        else:
            _COOL[name] = (fails, 0.0)


def _run_engine(name, query, count, timeout):
    cfg = _ENGINES[name]
    # API 型引擎（维基/HN/arXiv）直接拿 JSON，不走 HTML 解析
    if cfg.get("api"):
        items = cfg["api"](query, count, timeout)
        if not items:
            raise WebError("接口没有返回结果")
        for it in items:
            it["site"] = _host_of(it["url"])
        return items[:max(count, 8)]
    ua = UA_MOBILE if cfg.get("ua") == "mobile" else UA
    url = cfg["search"].format(q=urllib.parse.quote_plus(query), n=count)
    final, html = _open(url, timeout, name=name, warm_url=cfg.get("home") or None, ua=ua)
    items = cfg["parse"](html)
    if not items:
        # 分清"被风控"和"改版了"：前者页面很短且出现验证字样，
        # 后者页面正常但没有能认出来的结构。报错要能指导下一步动作。
        low = html[:6000]
        blocked = len(html) < 12000 or ("验证" in low) or ("antispider" in low) \
            or ("captcha" in low.lower())
        if blocked:
            raise WebError("被引擎的人机验证拦住了（返回 %d 字节）" % len(html))
        raise WebError("页面能打开但没有解析出结果（%d 字节，可能改版了）" % len(html))
    for it in items:
        it["url"] = _clean_url(it["url"], cfg.get("home") or "")
        it["site"] = _host_of(it["url"])
    return items[:max(count, 8)]


# ---------------- 跳转链还原 ----------------

def _resolve_redirect(url, timeout=4):
    """把百度/360 的跳转链换成真实来源地址。

    为什么想还原：来源卡片点开应该是原站，模型也才判断得出权威性。
    现实是只有百度的 link 会老实回 302；360 的 /link?m= 是加密参数 + JS
    跳转，HTTP 层解不出来，硬试只是白等几秒。所以这里只对百度下手，
    其余原样返回，由 _is_search_hop 标出来告诉上层"这是个跳转壳"。
    """
    if not url or "baidu.com/link" not in url:
        return url
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                   "Connection": "close"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            final = r.geturl() or url
            try:
                _check_url(final)
            except WebError:
                return url
            return final
    except Exception:
        return url


_SEARCH_HOSTS = ("sogou.com", "so.com", "baidu.com", "bing.com", "360.cn")


def _is_search_hop(url):
    """判断这条链接是否还停在搜索引擎自己的跳转页上。

    搜狗/360 的 /link?url=... 在部分情况下不返回 302，而是给一个 JS 跳转页。
    这种链接对用户没有意义（点进去是一层壳），对模型判断权威性更是干扰，
    所以标出来、排到后面，而不是假装它是来源地址。
    """
    try:
        p = urllib.parse.urlsplit(url)
    except Exception:
        return False
    host = (p.hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in _SEARCH_HOSTS):
        return False
    return "link" in (p.path or "").lower() or p.path in ("/link", "/url")


def _relevance(query, items):
    """粗算这批结果跟查询对不对题。

    为什么要算：Bing 对中文有时会改写意图（"南京大屠杀 遇难人数"→南京旅游），
    但有时又准得惊人（"苏州 园林 门票"→苏州市政府票价表）。按引擎一刀切
    会把好结果也标成可疑。所以直接看内容：把查询切成词，看有几个词真的
    出现在标题/摘要里。命中越低越可能是跑偏了。
    """
    parts = [p.lower() for p in re.split(r"[\s,，、。？?！!：:；;·\-]+", query or "")
             if len(p) >= 2]
    # 纯数字 / 版本号 / 年份不参与判定。
    # "python 3.14 新特性" 里 3.14 几乎不会出现在标题，把它算进去会让一批
    # 完全对题的结果被误判成跑偏；而"北京 地铁 最新线路"里每个词都是实体，
    # 只命中"北京"就该算可疑。两者的区别不在命中率，在**分母是什么**。
    parts = [p for p in parts if not re.fullmatch(r"[\d.\-v]+|\d{4}年?", p, re.I)]
    if not parts:
        return 1.0
    blob = " ".join((it.get("title", "") + " " + it.get("snippet", ""))
                    for it in items[:6]).lower()
    hit = sum(1 for p in parts if p in blob)
    return hit / float(len(parts))


# 模型经常把整句请求当搜索词扔进来："帮我搜一下2026年诺贝尔文学奖是谁"。
# 原样丢给引擎，命中率会明显下降 —— 引擎会去匹配"帮我""搜一下"这些废话。
# 这里只剥掉最外层那层客套，不动机器可能需要的实词。
_QUERY_PREFIX = re.compile(
    r"^\s*(?:请|帮我|帮忙|麻烦|能不能|可以|你能|给我|我想|我要)?\s*"
    r"(?:搜索一下|搜索下|搜索|搜一下|搜下|搜|查一下|查下|查询|查一查|查|"
    r"找一下|找下|找一找|找|看看|了解一下|了解)\s*[：:,，、]?\s*")


def clean_query(q):
    """把"帮我查一下 XXX"收成"XXX"。返回 (清洗后, 原始)。"""
    raw = (q or "").strip()
    if not raw:
        return "", ""
    out = _QUERY_PREFIX.sub("", raw)
    out = re.sub(r"^[\s:：,，、]+", "", out)
    out = re.sub(r"[?？。!！\s]+$", "", out)
    # 剥完只剩一两个字多半是把实词也剥了，宁可退回原文
    if len(out) < 2:
        out = raw
    return out.strip(), raw


def _url_key(url):
    """URL 归一化：去协议、去 www、去 utm 尾巴、去末尾斜杠。

    跨引擎去重必须靠它。同一个页面，360 给的是 /link?m=xxx 跳转壳、
    Bing 给的是原站，光比字符串永远对不上；但归一后同站同路径就能认出来。
    """
    try:
        p = urllib.parse.urlsplit(url)
    except Exception:
        return url
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    qs = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=False)
          if not k.lower().startswith(("utm_", "spm", "from", "ref", "share"))]
    path = (p.path or "").rstrip("/")
    return host + path + ("?" + urllib.parse.urlencode(qs) if qs else "")


def _dedupe(items):
    """按"归一 URL"和"站点+标题"双键去重，顺序保持原样。"""
    seen_url, seen_title, out = set(), set(), []
    for it in items:
        ukey = _url_key(it.get("url", ""))
        tkey = (_host_of(it.get("url", "")),
                re.sub(r"\W+", "", it.get("title", ""))[:40])
        if ukey in seen_url or tkey in seen_title:
            continue
        seen_url.add(ukey)
        seen_title.add(tkey)
        out.append(it)
    return out


def _rank(items, query):
    """按"跟查询贴不贴题"重排，而不是按"哪个引擎先返回"。

    标题命中最值钱（用户在扫标题），摘要命中次之；有摘要的略加分，
    因为只有标题的结果给不了任何判断依据。分数相同就保持原引擎顺序
    （sorted 是稳定排序，这点很重要 —— 否则每次结果顺序都在抖）。
    """
    terms = [t.lower() for t in re.split(r"[\s,，、。？?！!：:；;·\-]+", query or "")
             if len(t) >= 2]
    if not terms:
        return items

    def score(it):
        title = (it.get("title") or "").lower()
        snip = (it.get("snippet") or "").lower()
        v = 0.0
        for t in terms:
            if t in title:
                v += 3.0
            elif t in snip:
                v += 1.0
        if snip:
            v += 0.5
        return v

    return sorted(items, key=score, reverse=True)


# ---------------- 对外接口 ----------------

def search(query, count=DEFAULT_COUNT, engine="auto", resolve=True, region=None):
    """搜索并返回结构化结果。

    engine : auto / 具体引擎名（google、ddg、hn、bingrss、so360m ...）
    region : auto / cn / global —— 决定走国内链路还是全球链路
    resolve: 是否还原百度的跳转链
    """
    query, raw_query = clean_query(query)
    if not query:
        raise WebError("没有给出搜索词")
    try:
        count = max(1, min(12, int(count)))
    except Exception:
        count = DEFAULT_COUNT

    with _CONF_LOCK:
        region = region or _CONF["region"]
    if region not in ("auto", "cn", "global"):
        region = "auto"

    key = ("s", query, count, engine, region)
    cached = _cache_get(key)
    if cached is not None:
        d = dict(cached)
        d["cached"] = True
        return d

    if engine in ("auto", "", None):
        order = _engine_order(query, region)
    elif engine in _ENGINES:
        # 点名要某个全球引擎但根本连不上：别白等，直接说清楚
        cfg = _ENGINES[engine]
        if cfg.get("global") and not cfg.get("direct"):
            gok, _ = global_ready()
            if not gok:
                raise WebError("「%s」在当前网络下连不上（需要代理）。"
                               "可以在设置里填写 HTTP 代理后再试。" % engine)
        order = (engine,)
    else:
        order = _engine_order(query, region)

    t0 = time.time()
    items, errors, used = [], [], []
    first_batch = []          # 首个引擎（Bing RSS）的原始结果，供后面判弃
    for i, name in enumerate(order):
        if time.time() - t0 > SEARCH_BUDGET:
            errors.append("已经花了 %d 秒，剩下的引擎先不试了" % int(time.time() - t0))
            break
        if _engine_cooling(name):
            errors.append("%s: 刚被风控，暂时跳过（%d 秒后恢复）"
                          % (name, int(_COOL.get(name, (0, 0))[1] - time.time())))
            continue
        # 动态超时：Bing RSS / HN / arXiv / 维基都是轻接口或官方 API，
        # 正常 0.4~2 秒就回。给它们 8 秒纯属浪费 —— 一旦不通，
        # 用户要干等 8 秒才轮到下一家。重型爬取（360/夸克）才配满额超时。
        tmo = 5 if name in ("bingrss", "hn", "arxiv", "wiki", "ddg") else SEARCH_TIMEOUT
        try:
            got = _run_engine(name, query, count, tmo)
            if i == 0:
                first_batch = list(got)
            items += got
            used.append(name)
            _engine_note(name, True)
        except Exception as e:
            errors.append("%s: %s" % (name, e))
            _engine_note(name, False)
        # 够数且对题才停。"够数"单独成立不行 —— Bing 给一堆南京旅游攻略
        # 也算够数，那等于把错误答案直接端上去。
        # 0.7 而不是 0.5：Bing 那批"北京市百科 + 北京旅游攻略"能凑到 0.67，
        # 靠的就是"北京"这个词反复出现。门槛设低了，她会停在似是而非的结果上。
        if len(_dedupe(items)) >= max(3, count - 1) and _relevance(query, items) >= 0.7:
            if _DEBUG: print("[dbg] stop at", name, len(_dedupe(items)), _relevance(query, items))
            break
        if _DEBUG: print("[dbg] continue after", name, "n=", len(_dedupe(items)), "rel=", round(_relevance(query, items),2))

    # 首个引擎明显跑偏、而后面补到了结果：把跑偏那批直接丢掉。
    # 不是"排到最后"——用户看不出哪条来自哪个引擎，混在一起只会让他
    # 以为资料本来就该这么杂。
    if first_batch and _relevance(query, first_batch) < 0.3:
        keep = [it for it in items if not any(it is b for b in first_batch)]
        if len(keep) >= 2:
            items = keep

    if not items:
        raise WebError("搜索没有拿到结果。" + ("；".join(errors) if errors else ""))

    items = _rank(_dedupe(items), query)

    if resolve:
        head = items[:max(count, 8)]
        todo = [it for it in head if "baidu.com/link" in it["url"]]
        if todo:
            with ThreadPoolExecutor(max_workers=4) as ex:
                resolved = list(ex.map(lambda it: _resolve_redirect(it["url"]), todo))
            for it, u in zip(todo, resolved):
                it["url"] = u
        # 顺序一律按引擎优先级保持原样。
        # 这里曾经按"是否跳转链"排过序，结果把 Bing 那几条跑偏的
        # "南京旅游"顶到了最前面 —— 排序不能压过召回顺序。
        for it in head:
            it["site"] = _host_of(it["url"])
            it["hop"] = _is_search_hop(it["url"])
        items = head

    # 兜底标记：改成按内容算相关性，而不是看"哪个引擎接住的"。
    # 实测 Bing 对"苏州 园林 门票"能给出苏州市政府的票价表（非常准），
    # 但对"量子计算 最新进展"会退回"什么是量子"（跑偏）。同样一家引擎，
    # 对同一类中文查询一对一错，所以只能看结果本身。
    rel = _relevance(query, items)
    weak = rel < 0.34
    gok, gvia = False, ""
    try:
        gok, gvia = global_ready()
    except Exception:
        pass
    # 没代理 + 想要全球数据 = 能力上限，必须说清楚，别让模型以为已经看到了全世界。
    # 中文问题不受影响（国内引擎本来就该干这个）；英文非技术类受影响最大。
    limited = (region in ("auto", "global")) and (not gok) and (not _has_cjk(query))
    limited_note = ""
    if limited:
        if _is_techy(query):
            limited_note = ("当前没有配置代理，只能覆盖全球技术/学术源"
                            "（Hacker News、arXiv）与中文互联网；"
                            "通用英文搜索结果会偏中国区。要完整全球数据请在设置里填写 HTTP 代理。")
        else:
            limited_note = ("当前没有配置代理，通用英文搜索拿不到真正的全球结果"
                            "（Google / DuckDuckGo / 维基百科均不可达）。"
                            "下面这批结果可能偏向中文站点，请谨慎使用；"
                            "要全球数据请在设置里填写 HTTP 代理。")
    data = {
        "ok": True,
        "query": query,
        "query_raw": raw_query,
        "region": region,
        "global_ok": bool(gok),
        "global_via": gvia,
        "engine": "+".join(used),
        "results": items[:count],
        "count": len(items[:count]),
        "seconds": round(time.time() - t0, 2),
        "errors": errors,
        "cached": False,
        "weak": weak,
        "limited": bool(limited),
        "limited_note": limited_note,
        "proxy_note": proxy_broken_note(),
        "relevance": round(rel, 2),
        "weak_note": ("这批结果和问题的关键词对不太上，可能搜偏了。"
                      "请逐条核对，明显不相关就别用，并如实告诉用户这次没查准。"
                      "换更短、更具体的关键词再搜一次也可能有用。") if weak else "",
    }
    _cache_put(key, data)
    return data


def fetch_page(url, max_chars=5000):
    """抓一个网页的正文，压成纯文本。

    正文提取不做完美的 readability（那要额外依赖），只做几件确定的事：
    先去掉脚本/样式/导航/页脚，再在 article/main/正文容器里挑**文本最长**的那个
    （以前取"第一个匹配"的容器，碰上页面上一个空的 .content 就只剩四个字），
    最后压平空白、按上限截断。
    """
    url = (url or "").strip()
    if not url:
        raise WebError("没有给出网址")
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url

    key = ("f", url, max_chars)
    cached = _cache_get(key)
    if cached is not None:
        d = dict(cached)
        d["cached"] = True
        return d

    t0 = time.time()
    final, html = http_get(url, timeout=FETCH_TIMEOUT)

    title = ""
    mt = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    if mt:
        title = _strip_tags(mt.group(1))

    cleaned = re.sub(r"(?is)<(script|style|noscript|svg|iframe)[^>]*>.*?</\1>", " ", html)
    cleaned = re.sub(r"(?is)<(nav|header|footer|aside|form)[^>]*>.*?</\1>", " ", cleaned)

    whole = _strip_tags(cleaned)
    best = ""
    for pat in (r"(?is)<article[^>]*>(.*?)</article>",
                r"(?is)<main[^>]*>(.*?)</main>",
                r'(?is)<div[^>]*(?:id|class)="[^"]*(?:article|content|post|main|detail|text)[^"]*"[^>]*>(.*?)</div>'):
        for mm in re.finditer(pat, cleaned):
            t = _strip_tags(mm.group(1))
            if len(t) > len(best):
                best = t
    # 容器至少要有整页的 35%，否则宁可整页（防止挑到一句版权声明）
    body = best if (best and len(best) > max(300, len(whole) * 0.35)) else whole
    body = re.sub(r"(分享|收藏|点赞|关注公众号|扫一扫|版权所有)[^\s]{0,20}", " ", body)
    body = re.sub(r"\s+", " ", body).strip()

    truncated = len(body) > max_chars
    data = {
        "ok": True,
        "url": final,
        "title": _clip(title, 160),
        "site": _host_of(final),
        "text": body[:max_chars] + ("…" if truncated else ""),
        "chars": len(body),
        "truncated": truncated,
        "seconds": round(time.time() - t0, 2),
        "cached": False,
    }
    _cache_put(key, data)
    return data


# ---------------- 给模型看的工具定义 ----------------

TOOL_WEB_SEARCH = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": (
            "联网搜索实时信息。用于：新闻、天气、比分、价格、软件最新版本、"
            "你不确定或知识可能过期的事实、需要给出处的问题。"
            "返回每条结果的标题、网址和摘要。拿到结果后请自己读摘要并组织答案，"
            "引用时把网址给用户；不要假装看过没有返回的网页。"
            "如果只是要某个具体网页的正文，用 fetch_url。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索词，像平时搜索那样写，越具体越好"},
                "count": {"type": "integer", "description": "要几条结果，默认 6，最多 12"},
            },
            "required": ["query"],
        },
    },
}

TOOL_FETCH_URL = {
    "type": "function",
    "function": {
        "name": "fetch_url",
        "description": (
            "打开一个网页，把正文读成纯文本。用于：搜索结果摘要不够、"
            "用户直接给了链接、需要核对原文细节。"
            "只能访问公网 http/https，不能访问本机或内网地址。"
            "长页面会被截断，只返回前一部分。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "完整网址，例如 https://example.com/page"},
                "max_chars": {"type": "integer", "description": "最多返回多少字符，默认 5000"},
            },
            "required": ["url"],
        },
    },
}

TOOLS = [TOOL_WEB_SEARCH, TOOL_FETCH_URL]
TOOL_NAMES = {t["function"]["name"] for t in TOOLS}


def build_tools(agent_on, tier, web_on):
    """联网搜索是只读外网行为，不碰本机文件，所以「仅可查看」档也给。"""
    if not web_on:
        return []
    return list(TOOLS)


def web_prompt(web_on):
    """注入系统提示词，让她知道什么时候该出门、什么时候不该。"""
    if not web_on:
        return ""
    return ("\n\n【联网搜索】你可以调用 web_search 查实时信息、fetch_url 读网页原文。"
            "需要最新事实、具体数字、新闻、价格、版本号，或你自己不确定时，先搜再答，"
            "不要凭印象编。答案里用到的外部信息要标出来源网址。"
            "搜不到或页面打不开就直说，不要虚构搜索结果。")


def execute(name, args, tier=VIEW_ONLY, approved=False, proxy=None, region=None, **_kw):
    """统一执行入口，返回 dict。风格与 file_tools / media_tools 一致。"""
    args = args or {}
    if proxy is not None or region is not None:
        configure(proxy if proxy is not None else current_config()["proxy"],
                  region if region is not None else current_config()["region"])
    try:
        if name == "web_search":
            return search(args.get("query"), args.get("count") or DEFAULT_COUNT,
                          region=args.get("region") or region)
        if name == "fetch_url":
            return fetch_page(args.get("url"), args.get("max_chars") or 5000)
        return {"ok": False, "error": "未知的联网工具: %s" % name}
    except WebError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": "联网操作失败：%s" % e}
