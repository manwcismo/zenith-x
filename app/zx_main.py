# -*- coding: utf-8 -*-
# 由 ZenithX.py 抽出的启动流程：main。
# 模块级依赖不直接 import，统一走 _ZX.<name> 读宿主的当前值，
# 这样 ZenithX.py 里对 CFG / DATA_DIR 等的重新绑定依然生效。

_ZX = None


def bind(host):
    global _ZX
    _ZX = host


def main():
    args = _ZX.parse_args()
    if args["port"]:
        _ZX.CFG["ui_port"] = args["port"]
    elif args["web"] and _ZX.CFG.get("ui_port", 8081) == 8081:
        _ZX.CFG["ui_port"] = 8099  # 网页版默认 8099，避开桌面版 8081

    # 先把空闲卸载看门狗挂上：不管这次是复用已有进程还是新拉起，
    # 只要连着没人用，到点就把显存还回去。
    _ZX.server_manager.start_idle_watch()
    if _ZX.ctypes is not None:
        _ZX.threading.Thread(target=_ZX._metrics_sampler, daemon=True).start()
    _ZX.threading.Thread(target=_ZX.server_manager.start_server, daemon=True).start()
    # 视觉服务不再开机自启（避免与主模型同时加载抢显存导致崩溃），改为发图时按需拉起

    if args["web"]:
        # 纯网页模式：不依赖 pywebview，浏览器访问即可
        host, port = args["host"], _ZX.CFG["ui_port"]
        url = f"http://{host}:{port}"

        # 已有一个网页版在跑时，不重复绑定端口，直接打开浏览器
        already = False
        try:
            opener = _ZX.urllib.request.build_opener(_ZX.urllib.request.ProxyHandler({}))  # 绕过系统代理
            probe = opener.open(url + "/api/meta", timeout=3)
            already = probe.status == 200
        except Exception:
            already = False
        if already:
            print(f"检测到网页版已在运行：{url}，直接打开浏览器…")
            if not args["no_browser"]:
                _ZX.webbrowser.open(url)
            try:
                while True:
                    _ZX.time.sleep(1)
            except KeyboardInterrupt:
                pass
            return

        def _serve():
            try:
                _ZX.run_server(host, port)
            except OSError as e:
                print(f"\n[端口占用] {port} 端口已有程序在运行（可能网页版已启动）。")
                print(f"直接用浏览器打开 {url} 即可；如要重启，请先关闭旧窗口。错误：{e}")
                if not args["no_browser"]:
                    _ZX.webbrowser.open(url)
        _ZX.threading.Thread(target=_serve, daemon=True).start()
        _ZX.time.sleep(1)
        if not args["no_browser"]:
            try:
                _ZX.webbrowser.open(url)
            except Exception:
                pass
        print("=" * 60)
        print(" ZENITH-X · 网页版已启动")
        print(f" 用浏览器打开：{url}")
        print(" 关闭这个黑窗口（或按 Ctrl+C）即可停止服务")
        print("=" * 60, flush=True)
        try:
            while True:
                _ZX.time.sleep(1)
        except KeyboardInterrupt:
            print("\n正在停止模型服务…")
            _ZX.server_manager.unload_model("quit")
            _ZX.vision_manager.stop_server()
        return

    _ZX.threading.Thread(target=_ZX.run_server, daemon=True).start()
    # 原来这里固定 sleep(1)，等于白白多等 1 秒。改成轮询端口就绪，通常 0.2 秒内即可。
    _ui_port = _ZX.CFG["ui_port"]
    _t = _ZX.time.time()
    while _ZX.time.time() - _t < 10:
        with _ZX.socket.socket(_ZX.socket.AF_INET, _ZX.socket.SOCK_STREAM) as _s:
            _s.settimeout(0.2)
            if _s.connect_ex(("127.0.0.1", _ui_port)) == 0:
                break
        _ZX.time.sleep(0.05)
    if _ZX.webview is None:
        # 没装 pywebview 时自动退化为网页版
        print("未检测到 pywebview，自动以网页版模式运行…")
        url = f'http://127.0.0.1:{_ZX.CFG["ui_port"]}'
        _ZX.webbrowser.open(url)
        try:
            while True:
                _ZX.time.sleep(1)
        except KeyboardInterrupt:
            _ZX.server_manager.unload_model("quit")
            _ZX.vision_manager.stop_server()
        return
    _frameless = _ZX.CFG.get("frameless", True) is not False
    _api = _ZX._WinApi(1200, 820) if _frameless else None
    _ui_url = f'http://127.0.0.1:{_ZX.CFG["ui_port"]}'

    # 不同版本 pywebview 的 create_window / start 收的参数不一样（6.x 就把 icon
    # 从 create_window 挪到了 start）。这里一律按签名筛，绝不能再靠"抛 TypeError
    # 再逐个试"去猜——旧代码正是这么写的，而且它的兜底顺序是「先撤 frameless」，
    # 结果每次启动都静默退化成系统标题栏，设置里无边框还显示"开"。
    def _accepted(func):
        try:
            import inspect as _ins
            return set(_ins.signature(func).parameters)
        except Exception:
            return set()

    _cw_ok = _accepted(_ZX.webview.create_window)
    win_kwargs = dict(
        title='ZENITH-X',
        url=_ui_url,
        width=1200,
        height=820,
        background_color='#161616',
        min_size=(860, 600),
        # text_select 默认是 False —— pywebview 会往页面注入
        # body{user-select:none}，导致对话文字根本划不动、也没法复制。
        # 这里必须是关键字参数：dict() 调用里混进 'key': value 写法会直接语法报错。
        text_select=True,
    )
    # 无边框三件套必须一起上、一起撤：
    #   撤了 frameless 却留着 URL 上的 win=fr → 自绘的不画、系统的也没了，一条标题栏都没有。
    # 另外 icon 绝不能出现在 create_window 里（见上），它属于 start()。
    if _frameless and {'frameless', 'js_api'} <= _cw_ok:
        win_kwargs['frameless'] = True
        win_kwargs['js_api'] = _api
        # easy_drag 必须显式关掉！pywebview 的 easy_drag 是"window 级监听任意
        # mousedown"，而 DRAG_REGION_DIRECT_TARGET_ONLY 默认 False —— 等于
        # 页面上任何地方按下鼠标都能拖窗口。实测（合成事件）：
        #   easy_drag=True  → 在普通 div 上拖动，整个窗口跟着跑
        #   easy_drag=False → 普通 div 纹丝不动，只有 .pywebview-drag-region 能拖
        # 我们要的是后者：开着它，画图案锁会把窗口一起拖走，推理等级滑块也会拖着窗口跑。
        if 'easy_drag' in _cw_ok:
            win_kwargs['easy_drag'] = False
        # 只有真的建成了无边框窗口，才让前端画那条自绘标题栏
        win_kwargs['url'] = _ui_url + '/?win=fr'
    # 老版本没有的锦上添花项（text_select / min_size…）逐个剔掉，
    # 剔谁都牵连不到无边框——这就是以前那套「抛异常再猜」埋的雷。
    if _cw_ok:
        for _k in [k for k in list(win_kwargs) if k not in _cw_ok]:
            win_kwargs.pop(_k, None)
    try:
        window = _ZX.webview.create_window(**win_kwargs)
    except TypeError:
        # 还有没料到的不兼容：三件套整组撤掉，宁可用回系统标题栏也要能开
        for _k in ('frameless', 'easy_drag', 'js_api'):
            win_kwargs.pop(_k, None)
        win_kwargs['url'] = _ui_url
        try:
            window = _ZX.webview.create_window(**win_kwargs)
        except TypeError:
            # 最后兜底：只传必填的，宁可界面朴素一点也不能让用户打不开应用
            try:
                window = _ZX.webview.create_window(title='ZENITH-X', url=_ui_url)
            except TypeError:
                window = _ZX.webview.create_window(url=_ui_url)
    # private_mode=False + 固定 storage_path：否则 WebView2 用临时目录，
    # 每次关窗都会清掉 localStorage（会话历史、记忆、设置全部丢失）
    start_kwargs = {'private_mode': False, 'storage_path': _ZX.STORAGE_PATH}
    _ico = _ZX._resolve_app_icon()
    if _ico:
        start_kwargs['icon'] = _ico
    _st_ok = _accepted(_ZX.webview.start)
    if _st_ok:
        for _k in [k for k in list(start_kwargs) if k not in _st_ok]:
            start_kwargs.pop(_k, None)
    try:
        _ZX.webview.start(_ZX._zx_start_snap, **start_kwargs)
    except TypeError:
        # 兜底也不能丢 storage_path：丢了 WebView2 会用临时目录，localStorage 全清空
        try:
            _ZX.webview.start(_ZX._zx_start_snap, private_mode=False, storage_path=_ZX.STORAGE_PATH)
        except TypeError:
            try:
                _ZX.webview.start(_ZX._zx_start_snap)
            except TypeError:
                _ZX.webview.start()
    # 开了「模型常驻」就不要关模型：下次打开界面才能秒开。
    # 常驻开关由 keepalive.py 维护，文件在 zx_data/model_keepalive.json。
    if _ZX.keepalive_enabled():
        _ZX.logging.info("模型常驻已开启，关闭界面但保留模型服务。")
    else:
        # 不留残骸：自己拉起的 terminate，外部拉起的按端口杀掉。
        # 以前只 stop_server()，遇到外部实例（keepalive / 手动启动）就停不掉，
        # 关掉界面后那个 llama-server 还挂在后台占着显存。
        _ZX.server_manager.unload_model("quit")
    _ZX.vision_manager.stop_server()
