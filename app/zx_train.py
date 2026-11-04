# -*- coding: utf-8 -*-
# 由 ZenithX.py 抽出的训练服务：TrainService（LoRA 脚本与训练进程）。
# 模块级依赖不直接 import，统一走 _ZX.<name> 读宿主的当前值，
# 这样 ZenithX.py 里对 CFG / DATA_DIR 等的重新绑定依然生效。

_ZX = None


def bind(host):
    global _ZX
    _ZX = host


class TrainService:
    """自我训练：手动开启后收集问答样本 -> 导出 ChatML -> llama-finetune 训练 LoRA -> 挂载。"""

    def __init__(self):
        self.process = None
        self._logf = None
        self.samples_file = _ZX.os.path.join(_ZX.TRAIN_DIR, "samples.jsonl")
        self.chatml_file = _ZX.os.path.join(_ZX.TRAIN_DIR, "train_chatml.txt")
        self.log_file = _ZX.os.path.join(_ZX.TRAIN_DIR, "train.log")
        self.lora_file = _ZX.os.path.join(_ZX.TRAIN_DIR, "self_lora.gguf")
        self.ckpt_file = _ZX.os.path.join(_ZX.TRAIN_DIR, "lora_checkpoint.gguf")
        self.help_cache = _ZX.os.path.join(_ZX.TRAIN_DIR, "finetune_help.txt")

    def _close_log(self):
        """关闭训练日志句柄（子进程继承后父进程要释放，否则每次训练泄漏一个句柄）。"""
        if self._logf:
            try:
                self._logf.close()
            except Exception:
                pass
            self._logf = None

    def load_samples(self):
        if not _ZX.os.path.exists(self.samples_file):
            return []
        items = []
        with open(self.samples_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        items.append(_ZX.json.loads(line))
                    except Exception:
                        pass
        return items

    def save_samples(self, samples):
        with _ZX.CFG_LOCK:
            d = _ZX.os.path.dirname(self.samples_file) or "."
            _ZX.os.makedirs(d, exist_ok=True)
            fd, tmp = _ZX.tempfile.mkstemp(prefix=".tmp_", suffix=".jsonl", dir=d)
            try:
                with _ZX.os.fdopen(fd, "w", encoding="utf-8") as f:
                    for s in samples:
                        f.write(_ZX.json.dumps(s, ensure_ascii=False) + "\n")
                    f.flush()
                    _ZX.os.fsync(f.fileno())
                _ZX.os.replace(tmp, self.samples_file)
            except Exception:
                try:
                    _ZX.os.unlink(tmp)
                except Exception:
                    pass
                raise

    def add_sample(self, data):
        """只收「完整问答对」：角色规范化(ai->assistant)、丢掉垃圾轮次、内容去重。

        以前是把整段会话原样塞进去（role 还写成 ai、连着两条 user），
        这种数据拿去微调只会把模型教坏，所以入口就拦住。
        """
        import hashlib
        raw = data.get("messages") or []
        norm = []
        for m in raw:
            if not isinstance(m, dict):
                continue
            role = m.get("role") or ""
            role = "assistant" if role in ("ai", "assistant", "model") else "user"
            content = (m.get("content") or "").strip()
            if content:
                norm.append({"role": role, "content": content})
        if not norm:
            return {"ok": False, "skipped": "empty"}
        user_idx = [i for i, m in enumerate(norm) if m["role"] == "user"]
        if not user_idx:
            return {"ok": False, "skipped": "no_question"}
        pair = norm[user_idx[-1]:]
        if len(pair) < 2 or pair[-1]["role"] != "assistant":
            return {"ok": False, "skipped": "incomplete_pair"}
        q, a = pair[0]["content"], pair[-1]["content"]
        if len(q) < 2 or q.isdigit():
            return {"ok": False, "skipped": "junk_question"}
        if len(a) < 8:
            return {"ok": False, "skipped": "short_answer"}
        key = hashlib.md5((q + "\x00" + a).encode("utf-8")).hexdigest()[:16]
        samples = self.load_samples()
        for s in samples:
            msgs = s.get("messages") or []
            if s.get("key") == key:
                return {"ok": True, "dup": True, "count": len(samples)}
            if len(msgs) == 2 and (msgs[0].get("content") or "").strip() == q \
                    and (msgs[-1].get("content") or "").strip() == a:
                return {"ok": True, "dup": True, "count": len(samples)}
        samples.append({
            "id": data.get("id") or key, "key": key,
            "ts": data.get("ts") or int(_ZX.time.time() * 1000),
            "score": data.get("score", 0),
            "messages": [{"role": "user", "content": q},
                         {"role": "assistant", "content": a}],
        })
        if len(samples) > 2000:
            samples = samples[-2000:]
        self.save_samples(samples)
        return {"ok": True, "count": len(samples)}

    def clean_samples(self):
        """把历史样本重写成规范格式，丢掉不完整的/垃圾的，返回前后条数。"""
        old = self.load_samples()
        kept, seen = [], set()
        for s in old:
            msgs = s.get("messages") or []
            norm = []
            for m in msgs:
                role = (m.get("role") or "")
                role = "assistant" if role in ("ai", "assistant", "model") else "user"
                c = (m.get("content") or "").strip()
                if c:
                    norm.append({"role": role, "content": c})
            ui = [i for i, m in enumerate(norm) if m["role"] == "user"]
            if not ui:
                continue
            pair = norm[ui[-1]:]
            if len(pair) < 2 or pair[-1]["role"] != "assistant":
                continue
            q, a = pair[0]["content"], pair[-1]["content"]
            if len(q) < 2 or q.isdigit() or len(a) < 8:
                continue
            key = q + "\x00" + a
            if key in seen:
                continue
            seen.add(key)
            kept.append({"id": s.get("id"), "ts": s.get("ts"),
                         "score": s.get("score", 0),
                         "messages": [{"role": "user", "content": q},
                                      {"role": "assistant", "content": a}]})
        self.save_samples(kept)
        return {"ok": True, "before": len(old), "after": len(kept)}

    def fewshot_examples(self, q, k=3, max_chars=1600):
        """按字符二元组重叠度挑出最相似的历史问答，拼成 few-shot 块。"""
        q = (q or "").strip()
        samples = self.load_samples()
        if not q or not samples:
            return {"ok": True, "count": 0, "block": ""}

        def grams(t):
            t = "".join(ch for ch in t if not ch.isspace())
            return set(t[i:i + 2] for i in range(max(0, len(t) - 1))) or {t}

        qg = grams(q[:400])
        scored = []
        for s in samples:
            msgs = s.get("messages") or []
            if len(msgs) < 2:
                continue
            u = (msgs[0].get("content") or "").strip()
            a = (msgs[-1].get("content") or "").strip()
            if len(u) < 2 or len(a) < 8:
                continue
            g = grams(u[:400])
            inter = len(qg & g)
            score = inter / float(len(qg | g) or 1)
            if inter < 4 or score < 0.18:
                continue
            if s.get("score"):
                score += 0.05
            scored.append((score, u, a))
        scored.sort(key=lambda x: -x[0])
        parts, used = [], 0
        for score, u, a in scored:
            seg = "用户：" + u[:300] + "\n助手：" + a[:600]
            if used + len(seg) > max_chars:
                break
            parts.append(seg)
            used += len(seg)
            if len(parts) >= k:
                break
        if not parts:
            return {"ok": True, "count": 0, "block": ""}
        block = ("\n\n【用户偏好的回答示例】（用户本人认可过的历史问答，"
                 "风格与详略向它们看齐，但不要照抄内容）\n" + "\n---\n".join(parts))
        return {"ok": True, "count": len(parts), "block": block}

    def rate(self, sid, score):
        samples = self.load_samples()
        for s in samples:
            if s.get("id") == sid:
                s["score"] = score
        self.save_samples(samples)

    @staticmethod
    def _clean_content(text):
        text = _ZX.re.sub(r"^\s*<?think>[\s\S]*?(?:</think>\s*|$)", "", text or "", flags=_ZX.re.I)
        text = _ZX.re.sub(r"\[已手动停止生成\][\s\S]*$", "", text)
        return text.strip()

    def export_chatml(self):
        samples = [s for s in self.load_samples() if (s.get("score", 0) is not None and s.get("score", 0) >= 0)]
        blocks = []
        for s in samples:
            lines = []
            for m in s.get("messages", []):
                role = "assistant" if m.get("role") == "ai" else m.get("role")
                if role not in ("system", "user", "assistant"):
                    continue
                content = self._clean_content(m.get("content", ""))
                if not content:
                    continue
                lines.append(f"<|im_start|>{role}\n{content}<|im_end|>")
            if lines:
                blocks.append("\n".join(lines))
        with open(self.chatml_file, "w", encoding="utf-8") as f:
            f.write("\n\n".join(blocks) + "\n")
        return len(blocks)

    def detect_exe(self):
        if _ZX.CFG.get("train_exe") and _ZX.os.path.exists(_ZX.CFG["train_exe"]):
            return _ZX.CFG["train_exe"]
        exe_dir = _ZX.os.path.dirname(_ZX.CFG["server_exe"])
        hits = _ZX.glob.glob(_ZX.os.path.join(exe_dir, "*finetune*.exe"))
        return hits[0] if hits else ""

    def _help_text(self, exe):
        if _ZX.os.path.exists(self.help_cache):
            with open(self.help_cache, "r", encoding="utf-8", errors="ignore") as f:
                return f.read()
        try:
            out = _ZX.subprocess.run([exe, "--help"], capture_output=True, timeout=25,
                                 creationflags=getattr(_ZX.subprocess, "CREATE_NO_WINDOW", 0))
            text = (out.stdout.decode("utf-8", "ignore") + out.stderr.decode("utf-8", "ignore"))
        except Exception as e:
            text = "获取帮助失败: " + str(e)
        with open(self.help_cache, "w", encoding="utf-8") as f:
            f.write(text)
        return text

    def start(self, rank=8):
        if self.process and self.process.poll() is None:
            return {"ok": False, "error": "训练已在运行中"}
        exe = self.detect_exe()
        if not exe:
            return {"ok": False, "error": "未找到 llama-finetune.exe，可以点“生成 Python 训练脚本包”走方案二"}
        n = self.export_chatml()
        if n < 3:
            return {"ok": False, "error": f"有效训练样本只有 {n} 条，建议至少 20~50 条再训练"}
        help_text = self._help_text(exe)

        def flag(*names):
            return next((x for x in names if x in help_text), None)

        cmd = [exe]
        m_flag = flag("--model-base", "-m")
        d_flag = flag("--train-data", "-f")
        ngl_flag = flag("--n-gpu-layers", "-ngl", "--n-gpu")
        if m_flag:
            cmd += [m_flag, _ZX.CFG["model_file"]]
        if d_flag:
            cmd += [d_flag, self.chatml_file]
        if ngl_flag:
            cmd += [ngl_flag, str(_ZX.CFG["gpu_layers"])]
        b_flag = flag("-b", "--batch-size")
        if b_flag:
            cmd += [b_flag, "1"]
        ga_flag = flag("--grad-acc")
        if ga_flag:
            cmd += [ga_flag, "8"]
        for f_name, val in (("--lora-r", rank), ("--lora-alpha", rank * 2)):
            if f_name in help_text:
                cmd += [f_name, str(val)]
        if "--lora-out" in help_text:
            cmd += ["--lora-out", self.lora_file]
        if "--checkpoint-out" in help_text:
            cmd += ["--checkpoint-out", self.ckpt_file, "--save-every", "50"]
        if "--train-only" in help_text:
            cmd += ["--train-only"]
        try:
            self._close_log()
            try:
                logf = open(self.log_file, "ab")
                self._logf = logf          # 保留引用，退出时/重开时关闭，避免句柄泄漏
            except Exception:
                logf = None
                self._logf = None
            kwargs = dict(cwd=_ZX.os.path.dirname(exe), stdout=logf or _ZX.subprocess.DEVNULL,
                          stderr=_ZX.subprocess.STDOUT if logf else _ZX.subprocess.DEVNULL)
            if _ZX.sys.platform == "win32":
                kwargs["creationflags"] = _ZX.subprocess.CREATE_NO_WINDOW
            self.process = _ZX.subprocess.Popen(cmd, **kwargs)
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write("\n\n==== 训练启动 %s ====\n%s\n" % (_ZX.time.strftime("%Y-%m-%d %H:%M:%S"), " ".join(cmd)))
            return {"ok": True, "cmd": " ".join(cmd)}
        except Exception as e:
            self._close_log()
            return {"ok": False, "error": str(e)}

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            return {"ok": True}
        return {"ok": False, "error": "没有正在运行的训练"}

    def status(self):
        samples = self.load_samples()
        approved = len([s for s in samples if (s.get("score") or 0) >= 0])
        running = bool(self.process and self.process.poll() is None)
        log_tail = ""
        if _ZX.os.path.exists(self.log_file):
            with open(self.log_file, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 3000))
                log_tail = f.read().decode("utf-8", "ignore")
        return {
            "enabled": bool(_ZX.CFG.get("train_enabled")),
            "total": len(samples),
            "approved": approved,
            "running": running,
            "exe": self.detect_exe(),
            "lora_exists": _ZX.os.path.exists(self.lora_file),
            "lora_path": self.lora_file,
            "lora_mounted": bool(_ZX.CFG.get("lora_path")),
            "chatml": self.chatml_file,
            "log_tail": log_tail,
        }

    def gen_script_pack(self):
        self.export_chatml()
        py_path = _ZX.os.path.join(_ZX.TRAIN_DIR, "train_q_lora.py")
        with open(py_path, "w", encoding="utf-8") as f:
            f.write(_ZX.QLORA_SCRIPT)
        guide_path = _ZX.os.path.join(_ZX.TRAIN_DIR, "训练说明_宝宝级教程.txt")
        with open(guide_path, "w", encoding="utf-8") as f:
            f.write(_ZX.TRAIN_GUIDE)
        return {"py": py_path, "guide": guide_path}
