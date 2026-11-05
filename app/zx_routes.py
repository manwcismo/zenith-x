# -*- coding: utf-8 -*-
# 由 ZenithX.py 抽出的 HTTP 路由处理：GET 的 _h_* 与 POST 的 _p_*。
# 模块级依赖不直接 import，统一走 _ZX.<name> 读宿主模块的当前值，
# 这样 ZenithX.py 里对 CFG 等全局的重新绑定依然生效。
_ZX = None


def bind(host):
    global _ZX
    _ZX = host


class RoutesMixin:
    """把 94 个路由分支挂到 Handler 上；只读宿主模块的全局，不写。"""
    def _h_root(self, path):
        # 首页不要缓存，保证改完前端一刷新就是新版
        _page = _ZX.html_content
        try:
            if _ZX.zx_plugins is not None:
                _page = _ZX.zx_plugins.render_index(_ZX.html_content)
        except Exception:
            _page = _ZX.html_content
        body = _page.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store, must-revalidate')
        self.end_headers()
        self.wfile.write(body)

    def _h_api_ping(self, path):
        # 极轻量探针：只回答"后端在不在"，绝不碰模型。
        # 前端用它区分「后端还没起来」和「后端在、但模型还在加载」。
        self._json({"ok": True, "pid": _ZX.os.getpid()})

    def _h_cond(self, path):
        _ZX.zx_plugins.handle(self, path)

    def _h_logo(self, path):
        if _ZX.os.path.exists(_ZX.LOGO_PATH):
            self._serve_file(_ZX.LOGO_PATH, 'image/png')
        else:
            # logo 丢了也别回 404：页面上有 4 处 <img src="/logo">，
            # 一 404 就同时冒出四个碎图标（标题栏、侧栏、登录页、欢迎页）。
            # 回一张 1x1 透明 PNG，界面顶多是"这里没图"，不会花掉。
            self.send_response(200)
            self.send_header('Content-Type', 'image/png')
            self.send_header('Content-Length', str(len(_ZX._BLANK_PNG)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(_ZX._BLANK_PNG)

    def _h_media_prefix(self, path):
        name = _ZX.os.path.basename(_ZX.urllib.parse.unquote(path))
        if not _ZX.re.match(r'^[\w.\-]+\.(png|jpe?g|webp|gif|mp4|webm|mov|mkv)$', name, _ZX.re.I):
            return self._json({"error": "bad file"}, 400)
        self._serve_file(_ZX.os.path.join(_ZX.MEDIA_DIR, name))

    def _h_models_prefix(self, path):
        # 3D 模型（GLB/VRM）：只按文件名取，禁止目录穿越
        name = _ZX.os.path.basename(_ZX.urllib.parse.unquote(path))
        if not _ZX.re.match(r'^[\w.\-]+\.(glb|gltf|vrm|bin)$', name, _ZX.re.I):
            return self._json({"error": "bad file"}, 400)
        self._serve_file(_ZX.os.path.join(_ZX.DATA_DIR, 'models', name), cache="public, max-age=3600")

    def _h_vendor_prefix(self, path):
        # 前端依赖（three.js 等）：限制在 APP_DIR/vendor 之内
        rel = _ZX.urllib.parse.unquote(path[len('/vendor/'):]).lstrip('/')
        base = _ZX.os.path.normpath(_ZX.os.path.join(_ZX.APP_DIR, 'vendor'))
        full = _ZX.os.path.normpath(_ZX.os.path.join(base, rel)) if rel else base
        if full != base and not full.startswith(base + _ZX.os.sep):
            return self._json({"error": "bad path"}, 400)
        self._serve_file(full, cache="public, max-age=3600")

    def _h_haloflux_prefix(self, path):
        # 背景视觉层静态文件（lab.html + 音乐）。只允许读 HALO_DIR 里的东西。
        if not _ZX.HALO_OK:
            return self._json({"error": "haloflux not installed"}, 404)
        rel = _ZX.urllib.parse.unquote(path[len('/haloflux/'):]).lstrip('/')
        base = _ZX.os.path.normpath(_ZX.HALO_DIR)
        full = _ZX.os.path.normpath(_ZX.os.path.join(base, rel)) if rel else base
        if full != base and not full.startswith(base + _ZX.os.sep):
            return self._json({"error": "bad path"}, 400)
        if _ZX.os.path.isdir(full):
            full = _ZX.os.path.join(full, "lab.html")
        self._serve_file(full, cache="public, max-age=3600")

    def _h_api_auth_session(self, path):
        q = _ZX.urllib.parse.urlparse(self.path).query
        tok = _ZX.urllib.parse.parse_qs(q).get("token", [""])[0]
        u = _ZX._auth_by_token(tok)
        if not u:
            self._json({"ok": False, "error": "未登录或登录已过期"})
        else:
            self._json({"ok": True, "user": _ZX._auth_public(u)})

    def _h_api_auth_auto(self, path):
        # 本机免登录：机器指纹 + 系统账号都对得上就直接发 token
        u, why = _ZX._trust_check()
        if not u:
            self._json({"ok": False, "reason": why})
        else:
            db = _ZX._auth_users()
            u["last_login"] = _ZX.time.time()
            db["users"][u["uid"]] = u
            _ZX._auth_save(_ZX.AUTH_FILE, db)
            tok, exp = _ZX._auth_issue_token(u, 30)
            _ZX.logging.info("[登录] 本机免登录直接进入：%s（系统账号 %s）",
                         u.get("name"), _ZX._os_user() or "?")
            self._json({"ok": True, "token": tok, "expires": exp,
                        "user": _ZX._auth_public(u), "trusted": True})

    def _h_api_lock_state(self, path):
        d = _ZX._pattern_load()
        with _ZX._LOCK_LOCK:
            if not _ZX._LOCK.get("init"):
                _ZX._LOCK["init"] = True
                _ZX._LOCK["locked"] = bool(d.get("enabled"))
            locked = bool(_ZX._LOCK["locked"])
        self._json({"ok": True,
                    "enabled": bool(d.get("enabled")),
                    "has_pattern": bool(d.get("hash")),
                    "locked": locked and bool(d.get("hash")),
                    "idle_lock_min": int(d.get("idle_lock_min") or 5)})

    def _h_api_face_cam_poll(self, path):
        if _ZX.face_auth is None or _ZX.face_cam is None:
            self._json({"ok": False, "error": "人脸模块未加载"})
            return
        with _ZX._FACE_SESS_LOCK:
            mode = _ZX._FACE_SESS["mode"]
            state = _ZX._FACE_SESS["state"]
            uid = _ZX._FACE_SESS["uid"]
            started = _ZX._FACE_SESS["started"]
            shots = list(_ZX._FACE_SESS["shots"])
            tries = int(_ZX._FACE_SESS["tries"])
            live = dict(_ZX._FACE_SESS.get("live") or {})
        if state == "idle":
            self._json({"ok": True, "state": "idle"})
            return
        if state in ("done", "error"):
            with _ZX._FACE_SESS_LOCK:
                out = {"ok": True, "state": _ZX._FACE_SESS["state"],
                       "msg": _ZX._FACE_SESS["msg"], "result": _ZX._FACE_SESS["result"]}
            self._json(out)
            return
        if _ZX.time.time() - started > 90:
            _ZX.face_cam.cam.close()
            with _ZX._FACE_SESS_LOCK:
                _ZX._FACE_SESS.update({"state": "error", "msg": "太久没识别到，已自动关闭摄像头"})
            self._json({"ok": True, "state": "error", "msg": "太久没识别到，已自动关闭摄像头"})
            return
        frame = _ZX.face_cam.cam.grab()
        preview = _ZX.face_cam.cam.preview() if frame is not None else ""
        if frame is None:
            self._json({"ok": True, "state": "waiting", "msg": "摄像头还没出画面…",
                        "preview": preview})
            return
        f, info = _ZX.face_auth.embed_frame(frame)
        if f is None:
            self._json({"ok": True, "state": "scanning", "msg": str(info), "preview": preview})
            return
        # 每一帧都推进活体挑战：有脸就开始攒基准/记录转头幅度
        live_ok, live_msg, live = _ZX._face_live_step(live, info)
        with _ZX._FACE_SESS_LOCK:
            _ZX._FACE_SESS["live"] = live
        if mode == "login":
            known = _ZX._face_all()
            if not known:
                _ZX.face_cam.cam.close()
                with _ZX._FACE_SESS_LOCK:
                    _ZX._FACE_SESS.update({"state": "error", "msg": "本机还没有录入过人脸"})
                self._json({"ok": True, "state": "error", "msg": "本机还没有录入过人脸",
                            "preview": preview})
                return
            best_uid, best_score = None, 0.0
            for k_uid, feat in known:
                sc = _ZX.face_auth.similarity(f, feat)
                if sc > best_score:
                    best_uid, best_score = k_uid, sc
            if best_uid and best_score >= _ZX.face_auth.MATCH_THRESHOLD:
                # 认出来了不等于本人站在镜头前：先过活体挑战（要求真的转一下头），
                # 一张打印照片或屏幕截图在这里会被卡住。
                if not live_ok:
                    self._json({"ok": True, "state": "scanning", "msg": live_msg,
                                "score": round(best_score, 3), "liveness": False,
                                "preview": preview})
                    return
                db = _ZX._auth_users()
                user = (db.get("users") or {}).get(best_uid)
                if not user:
                    _ZX.face_cam.cam.close()
                    with _ZX._FACE_SESS_LOCK:
                        _ZX._FACE_SESS.update({"state": "error", "msg": "这个账号已不存在"})
                    self._json({"ok": True, "state": "error", "msg": "这个账号已不存在",
                                "preview": preview})
                    return
                user["last_login"] = _ZX.time.time()
                db["users"][best_uid] = user
                _ZX._auth_save(_ZX.AUTH_FILE, db)
                tok, exp = _ZX._auth_issue_token(user, 30)
                _ZX.face_cam.cam.close()
                with _ZX._FACE_SESS_LOCK:
                    _ZX._FACE_SESS.update({
                        "state": "done", "msg": "识别成功",
                        "result": {"token": tok, "expires": exp,
                                   "user": _ZX._auth_public(user),
                                   "score": round(best_score, 3)}})
                _ZX.logging.info("[人脸] %s 刷脸登录成功（相似度 %.3f）", user.get("name"), best_score)
                self._json({"ok": True, "state": "done", "msg": "识别成功",
                            "result": {"token": tok, "expires": exp,
                                       "user": _ZX._auth_public(user),
                                       "score": round(best_score, 3)},
                            "preview": preview})
                return
            tries += 1
            with _ZX._FACE_SESS_LOCK:
                _ZX._FACE_SESS["tries"] = tries
            self._json({"ok": True, "state": "scanning",
                        "msg": "没认出来，正对镜头再试（相似度 %.2f）" % best_score,
                        "score": round(best_score, 3), "preview": preview})
            return
        # 录入：攒够 5 帧取平均
        shots.append(f.tolist() if hasattr(f, "tolist") else f)
        with _ZX._FACE_SESS_LOCK:
            _ZX._FACE_SESS["shots"] = shots
        if len(shots) < 5:
            self._json({"ok": True, "state": "scanning",
                        "msg": "还要 %d 帧，保持不动…" % (5 - len(shots)),
                        "progress": len(shots), "preview": preview})
            return
        try:
            import numpy as _np
            avg = _ZX.face_auth.average([_np.asarray(x, dtype=_np.float32).reshape(1, -1)
                                     for x in shots])
            _ZX._face_save(uid, avg)
        except Exception as e:
            _ZX.face_cam.cam.close()
            with _ZX._FACE_SESS_LOCK:
                _ZX._FACE_SESS.update({"state": "error", "msg": "保存失败: %s" % e})
            self._json({"ok": True, "state": "error", "msg": "保存失败: %s" % e})
            return
        _ZX.face_cam.cam.close()
        with _ZX._FACE_SESS_LOCK:
            _ZX._FACE_SESS.update({"state": "done", "msg": "录入成功",
                               "result": {"enrolled": True}})
        _ZX.logging.info("[人脸] 录入完成（5 帧）")
        self._json({"ok": True, "state": "done", "msg": "录入成功",
                    "result": {"enrolled": True}, "preview": preview})

    def _h_api_face_status(self, path):
        q = _ZX.urllib.parse.urlparse(self.path).query
        tok = _ZX.urllib.parse.parse_qs(q).get("token", [""])[0]
        u = _ZX._auth_by_token(tok)
        st = _ZX.face_auth.status() if _ZX.face_auth is not None else {"available": False, "ready": False,
                                                              "error": "人脸模块未加载"}
        enrolled = _ZX._face_has(u["uid"]) if u else False
        _allowed = _ZX._face_allowed()
        self._json({"ok": True,
                    "available": bool(st.get("available")) and _allowed,
                    "bound": _allowed,
                    "ready": st.get("ready"),
                    "error": st.get("error") or "",
                    "enrolled": enrolled,
                    "registered": len(_ZX._face_all()),
                    "threshold": getattr(_ZX.face_auth, "MATCH_THRESHOLD", 0.42) if _ZX.face_auth else 0})

    def _h_api_auth_state(self, path):
        db = _ZX._auth_users()
        t = _ZX._trust_load()
        u, why = _ZX._trust_check()
        self._json({"ok": True,
                    "needs_setup": len(db.get("users") or {}) == 0,
                    "user_count": len(db.get("users") or {}),
                    "trust": {"enabled": bool(t.get("enabled")),
                              "valid": bool(u),
                              "reason": why,
                              "owner": t.get("name") or "",
                              "os_user": _ZX._os_user()}})

    def _h_api_cockpit(self, path):
        # 驾驶舱数据源：模型 + 显卡 + CPU + 内存，全部是本机的真实读数
        self._json(_ZX.cockpit_snapshot())

    def _h_api_status(self, path):
        self._json(_ZX.server_manager.status())

    def _h_api_image_status(self, path):
        # 前端轮询这个接口（GET），不要放到 do_POST 里
        if _ZX.image_service is None:
            self._json({"ok": False, "configured": False, "running": False,
                        "models": [], "error": "画图模块未加载"})
        else:
            st = _ZX.image_service.status()
            if not isinstance(st, dict):
                st = {"ok": False, "error": "status() 返回了非 dict"}
            st["ok"] = True
            port = st.get("port")
            st["url"] = f"http://127.0.0.1:{port}" if port else ""
            self._json(st)

    def _h_api_models(self, path):
        items = []
        cur_path = str(_ZX.CFG.get("model_file") or "")
        cur = _ZX.os.path.basename(cur_path)
        cur_key = _ZX.os.path.normcase(_ZX.os.path.abspath(cur_path)) if cur_path else ""
        seen = set()

        # 先定「当前到底走哪条路」：云端开着就走云端，本地模型一律不算当前。
        # 顺序必须在建列表之前 —— 否则本地项会按 cur_key 打勾、云端项按 enabled 打勾，
        # 两条同时成立 → 列表里出现两个 ✓（之前就是这个 bug）。
        cloud_on, cloud_name, cloud_model, cloud_prov = False, "", "", None
        if _ZX.cloud_api is not None:
            try:
                _cd = _ZX.cloud_api.load()
                _pid = _cd["active"].get("provider") or ""
                _cp = _ZX.cloud_api.get_provider(_pid)
                if _cp is not None:
                    cloud_prov = _cp
                    cloud_on = bool(_cd["active"].get("enabled"))
                    cloud_name = _cp.get("name") or _pid
                    cloud_model = _cd["active"].get("model") or ""
            except Exception as e:
                _ZX.logging.error("读取云端模型失败: %s", e)
        local_active = not cloud_on   # 云端开着时本地项一律不打勾

        def _size_text(nbytes):
            try:
                gb = float(nbytes) / (1024 ** 3)
                return ("%.1f GB" % gb) if gb >= 1 else ("%d MB" % max(1, int(gb * 1024)))
            except Exception:
                return ""

        # 1) 历史 profile（文件已消失的直接跳过 —— 消失的模型不再出现在列表里）
        try:
            names = sorted(x for x in _ZX.os.listdir(_ZX.DATA_DIR)
                           if x.startswith("profile_") and x.endswith(".json"))
        except Exception:
            names = []
        for fn in names:
            fp = _ZX.os.path.join(_ZX.DATA_DIR, fn)
            try:
                with open(fp, encoding="utf-8") as f:
                    d = _ZX.json.load(f)
            except Exception:
                continue
            mf = d.get("model_file") or ""
            if not (_ZX.os.path.isfile(mf) and mf.lower().endswith(".gguf")):
                continue
            k = _ZX.os.path.normcase(_ZX.os.path.abspath(mf))
            if k in seen:
                continue
            seen.add(k)
            try:
                st = _ZX.os.stat(mf)
            except OSError:
                continue
            items.append({
                "id": fn,
                "label": d.get("label") or _ZX.pretty_model_label(_ZX.os.path.basename(mf)),
                "desc": d.get("desc") or _size_text(st.st_size),
                "model": _ZX.os.path.basename(mf),
                "ctx": d.get("ctx_size"),
                "extra": " ".join(d.get("extra_args") or []),
                "active": local_active and (k == cur_key),
                "src": "profile",
            })

        # 2) 自动扫描：目录里每个 gguf 都是一条可切换项，不依赖任何配置文件
        scanned = _ZX.scan_gguf_models(_ZX.CFG.get("server_exe"))
        for m in scanned:
            k = _ZX.os.path.normcase(_ZX.os.path.abspath(m["path"]))
            if k in seen:
                continue
            seen.add(k)
            items.append({
                "id": "auto:" + m["path"],
                "label": _ZX.pretty_model_label(m["name"]),
                "desc": "自动发现 · " + _size_text(m["size"]),
                "model": m["name"],
                "ctx": _ZX.CFG.get("ctx_size"),
                "extra": "",
                "active": local_active and (k == cur_key),
                "src": "auto",
            })

        # 3) 云端模型：联网时可用，和本地模型混在同一个列表里，用 cloud: 前缀区分
        if cloud_prov is not None:
            try:
                for _m in (cloud_prov.get("models") or []):
                    items.append({
                        "id": "cloud:" + cloud_prov.get("id") + ":" + _m,
                        "label": str(_m),
                        "desc": ("当前在用 · " if (cloud_on and _m == cloud_model) else "") + "云端 · " + cloud_name,
                        "model": str(_m),
                        "ctx": None,
                        "extra": (cloud_prov.get("protocol") or "openai"),
                        "active": cloud_on and _m == cloud_model,
                        "src": "cloud",
                    })
            except Exception as e:
                _ZX.logging.error("列出云端模型失败: %s", e)

        # 当前模型若已经不在目录里（被删/被移走），前端要能标出来
        self._json({
            "ok": True,
            "models": items,
            "current": cur,
            "current_exists": bool(cur_key and cur_key in seen),
            "dir": _ZX.models_dir_of(_ZX.CFG.get("server_exe")),
            "scanned": len(scanned),
            "cloud_enabled": cloud_on,
            "cloud_name": cloud_name,
        })

    def _h_api_cloud_state(self, path):
        if _ZX.cloud_api is None:
            return self._json({"ok": False, "error": "云端模块未加载",
                               "enabled": False, "providers": [], "presets": []})
        self._json(_ZX.cloud_api.state_full())

    def _h_api_cloud_ping(self, path):
        if _ZX.cloud_api is None:
            return self._json({"ok": False, "error": "云端模块未加载"})
        self._json(_ZX.cloud_api.ping())

    def _h_api_kb_list(self, path):
        self._json({"ok": True, "docs": (_ZX.kb_service.list() if _ZX.kb_service else [])})

    def _h_api_logs(self, path):
        _q = _ZX.urllib.parse.parse_qs(_ZX.urllib.parse.urlparse(self.path).query)
        _src = (_q.get('src') or ['server'])[0]
        try:
            _tail = int((_q.get('tail') or ['400'])[0])
        except Exception:
            _tail = 400
        self._json(_ZX._logs_tail(_src, _tail))

    def _h_api_perf(self, path):
        self._json(_ZX._perf_info())

    def _h_api_meta(self, path):
        _mp = _ZX._llama_props()
        self._json({
            "model": {"path": _mp.get("model_path") or _ZX.CFG.get("model_file") or "",
                      "harmony": bool(_mp.get("harmony")),
                      "native_tools": bool(_mp.get("native_tools")),
                      "ok": bool(_mp.get("ok"))},
            "vision": _ZX.vision_manager.status(),
            "mmproj_on_main": bool(_ZX.CFG.get("mmproj_on_main")),
            "sd": {"url": _ZX.CFG.get("sd_url"), **_ZX.media_service.sd_info()},
            "comfy": {"url": _ZX.CFG.get("comfy_url")},
            "train": _ZX.train_service.status(),
            "lora_mounted": bool(_ZX.CFG.get("lora_path")),
            "data_dir": _ZX.DATA_DIR,
        })

    def _h_api_config(self, path):
        self._json(_ZX.CFG)

    def _h_api_train_status(self, path):
        self._json(_ZX.train_service.status())

    def _h_api_train_log(self, path):
        st = _ZX.train_service.status()
        self._json({"log": st["log_tail"], "running": st["running"]})

    def _h_api_comfy_poll_prefix(self, path):
        pid = path.rsplit('/', 1)[-1]
        self._json(_ZX.media_service.comfy_poll(pid))

    def _h_api_comfy_workflow_prefix(self, path):
        kind = path.rsplit('/', 1)[-1]
        if kind in ('t2v', 'i2v'):
            self._json({"workflow": _ZX.media_service.load_workflow(kind)})
        else:
            self._json({"error": "bad kind"}, 400)

    def _p_plugins(self, path):
        if _ZX.zx_plugins.handle(self, path):
            return True
        return _ZX._NEXT

    def _p_api_cloud_provider_save(self, path):
        if _ZX.cloud_api is None:
            return self._json({"ok": False, "error": "云端模块未加载"}, 503)
        d = self._read_obj()
        name = str(d.get("name") or "").strip()
        base = str(d.get("base_url") or "").strip()
        if not name:
            return self._json({"ok": False, "error": "起个名字吧"}, 400)
        if not _ZX.re.match(r'^https?://', base):
            return self._json({"ok": False, "error": "地址要以 http(s):// 开头"}, 400)
        try:
            p = _ZX.cloud_api.upsert_provider(
                str(d.get("id") or ""), name,
                str(d.get("protocol") or "openai"), base,
                str(d.get("api_key") or ""), d.get("models"),
                key_keep=bool(d.get("key_keep")))
        except Exception as e:
            _ZX.logging.error("保存云端服务失败: %s", _ZX.traceback.format_exc())
            return self._json({"ok": False, "error": str(e)[:200]}, 500)
        return self._json({"ok": True, "provider": _ZX.cloud_api.public(p)})

    def _p_api_cloud_provider_delete(self, path):
        if _ZX.cloud_api is None:
            return self._json({"ok": False, "error": "云端模块未加载"}, 503)
        d = self._read_obj()
        ok = _ZX.cloud_api.delete_provider(str(d.get("id") or ""))
        return self._json({"ok": ok})

    def _p_api_cloud_ping(self, path):
        if _ZX.cloud_api is None:
            return self._json({"ok": False, "error": "云端模块未加载"}, 503)
        d = self._read_obj()
        return self._json(_ZX.cloud_api.ping(str(d.get("provider") or "") or None))

    def _p_api_cloud_models(self, path):
        if _ZX.cloud_api is None:
            return self._json({"ok": False, "error": "云端模块未加载"}, 503)
        d = self._read_obj()
        pid = str(d.get("id") or "")
        if pid:
            p = _ZX.cloud_api.get_provider(pid)
            if p is None:
                return self._json({"ok": False, "error": "服务不存在"}, 404)
            base, key, proto = p.get("base_url"), p.get("api_key"), p.get("protocol")
        else:
            base, key = str(d.get("base_url") or ""), str(d.get("api_key") or "")
            proto = str(d.get("protocol") or "openai")
            if not _ZX.re.match(r'^https?://', base):
                return self._json({"ok": False, "error": "地址要以 http(s):// 开头"}, 400)
        names, err = _ZX.cloud_api.fetch_models(base, key, proto)
        if pid and names:
            try:
                _ZX.cloud_api.upsert_provider(pid, None, proto, base, None,
                                          models=names, key_keep=True)
            except Exception:
                pass
        return self._json({"ok": bool(names), "models": names, "error": err or ""})

    def _p_api_cloud_activate(self, path):
        if _ZX.cloud_api is None:
            return self._json({"ok": False, "error": "云端模块未加载"}, 503)
        d = self._read_obj()
        pid = str(d.get("id") or "")
        p = _ZX.cloud_api.activate(pid, d.get("model"), d.get("enabled"))
        if p is None:
            # 空 id = 关掉云端，回到本地模型
            _ZX._cloud_deactivate()
            return self._json({"ok": True, "enabled": False})
        en = _ZX.cloud_api.load()["active"].get("enabled")
        _ZX.logging.info("[云端] 切换到 %s / %s（enabled=%s）",
                     p.get("name"), (d.get("model") or ""), en)
        return self._json({"ok": True, "enabled": bool(en),
                           "provider": p.get("id"),
                           "model": _ZX.cloud_api.load()["active"].get("model")})

    def _p_api_cloud_chat(self, path):
        # 云端对话代理：密钥留在服务端，前端只发 OpenAI 形状的请求体。
        # 流式按 SSE 原样（Anthropic 已转换）吐回去，前端解析代码不用改。
        if _ZX.cloud_api is None:
            return self._json({"ok": False, "error": "云端模块未加载"}, 503)
        d = self._read_obj()
        if not isinstance(d, dict):
            return self._json({"ok": False, "error": "bad body"}, 400)
        p, model, err = _ZX.cloud_api.active_pair(str(d.get("provider") or "") or None,
                                              str(d.get("model") or "") or None)
        if p is None:
            return self._json({"ok": False, "error": err or "云端未启用"}, 400)
        stream = bool(d.get("stream", True))
        if not stream:
            data, e2 = _ZX.cloud_api.chat_once(p, model, d, timeout=300)
            if e2:
                return self._json({"ok": False, "error": e2}, 502)
            if isinstance(data, dict):
                data["ok"] = True
            return self._json(data)
        return self._stream_cloud(p, model, d)

    def _p_api_restart(self, path):
        ok = _ZX.server_manager.restart_server()
        return self._json({"ok": ok})

    def _p_api_auth_register(self, path):
        d = self._read_obj()
        name = str(d.get("username") or "").strip()
        pwd = str(d.get("password") or "")
        if not _ZX.re.fullmatch(r"[\w\u4e00-\u9fa5.\-]{2,24}", name):
            return self._json({"ok": False, "error": "用户名 2-24 位，只能用中英文、数字、. _ -"}, 400)
        if len(pwd) < 6:
            return self._json({"ok": False, "error": "密码至少 6 位"}, 400)
        if _ZX._auth_find(name):
            return self._json({"ok": False, "error": "这个用户名已经有人用了"}, 400)
        salt, h = _ZX._hash_pwd(pwd)
        uid = "u_" + _ZX.uuid.uuid4().hex[:12]
        db = _ZX._auth_users()
        db["users"][uid] = {
            "uid": uid, "name": name, "salt": salt, "hash": h,
            "created": _ZX.time.time(), "last_login": _ZX.time.time(),
        }
        _ZX._auth_save(_ZX.AUTH_FILE, db)
        u = db["users"][uid]
        _ZX._trust_autofill(u)
        tok, exp = _ZX._auth_issue_token(u, 30)
        _ZX.logging.info("[登录] 新建账号 %s", name)
        return self._json({"ok": True, "token": tok, "expires": exp,
                           "user": _ZX._auth_public(u)})

    def _p_api_auth_login(self, path):
        d = self._read_obj()
        name = str(d.get("username") or "").strip()
        pwd = str(d.get("password") or "")
        remember = bool(d.get("remember", True))
        u = _ZX._auth_find(name)
        if not u or not _ZX._verify_pwd(pwd, u.get("salt"), u.get("hash")):
            return self._json({"ok": False, "error": "用户名或密码不对"}, 401)
        db = _ZX._auth_users()
        u["last_login"] = _ZX.time.time()
        db["users"][u["uid"]] = u
        _ZX._auth_save(_ZX.AUTH_FILE, db)
        _ZX._trust_autofill(u)
        _ZX._lock_clear()
        tok, exp = _ZX._auth_issue_token(u, 30 if remember else 1)
        _ZX.logging.info("[登录] %s 登录成功", name)
        return self._json({"ok": True, "token": tok, "expires": exp,
                           "user": _ZX._auth_public(u)})

    def _p_api_auth_logout(self, path):
        d = self._read_obj()
        tok = str(d.get("token") or "")
        u = _ZX._auth_by_token(tok)
        with _ZX._AUTH_LOCK:
            _ZX._AUTH_TOKENS.pop(tok, None)
        # 退出登录视为"换人了"：撤掉本机免登录，
        # 下次用密码/人脸登录时会重新把那个人登记成主人。
        try:
            if u:
                db = _ZX._auth_users()
                t = db.get("trust")
                if isinstance(t, dict) and t.get("uid") == u.get("uid"):
                    db.pop("trust", None)
                    _ZX._auth_save(_ZX.AUTH_FILE, db)
                    _ZX.logging.info("[登录] %s 退出，已撤销本机免登录", u.get("name"))
        except Exception:
            pass
        return self._json({"ok": True})

    def _p_api_auth_trust(self, path):
        # 开/关"本机免登录"。开启时把当前登录账号登记为这台电脑的主人。
        d = self._read_obj()
        u = _ZX._auth_by_token(str(d.get("token") or ""))
        if not u:
            return self._json({"ok": False, "error": "登录已过期，请重新登录"}, 401)
        on = bool(d.get("enabled", True))
        if on:
            _ZX._trust_setup(u, True)
        else:
            db = _ZX._auth_users()
            t = db.get("trust")
            if isinstance(t, dict):
                t["enabled"] = False
                db["trust"] = t
                _ZX._auth_save(_ZX.AUTH_FILE, db)
        _ZX.logging.info("[登录] 本机免登录 %s（%s）", "开启" if on else "关闭",
                     u.get("name"))
        return self._json({"ok": True, "enabled": on,
                           "os_user": _ZX._os_user()})

    def _p_api_lock_set(self, path):
        dd = self._read_obj()
        u = _ZX._auth_by_token(str(dd.get("token") or ""))
        if not u:
            return self._json({"ok": False, "error": "登录已过期，请重新登录"}, 401)
        seq = _ZX._pattern_norm(dd.get("pattern"))
        if len(seq) < 4:
            return self._json({"ok": False, "error": "至少连 4 个点"}, 400)
        salt, h = _ZX._hash_pwd("-".join(str(x) for x in seq))
        d = _ZX._pattern_load()
        d.update({"salt": salt, "hash": h, "enabled": True,
                  "updated": _ZX.time.time(),
                  "idle_lock_min": int(dd.get("idle_lock_min") or d.get("idle_lock_min") or 5)})
        _ZX._pattern_save(d)
        with _ZX._LOCK_LOCK:
            _ZX._LOCK["locked"] = False
            _ZX._LOCK["init"] = True
        _ZX.logging.info("[锁] %s 设置了图案锁", u.get("name"))
        return self._json({"ok": True})

    def _p_api_lock_verify(self, path):
        dd = self._read_obj()
        d = _ZX._pattern_load()
        if not d.get("hash"):
            return self._json({"ok": False, "error": "还没有设置图案"}, 400)
        seq = _ZX._pattern_norm(dd.get("pattern"))
        if not _ZX._verify_pwd("-".join(str(x) for x in seq), d.get("salt"), d.get("hash")):
            return self._json({"ok": False, "error": "图案不对"}, 401)
        with _ZX._LOCK_LOCK:
            _ZX._LOCK["locked"] = False
        return self._json({"ok": True})

    def _p_api_lock_toggle(self, path):
        dd = self._read_obj()
        u = _ZX._auth_by_token(str(dd.get("token") or ""))
        if not u:
            return self._json({"ok": False, "error": "登录已过期"}, 401)
        d = _ZX._pattern_load()
        en = bool(dd.get("enabled"))
        if en and not d.get("hash"):
            return self._json({"ok": False, "error": "先设置一个图案"}, 400)
        d["enabled"] = en
        _ZX._pattern_save(d)
        with _ZX._LOCK_LOCK:
            _ZX._LOCK["locked"] = en
            _ZX._LOCK["init"] = True
        return self._json({"ok": True, "enabled": en})

    def _p_api_lock_lock(self, path):
        dd = self._read_obj()
        u = _ZX._auth_by_token(str(dd.get("token") or ""))
        if not u:
            return self._json({"ok": False, "error": "登录已过期"}, 401)
        d = _ZX._pattern_load()
        if not d.get("hash"):
            return self._json({"ok": False, "error": "还没有设置图案"}, 400)
        with _ZX._LOCK_LOCK:
            _ZX._LOCK["locked"] = True
        return self._json({"ok": True})

    def _p_api_lock_remove(self, path):
        dd = self._read_obj()
        u = _ZX._auth_by_token(str(dd.get("token") or ""))
        if not u:
            return self._json({"ok": False, "error": "登录已过期"}, 401)
        try:
            if _ZX.os.path.exists(_ZX.PATTERN_FILE):
                _ZX.os.remove(_ZX.PATTERN_FILE)
        except Exception as e:
            return self._json({"ok": False, "error": str(e)}, 500)
        with _ZX._LOCK_LOCK:
            _ZX._LOCK["locked"] = False
            _ZX._LOCK["init"] = True
        return self._json({"ok": True})

    def _p_api_face_enroll(self, path):
        if _ZX.face_auth is None:
            return self._json({"ok": False, "error": "人脸模块未加载"}, 503)
        d = self._read_obj()
        u = _ZX._auth_by_token(self._req_token(d))
        if not u:
            return self._json({"ok": False, "error": "登录已过期，请重新登录"}, 401)
        imgs = d.get("images") or []
        if not isinstance(imgs, list) or not imgs:
            return self._json({"ok": False, "error": "没有收到画面"}, 400)
        if len(imgs) >= 2 and len({str(x)[:8192] for x in imgs}) < 2:
            return self._json({"ok": False,
                               "error": "这几帧完全一样，像是同一张静态图；请对着镜头重新录入"}, 400)
        feats, errs = [], []
        for one in imgs[:6]:
            f, info = _ZX.face_auth.embed(one)
            if f is None:
                errs.append(str(info))
            else:
                feats.append(f)
        if len(feats) < 2:
            return self._json({"ok": False,
                               "error": "有效画面不足，请正对镜头、光线亮一点再试一次",
                               "detail": errs[:3]}, 400)
        feat = _ZX.face_auth.average(feats)
        _ZX._face_save(u["uid"], feat)
        _ZX.logging.info("[人脸] %s 录入完成（%d 帧）", u.get("name"), len(feats))
        return self._json({"ok": True, "frames": len(feats)})

    def _p_api_face_cam_start(self, path):
        if _ZX.face_auth is None or _ZX.face_cam is None:
            return self._json({"ok": False, "error": "人脸模块未加载"}, 503)
        d = self._read_obj()
        mode = str(d.get("mode") or "login")
        if mode not in ("login", "enroll"):
            return self._json({"ok": False, "error": "mode 只能是 login / enroll"}, 400)
        uid = ""
        if mode == "enroll":
            u = _ZX._auth_by_token(self._req_token(d))
            if not u:
                return self._json({"ok": False, "error": "登录已过期，请重新登录"}, 401)
            uid = u["uid"]
        if not _ZX._face_allowed():
            return self._json({"ok": False,
                               "error": "这台电脑没有启用面部登录（换机后自动失效）"}, 503)
        if not _ZX.face_auth.status().get("ready"):
            return self._json({"ok": False,
                               "error": _ZX.face_auth.status().get("error") or "人脸模型不可用"}, 503)
        if not _ZX.face_cam.cam.open():
            return self._json({"ok": False, "error": _ZX.face_cam.cam.err or "打不开摄像头"}, 503)
        with _ZX._FACE_SESS_LOCK:
            _ZX._FACE_SESS.update({"mode": mode, "state": "scanning", "msg": "请正对镜头",
                               "shots": [], "tries": 0, "result": None, "live": {},
                               "uid": uid, "started": _ZX.time.time()})
        return self._json({"ok": True, "mode": mode})

    def _p_api_face_cam_stop(self, path):
        if _ZX.face_cam is not None:
            _ZX.face_cam.cam.close()
        with _ZX._FACE_SESS_LOCK:
            _ZX._FACE_SESS.update({"state": "idle", "msg": "", "shots": [], "result": None,
                               "live": {}})
        return self._json({"ok": True})

    def _p_api_face_login(self, path):
        # 只靠一张图登入无法证明"本人站在镜头前"，举着照片就能过。
        # 默认关闭，需要的话在 config.json 里显式打开 face_photo_login。
        if not _ZX.CFG.get("face_photo_login"):
            return self._json({
                "ok": False,
                "error": "照片登录已默认关闭（照片无法证明是本人）；请用摄像头刷脸登录"}, 403)
        if _ZX.face_auth is None:
            return self._json({"ok": False, "error": "人脸模块未加载"}, 503)
        d = self._read_obj()
        f, info = _ZX.face_auth.embed(d.get("image"))
        if f is None:
            return self._json({"ok": False, "error": str(info)}, 400)
        known = _ZX._face_all()
        if not known:
            return self._json({"ok": False, "error": "本机还没有录入过人脸"}, 400)
        best_uid, best_score = None, 0.0
        for uid, feat in known:
            sc = _ZX.face_auth.similarity(f, feat)
            if sc > best_score:
                best_uid, best_score = uid, sc
        if not best_uid or best_score < _ZX.face_auth.MATCH_THRESHOLD:
            return self._json({"ok": False, "error": "没认出来，换个角度或调整光线",
                               "score": round(best_score, 3)}, 401)
        db = _ZX._auth_users()
        user = (db.get("users") or {}).get(best_uid)
        if not user:
            return self._json({"ok": False, "error": "这个账号已不存在"}, 404)
        user["last_login"] = _ZX.time.time()
        db["users"][best_uid] = user
        _ZX._auth_save(_ZX.AUTH_FILE, db)
        _ZX._trust_autofill(user)
        _ZX._lock_clear()
        tok, exp = _ZX._auth_issue_token(user, 30)
        _ZX.logging.info("[人脸] %s 刷脸登录成功（相似度 %.3f）", user.get("name"), best_score)
        return self._json({"ok": True, "token": tok, "expires": exp,
                           "user": _ZX._auth_public(user),
                           "score": round(best_score, 3)})

    def _p_api_face_remove(self, path):
        d = self._read_obj()
        u = _ZX._auth_by_token(self._req_token(d))
        if not u:
            return self._json({"ok": False, "error": "登录已过期"}, 401)
        try:
            if _ZX.os.path.exists(_ZX._face_path(u["uid"])):
                _ZX.os.remove(_ZX._face_path(u["uid"]))
        except Exception as e:
            return self._json({"ok": False, "error": str(e)}, 500)
        return self._json({"ok": True})

    def _p_api_touch(self, path):
        # 前端发消息 / 收到回答时打一下，告诉后端"我在用，别卸"
        _ZX.server_manager.touch()
        return self._json({"ok": True})

    def _p_api_winmode(self, path):
        # 无边框窗口开关：写进 client_config.json，下次启动才生效
        # （前端 settings 存在 localStorage，Python 读不到，只能单独落盘）
        d = self._read_obj()
        _ZX.CFG["frameless"] = d.get("frameless", True) is not False
        try:
            # 原子写 + CFG_LOCK：以前 open(...,'w') 直接截断再 dump，并发读配置会读到半截 JSON
            _ZX.save_json_atomic(_ZX.CONFIG_FILE, _ZX.CFG)
        except Exception as e:
            _ZX.logging.error(f"保存窗口模式失败: {e}")
        return self._json({"ok": True, "frameless": _ZX.CFG["frameless"]})

    def _p_api_model_unload(self, path):
        # 手动"释放显存"：立即停模型（外部拉起的也停）
        _ZX.server_manager.unload_model("manual")
        return self._json({"ok": True, "running": _ZX.server_manager.is_port_open()})

    def _p_api_model_load(self, path):
        _ZX.threading.Thread(target=_ZX.server_manager.start_server, daemon=True).start()
        return self._json({"ok": True})

    def _p_api_models_switch(self, path):
        d = self._read_obj()
        name = str(d.get("id") or "")
        newcfg = {}
        if name.startswith("cloud:"):
            # 切到云端模型：不碰本地 llama-server，只改"用谁聊天"的选择
            if _ZX.cloud_api is None:
                return self._json({"ok": False, "error": "云端模块未加载"}, 503)
            parts = name.split(":", 2)
            if len(parts) < 3:
                return self._json({"ok": False, "error": "非法 id"}, 400)
            p = _ZX.cloud_api.get_provider(parts[1])
            if p is None:
                return self._json({"ok": False, "error": "云端服务不存在"}, 404)
            _ZX.cloud_api.activate(p["id"], parts[2], True)
            _ZX.logging.info("切换模型 -> 云端 %s / %s", p.get("name"), parts[2])
            return self._json({"ok": True, "active": name, "model": parts[2],
                               "cloud": True})
        if name.startswith("auto:"):
            # 自动发现的模型：路径必须能在扫描结果里对上，
            # 这样既支持任意子目录，又不会被 ../../ 之类的路径穿越利用
            hit = _ZX.find_model_in_scan(name[5:], _ZX.CFG.get("server_exe"))
            if not hit:
                return self._json({"ok": False, "error": "模型文件不存在（可能刚被移走）"}, 404)
            mf = hit["path"]
            newcfg = {"model_file": mf}
        else:
            if not _ZX.re.match(r'^profile_[\w.\-]+\.json$', name):
                return self._json({"ok": False, "error": "非法 id"}, 400)
            pf = _ZX.os.path.join(_ZX.DATA_DIR, name)
            if not _ZX.os.path.exists(pf):
                return self._json({"ok": False, "error": "profile 不存在"}, 404)
            try:
                with open(pf, encoding="utf-8") as f:
                    newcfg = _ZX.json.load(f)
            except Exception as e:
                return self._json({"ok": False, "error": f"读取失败: {e}"}, 500)
            mf = newcfg.get("model_file") or ""
            if not (_ZX.os.path.isfile(mf) and mf.lower().endswith(".gguf")):
                return self._json({"ok": False, "error": "模型文件不存在: " + _ZX.os.path.basename(mf)}, 400)

        # 选回本地模型就把云端关掉：两边同时挂着只会让状态栏说谎
        try:
            _ZX._cloud_deactivate()
        except Exception:
            pass

        # 以当前完整配置为底，profile 只覆盖它自己有的键。
        # 原来直接 CFG.clear()+update(newcfg) 会把 profile 里没有的
        # permission_tier / workspace / agent_mode / screen_mode / media_mode 全删掉，
        # 写盘后 client_config.json 永久丢键，重启也恢复不了。
        merged = _ZX.load_config()
        protected = {"server_exe"}
        for k, v in newcfg.items():
            if k in merged and k not in protected:
                merged[k] = v
        # load_config() 会重跑视觉模型自动填充，可能覆盖 profile 里的 vision_model，
        # 所以 profile 里的视觉相关键要再覆盖一次
        for k in ("vision_model", "mmproj", "vision_gpu_layers", "vision_port"):
            if k in newcfg:
                merged[k] = newcfg[k]

        # 换模型时旧 mmproj 大概率对不上新的文本模型：GPT-OSS-20B 配
        # Qwen2.5-VL 的投影文件（n_embd 2880 vs 2048）会让服务 0.04 秒
        # 就退出，看门狗连崩三次后放弃 —— 表现就是状态栏永远"模型加载中"。
        # 这里提前摘掉，别等它崩。
        _mp_note = ""
        if merged.get("mmproj_on_main") and not _ZX._mmproj_matches(mf, merged.get("mmproj")):
            merged["mmproj_on_main"] = False
            _mp_note = ("新模型和原来的 mmproj 投影文件不配套，"
                        "已自动改为「识图走独立视觉服务」")
            _ZX.logging.warning(_mp_note)

        _ZX.save_json_atomic(_ZX.CONFIG_FILE, merged)
        with _ZX.CFG_LOCK:
            _ZX.CFG.clear()
            _ZX.CFG.update(merged)
        _ZX.logging.info("切换模型 -> " + _ZX.os.path.basename(mf))
        _ZX.server_manager.kill_port_owner()
        for _ in range(20):
            _ZX.time.sleep(0.5)
            if not _ZX.server_manager.is_port_open():
                break
        _ZX.server_manager.restart_server()
        return self._json({"ok": True, "active": name, "model": _ZX.os.path.basename(mf),
                           "note": _mp_note})

    def _p_api_reasoning(self, path):
        d = self._read_obj()
        if not isinstance(d, dict):
            return self._json({"ok": False, "error": "bad body"}, 400)
        try:
            budget = int(d.get("budget", -1))
        except Exception:
            return self._json({"ok": False, "error": "budget 需要整数"}, 400)
        if budget < -1:
            budget = -1
        # gpt-oss 一类的模型由 --reasoning-effort 控制思考强度（--reasoning-budget 对它无效）。
        # 连续滑杆产生的任意预算按区间映射：关/低 -> low，中 -> medium，高/Max -> high。
        effort_changed = False
        _mp = (_ZX.CFG.get("model_file") or "").lower()
        if budget < 0:
            _ne = "high"
        elif budget < 768:
            _ne = "low"
        elif budget < 4096:
            _ne = "medium"
        else:
            _ne = "high"
        with _ZX.CFG_LOCK:
            if _ne and "gpt-oss" in _mp and _ZX.CFG.get("reasoning_effort") != _ne:
                _ZX.CFG["reasoning_effort"] = _ne
                effort_changed = True
                try:
                    _ZX.save_json_atomic(_ZX.CONFIG_FILE, _ZX.CFG)
                except Exception:
                    pass
            old = _ZX.CFG.get("reasoning_budget")
            _ZX.CFG["reasoning_budget"] = budget
        try:
            _ZX.save_json_atomic(_ZX.CONFIG_FILE, _ZX.CFG)
        except Exception as e:
            _ZX.logging.error("保存推理预算失败: " + str(e))
        restarted = False
        # 实测（2026-10-27）：Qwen3 / HauhauCS 一类模板完全忽略 thinking_budget
        # 与 reasoning_budget——逐请求控制已由 chat_template_kwargs.enable_thinking
        # + max_tokens 硬上限承担，命令行 --reasoning-budget 对它们形同虚设。
        # 因此：只有 gpt-oss（--reasoning-effort 命令行真实生效）才允许重启；
        # 其余模型一律只存配置——绝不杀正在加载/推理的服务。
        if effort_changed:
            if _ZX.server_manager.is_port_open():
                # 关键：外部实例不会被 stop_server 停掉，必须按端口杀掉，新参数才写进命令行
                _ZX.server_manager.kill_port_owner()
                for _ in range(20):
                    _ZX.time.sleep(0.5)
                    if not _ZX.server_manager.is_port_open():
                        break
            restarted = _ZX.server_manager.restart_server()
        _ZX.logging.info(f"推理预算: {old} -> {budget} (restart={restarted})")
        return self._json({"ok": True, "budget": budget, "restarted": restarted})

    def _p_api_agent_tool(self, path):
        # 统一工具入口：按 name 分发到命令执行或文件操作。
        # 同样不信任前端 —— 写操作必须带 approved=true 且策略层再过一次。
        if _ZX.agent_tools is None or _ZX.file_tools is None:
            return self._json({"ok": False, "error": "工具模块未加载"}, 503)
        d = self._read_obj()
        if not isinstance(d, dict):
            return self._json({"ok": False, "error": "bad body"}, 400)
        name = str(d.get("name") or "")
        args = d.get("arguments")
        if not isinstance(args, dict):
            try:
                args = _ZX.json.loads(args or "{}")
            except Exception:
                args = {}
        if not isinstance(args, dict):
            args = {}
        approved = bool(d.get("approved"))
        tier = _ZX.agent_tools.normalize_tier(_ZX.CFG.get("permission_tier", 0))
        wd = _ZX.agent_tools.ensure_workdir(_ZX.CFG.get("workspace") or _ZX.agent_tools.DEFAULT_WORKDIR)
        try:
            if name == "run_command":
                try:
                    tmo = int(args.get("timeout") or _ZX.agent_tools.DEFAULT_TIMEOUT)
                except Exception:
                    tmo = _ZX.agent_tools.DEFAULT_TIMEOUT
                res = _ZX.agent_tools.run_command(args.get("command"), tier, wd,
                                              timeout=tmo, approved=approved)
            elif name == "read_file":
                res = _ZX.file_tools.read_file(args.get("path"), tier, wd,
                                           start_line=args.get("start_line", 1),
                                           max_lines=args.get("max_lines", 2000))
            elif name == "write_file":
                res = _ZX.file_tools.write_file(args.get("path"), args.get("content"),
                                            tier, wd, approved=approved,
                                            append=bool(args.get("append")))
            elif name == "edit_file":
                res = _ZX.file_tools.edit_file(args.get("path"), args.get("old_text"),
                                           args.get("new_text"), tier, wd,
                                           approved=approved,
                                           replace_all=bool(args.get("replace_all")))
            elif name == "list_dir":
                res = _ZX.file_tools.list_dir(args.get("path") or wd, tier, wd,
                                          pattern=args.get("pattern"))
            elif name == "find_files":
                res = _ZX.file_tools.find_files(args.get("path") or wd, tier, wd,
                                            pattern=args.get("pattern") or "*",
                                            recursive=args.get("recursive", True))
            elif name == "make_dir":
                res = _ZX.file_tools.make_dir(args.get("path"), tier, wd, approved=approved)
            elif _ZX.screen_tools is not None and name in _ZX.screen_tools.TOOL_NAMES:
                # 不信任前端：界面开关关掉了，模型硬猜一个工具名过来也必须拒绝，
                # 否则"用户以为屏幕功能没开、实际鼠标被点了"这种失控绝不能出现。
                if not _ZX.CFG.get("screen_mode", False):
                    return self._json({"ok": False, "denied": True,
                                       "error": "屏幕读取与操作功能未在设置里开启，"
                                                "我不会读取或操作你的屏幕。"}, 403)
                res = _ZX.screen_tools.execute(
                    name, args, tier, approved=approved,
                    save_dir=_ZX.MEDIA_DIR,
                    vision_fn=(_ZX._screen_vision if _ZX.CFG.get("screen_ocr", True) else None))
            elif _ZX.media_tools is not None and name in _ZX.media_tools.TOOL_NAMES:
                # 同样不信任前端：开关没开就必须拒绝，避免"用户以为没开、实际在烧积分出图"
                if not _ZX.CFG.get("media_mode", False):
                    return self._json({"ok": False, "denied": True,
                                       "error": "图片/视频功能未在设置里开启，"
                                                "我不会调用识图、生图或视频能力。"}, 403)
                res = _ZX.media_tools.execute(name, args, tier,
                                         ctx=_ZX._media_ctx(), approved=approved)
            else:
                return self._json({"ok": False, "error": f"未知工具: {name}"}, 400)
        except Exception as e:
            _ZX.logging.error(f"工具 {name} 执行异常: {e}")
            return self._json({"ok": False, "error": f"执行异常: {e}"}, 500)
        status = 200 if (res.get("ok") or not res.get("denied")) else 403
        return self._json(res, status)

    def _p_api_agent_run(self, path):
        # 只有用户在界面上点过"允许执行"才会带上 approved=true 到达这里
        if _ZX.agent_tools is None:
            return self._json({"ok": False, "error": "命令执行模块未加载"}, 503)
        d = self._read_obj()
        if not isinstance(d, dict):
            return self._json({"ok": False, "error": "bad body"}, 400)
        cmd = d.get("command")
        approved = bool(d.get("approved"))
        tier = _ZX.agent_tools.normalize_tier(_ZX.CFG.get("permission_tier", 0))
        wd = _ZX.agent_tools.ensure_workdir(_ZX.CFG.get("workspace") or _ZX.agent_tools.DEFAULT_WORKDIR)
        try:
            tmo = int(d.get("timeout") or _ZX.agent_tools.DEFAULT_TIMEOUT)
        except Exception:
            tmo = _ZX.agent_tools.DEFAULT_TIMEOUT
        res = _ZX.agent_tools.run_command(cmd, tier, wd, timeout=tmo, approved=approved)
        status = 200 if res.get("ok") or not res.get("denied") else 403
        return self._json(res, status)

    # ---------- 本地画图服务 ----------
    def _p_api_agent_check(self, path):
        # 前端在弹窗之前先问一下策略，提前把"一定不行"的命令挡掉
        if _ZX.agent_tools is None:
            return self._json({"ok": False, "error": "命令执行模块未加载"}, 503)
        d = self._read_obj()
        tier = _ZX.agent_tools.normalize_tier(_ZX.CFG.get("permission_tier", 0))
        wd = _ZX.agent_tools.ensure_workdir(_ZX.CFG.get("workspace") or _ZX.agent_tools.DEFAULT_WORKDIR)
        ok, why = _ZX.agent_tools.check_command((d or {}).get("command"), tier, wd)
        return self._json({"ok": bool(ok), "reason": why,
                           "tier": tier, "tier_name": _ZX.agent_tools.TIER_NAMES[tier],
                           "workdir": wd})

    def _p_api_image_start(self, path):
        if _ZX.image_service is None:
            return self._json({"ok": False, "error": "画图模块未加载"}, 503)
        # 同步等待会阻塞很久，这里放线程里跑，前端轮询 /api/image/status
        if _ZX.image_service.is_up():
            return self._json({"ok": True, "running": True, "message": "已在运行"})
        _ZX.threading.Thread(target=_ZX.image_service.start, daemon=True).start()
        return self._json({"ok": True, "starting": True,
                           "message": "正在启动画图服务（CPU 模式，约需 20-60 秒）…"})

    def _p_api_image_stop(self, path):
        if _ZX.image_service is None:
            return self._json({"ok": False, "error": "画图模块未加载"}, 503)
        return self._json(_ZX.image_service.stop())

    def _p_api_image_txt2img(self, path):
        if _ZX.image_service is None:
            return self._json({"ok": False, "error": "画图模块未加载"}, 503)
        d = self._read_obj()
        if not isinstance(d, dict):
            return self._json({"ok": False, "error": "bad body"}, 400)
        prompt = (d.get("prompt") or "").strip()
        if not prompt:
            return self._json({"ok": False, "error": "请先描述要画什么"}, 400)
        sd = _ZX.CFG.get("sd") or {}
        res = _ZX.image_service.txt2img(
            prompt=prompt,
            negative=d.get("negative") or _ZX.image_service.DEFAULT_NEGATIVE,
            steps=d.get("steps") or sd.get("steps") or 25,
            width=d.get("width") or sd.get("width") or 1024,
            height=d.get("height") or sd.get("height") or 1024,
            cfg=d.get("cfg") or sd.get("cfg") or 6.0,
            sampler=d.get("sampler") or sd.get("sampler") or "DPM++ 2M",
            seed=d.get("seed", -1),
            model=d.get("model") or _ZX.image_service.DEFAULT_MODEL,
        )
        return self._json(res, 200 if res.get("ok") else 500)

    def _p_api_perf_bench(self, path):
        return self._json(_ZX._perf_bench_start())

    def _p_api_config(self, path):
        data = self._read_obj()
        if not isinstance(data, dict):
            return self._json({"error": "bad body"}, 400)
        # 只接受“类型正确”的值。之前只判断键是否存在，于是 {"port":"abc"} 或
        # {"extra_args":"..."} 这类坏值会被写进 client_config.json，
        # 导致 is_port_open/build_cmd 抛 TypeError：模型永远起不来、/api/restart 永久失效。
        bad = []
        with _ZX.CFG_LOCK:
            for k, v in data.items():
                if k not in _ZX.CFG or k in ('server_exe',):
                    continue
                cur = _ZX.CFG[k]
                if k == 'extra_args':
                    ok_type = isinstance(v, list) and all(isinstance(x, str) for x in v)
                elif isinstance(cur, bool):
                    ok_type = isinstance(v, bool)
                elif isinstance(cur, int):
                    ok_type = isinstance(v, int) and not isinstance(v, bool)
                elif isinstance(cur, float):
                    ok_type = isinstance(v, (int, float)) and not isinstance(v, bool)
                elif isinstance(cur, str):
                    ok_type = isinstance(v, str)
                elif cur is None:
                    ok_type = isinstance(v, (str, int, float, bool)) or v is None
                else:
                    ok_type = isinstance(v, type(cur))
                if ok_type:
                    _ZX.CFG[k] = v
                else:
                    bad.append(k)
        try:
            _ZX.save_json_atomic(_ZX.CONFIG_FILE, _ZX.CFG)
        except Exception as e:
            return self._json({"error": f"写入配置失败: {e}"}, 500)
        return self._json({"ok": True, "rejected": bad})

    def _p_api_vision_start(self, path):
        _ZX.threading.Thread(target=_ZX.vision_manager.start_server, daemon=True).start()
        return self._json({"ok": True})

    def _p_api_vision_ensure(self, path):
        ok = _ZX.vision_manager.ensure_running(timeout=180)
        return self._json({"ok": bool(ok), "port": _ZX.CFG.get("vision_port", 8082)})

    def _p_api_vision_stop(self, path):
        _ZX.vision_manager.stop_server()
        return self._json({"ok": True})

    def _p_api_media_upload(self, path):
        data = self._read_obj()
        if not isinstance(data, dict):
            return self._json({"error": "bad body"}, 400)
        try:
            url = _ZX.media_service.save_data_url(data.get("dataUrl", ""))
        except ValueError as e:
            return self._json({"error": str(e)}, 400)
        return self._json({"ok": True, "url": url})

    # 这四个的 body 是参数表，函数内部直接 p.get(...)：以前把 _read_json() 原样传下去，
    # 数组/字符串体会 AttributeError 变 500；数字字段写坏（"steps":"abc"）会 ValueError 变 500。
    def _media_body(self):
        return self._read_obj()

    def _p_api_sd_txt2img(self, path):
        try:
            return self._json(_ZX.media_service.sd_txt2img(self._media_body()))
        except (TypeError, ValueError) as e:
            return self._json({"ok": False, "error": "参数不合法: %s" % e}, 400)

    def _p_api_sd_img2img(self, path):
        try:
            return self._json(_ZX.media_service.sd_img2img(self._media_body()))
        except (TypeError, ValueError) as e:
            return self._json({"ok": False, "error": "参数不合法: %s" % e}, 400)

    def _p_api_sd_info(self, path):
        return self._json(_ZX.media_service.sd_info())

    def _p_api_comfy_t2v(self, path):
        try:
            return self._json(_ZX.media_service.comfy_queue("t2v", self._media_body()))
        except (TypeError, ValueError) as e:
            return self._json({"ok": False, "error": "参数不合法: %s" % e}, 400)

    def _p_api_comfy_i2v(self, path):
        try:
            return self._json(_ZX.media_service.comfy_queue("i2v", self._media_body()))
        except (TypeError, ValueError) as e:
            return self._json({"ok": False, "error": "参数不合法: %s" % e}, 400)

    def _p_api_comfy_poll_prefix(self, path):
        pid = path.rsplit('/', 1)[-1]
        return self._json(_ZX.media_service.comfy_poll(pid))

    # ---------- 自我训练 ----------
    def _p_api_comfy_workflow_prefix(self, path):
        kind = path.rsplit('/', 1)[-1]
        data = self._read_obj()
        # 必须校验 kind：save_workflow 对任何非 't2v' 的值都写 i2v 文件。
        # 之前缺这一步，一个空 body 的 POST /api/comfy/workflow/i2v 就会把
        # 用户手调的工作流覆盖成 None（文件内容变成 "null"，且无法修复）。
        if kind not in ('t2v', 'i2v'):
            return self._json({"error": "bad kind"}, 400)
        if data.get("reset"):
            _ZX.media_service.save_workflow(kind, _ZX.json.loads(_ZX.json.dumps(_ZX.DEFAULT_T2V_WORKFLOW if kind == 't2v' else _ZX.DEFAULT_I2V_WORKFLOW)))
            return self._json({"ok": True, "workflow": _ZX.media_service.load_workflow(kind)})
        wf = data.get("workflow")
        if not isinstance(wf, dict) or not wf:
            return self._json({"error": "workflow 必须是非空 JSON 对象"}, 400)
        _ZX.media_service.save_workflow(kind, wf)
        return self._json({"ok": True})

    def _p_api_media_upload_raw(self, path):
        try:
            n = int(self.headers.get('Content-Length') or 0)
            raw_name = _ZX.urllib.parse.unquote(self.headers.get('X-Filename') or 'upload.bin')
            if n <= 0:
                return self._json({'ok': False, 'error': '空文件'})
            if n > 512 * 1024 * 1024:
                return self._json({'ok': False, 'error': '文件过大'})
            ext = _ZX.os.path.splitext(raw_name)[1].lower()[:10] or '.bin'
            _ZX.os.makedirs(_ZX.MEDIA_DIR, exist_ok=True)
            name = 'up_' + str(int(_ZX.time.time() * 1000)) + '_' + str(abs(hash(raw_name)) % 10000) + ext
            dst = _ZX.os.path.join(_ZX.MEDIA_DIR, name)
            remain = n
            with open(dst, 'wb') as f:
                while remain > 0:
                    chunk = self.rfile.read(min(1 << 20, remain))
                    if not chunk:
                        break
                    f.write(chunk)
                    remain -= len(chunk)
            return self._json({'ok': True, 'url': '/media/' + name, 'name': raw_name})
        except Exception as e:
            return self._json({'ok': False, 'error': str(e)})

    def _p_api_kb_add(self, path):
        d = self._read_obj()
        if _ZX.kb_service is None:
            return self._json({"ok": False, "error": "KB 未就绪"})
        return self._json(_ZX.kb_service.add(d.get("name") or "未命名", d.get("text") or ""))

    def _p_api_kb_search(self, path):
        d = self._read_obj()
        if _ZX.kb_service is None:
            return self._json({"ok": True, "hits": [], "text": ""})
        try:
            k = int(d.get("k") or 3)
        except Exception:
            k = 3
        try:
            mc = int(d.get("max_chars") or 3000)
        except Exception:
            mc = 3000
        return self._json(_ZX.kb_service.search(d.get("q") or "", k, mc, d.get("doc_id")))

    def _p_api_kb_list(self, path):
        return self._json({"ok": True, "docs": (_ZX.kb_service.list() if _ZX.kb_service else [])})

    def _p_api_logs(self, path):
        _qs = _ZX.urllib.parse.parse_qs(_ZX.urllib.parse.urlparse(self.path).query)
        _src2 = (_qs.get('src') or ['server'])[0]
        try:
            _t2 = int((_qs.get('tail') or ['400'])[0])
        except Exception:
            _t2 = 400
        return self._json(_ZX._logs_tail(_src2, _t2))

    def _p_api_kb_delete(self, path):
        d = self._read_obj()
        return self._json(_ZX.kb_service.delete(d.get("id") or "") if _ZX.kb_service else {"ok": True})

    def _p_api_file_preview(self, path):
        d = self._read_obj()
        fp = d.get("path") or ""
        try:
            if not fp:
                return self._json({"ok": False, "error": "缺少 path"}, 400)
            if not _ZX._preview_allowed(fp):
                return self._json({"ok": False, "error": "不在允许预览的目录内"}, 403)
            if not _ZX.os.path.exists(fp):
                return self._json({"ok": False, "error": "文件不存在"})
            if _ZX.os.path.getsize(fp) > 4 * 1024 * 1024:
                return self._json({"ok": False, "error": "文件太大"})
            with open(fp, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read(300000)
            return self._json({"ok": True, "path": fp, "size": _ZX.os.path.getsize(fp), "text": txt})
        except Exception as e:
            return self._json({"ok": False, "error": str(e)})

    def _p_api_train_sample(self, path):
        return self._json(_ZX.train_service.add_sample(self._read_obj()) or {"ok": True})

    def _p_api_train_examples(self, path):
        d = self._read_obj()
        try:
            k = int(d.get("k") or 3)
        except Exception:
            k = 3
        return self._json(_ZX.train_service.fewshot_examples(d.get("q") or "", k))

    def _p_api_train_clean(self, path):
        return self._json(_ZX.train_service.clean_samples())

    def _p_api_train_rate(self, path):
        d = self._read_obj()
        try:
            score = int(d.get("score", 0))
        except Exception:
            return self._json({"ok": False, "error": "score 需要整数"}, 400)
        _ZX.train_service.rate(d.get("id"), score)
        return self._json({"ok": True})

    def _p_api_train_export(self, path):
        n = _ZX.train_service.export_chatml()
        return self._json({"ok": True, "count": n, "path": _ZX.train_service.chatml_file})

    def _p_api_train_start(self, path):
        d = self._read_obj()
        return self._json(_ZX.train_service.start(int(d.get("rank", 8))))

    def _p_api_train_stop(self, path):
        return self._json(_ZX.train_service.stop())

    def _p_api_train_toggle(self, path):
        d = self._read_obj()
        _ZX.CFG["train_enabled"] = bool(d.get("enabled"))
        _ZX.save_json_atomic(_ZX.CONFIG_FILE, _ZX.CFG)
        return self._json({"ok": True, "enabled": _ZX.CFG["train_enabled"]})

    def _p_api_train_apply_lora(self, path):
        d = self._read_obj()
        enable = bool(d.get("enable"))
        # 明确区分“成功挂载”和“没有 LoRA 文件”，否则前端拿到永远存在的
        # lora_path 键（值为 ""）会提示“已挂载”，而实际什么都没挂。
        if enable and not _ZX.os.path.exists(_ZX.train_service.lora_file):
            return self._json({"ok": False, "lora_path": None,
                               "error": "还没有训练好的 self_lora.gguf"})
        _ZX.CFG["lora_path"] = _ZX.train_service.lora_file if enable else ""
        try:
            _ZX.save_json_atomic(_ZX.CONFIG_FILE, _ZX.CFG)
        except Exception as e:
            return self._json({"ok": False, "error": f"写入配置失败: {e}"}, 500)
        return self._json({"ok": True, "lora_path": _ZX.CFG["lora_path"]})

    def _p_api_train_gen_script(self, path):
        return self._json({"ok": True, **_ZX.train_service.gen_script_pack()})

    def _p_api_train_open_folder(self, path):
        try:
            _ZX.os.startfile(_ZX.TRAIN_DIR)
        except Exception as e:
            return self._json({"ok": False, "error": str(e)})
        return self._json({"ok": True})
