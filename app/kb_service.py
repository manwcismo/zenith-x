# -*- coding: utf-8 -*-
"""极简 BM25 知识库：把大文件切块建索引，按问题取回最相关片段。
不依赖任何第三方库，不占显存，索引存 JSON。"""
import hashlib, json, math, os, re, tempfile, time


def _tokens(text):
    """中文用字符二元组，英文/数字用词。够用且无需分词库。"""
    text = (text or "").lower()
    out = []
    for w in re.findall(r"[a-z0-9_]{2,}", text):
        out.append(w)
    cjk = re.findall(r"[\u4e00-\u9fff]", text)
    out.extend(a + b for a, b in zip(cjk, cjk[1:]))
    return out


def chunk_text(text, size=800, overlap=100):
    """按段落聚合成 ~size 字的块，带 overlap 避免切断上下文。"""
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        return []
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, buf = [], ""
    for p in paras:
        if len(buf) + len(p) + 1 <= size:
            buf = (buf + "\n" + p).strip()
        else:
            if buf:
                chunks.append(buf)
            if len(p) <= size:
                buf = p
            else:
                for i in range(0, len(p), size - overlap):
                    chunks.append(p[i:i + size])
                buf = ""
    if buf:
        chunks.append(buf)
    return chunks


class KB(object):
    def __init__(self, root):
        self.root = root
        self.docs = {}          # id -> {name, ts, chunks:[str], lens:[int]}
        os.makedirs(root, exist_ok=True)
        self._load()

    def _path(self, did):
        return os.path.join(self.root, did + ".json")

    def _load(self):
        for fn in os.listdir(self.root):
            if not fn.endswith(".json"):
                continue
            try:
                d = json.load(open(os.path.join(self.root, fn), encoding="utf-8"))
                if d.get("chunks"):
                    self.docs[d["id"]] = d
            except Exception:
                pass

    def _save(self, d):
        fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=self.root)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, self._path(d["id"]))

    def add(self, name, text):
        chunks = chunk_text(text)
        if not chunks:
            return {"ok": False, "error": "内容为空"}
        did = hashlib.md5(("%s|%d" % (name, len(text))).encode("utf-8")).hexdigest()[:12]
        d = {"id": did, "name": name, "ts": int(time.time()), "count": len(chunks),
             "chars": len(text), "chunks": chunks, "lens": [len(_tokens(c)) for c in chunks]}
        self.docs[did] = d
        self._save(d)
        return {"ok": True, "id": did, "chunks": len(chunks), "chars": len(text)}

    def list(self):
        return [{"id": d["id"], "name": d["name"], "chunks": d.get("count", 0),
                 "chars": d.get("chars", 0), "ts": d.get("ts")} for d in self.docs.values()]

    def delete(self, did):
        self.docs.pop(did, None)
        try:
            os.unlink(self._path(did))
        except Exception:
            pass
        return {"ok": True}

    def _index(self, docs):
        """把所有块的分词结果缓存起来。

        原来每次检索都要重算全部块的词频，而且算 idf 时对每个块又把所有块扫一遍
        （O(N²)）—— 库一大，单次检索就要几百毫秒到几秒，而这段耗时是直接加在
        用户"按下回车到看见第一个字"上的。索引只随文档变化失效，之后每次检索是 O(N)。
        """
        sig = tuple(sorted((d.get("id"), d.get("count"), d.get("ts")) for d in docs))
        cache = getattr(self, "_idx_cache", None)
        if cache and cache[0] == sig:
            return cache[1]
        chunks, df = [], {}
        for d in docs:
            for i, c in enumerate(d["chunks"]):
                toks = _tokens(c)
                tf = {}
                for t in toks:
                    tf[t] = tf.get(t, 0) + 1
                chunks.append((d, i, c, tf, len(toks)))
                for t in tf:
                    df[t] = df.get(t, 0) + 1
        avgdl = (sum(x[4] for x in chunks) / float(len(chunks))) if chunks else 1.0
        idx = {"chunks": chunks, "df": df, "avgdl": avgdl or 1.0, "n": len(chunks)}
        self._idx_cache = (sig, idx)
        return idx

    def search(self, q, k=3, max_chars=3000, doc_id=None):
        """BM25（k1=1.5, b=0.75）。返回最相关的若干块。"""
        qt = _tokens(q)
        if not qt:
            return {"ok": True, "hits": [], "text": ""}
        if doc_id:
            # 指定了文档就必须只查这一篇；文档刚被删掉时回空，不能悄悄退化成整库检索
            if doc_id not in self.docs:
                return {"ok": True, "hits": [], "text": ""}
            docs = [self.docs[doc_id]]
        else:
            docs = list(self.docs.values())
        if not docs:
            return {"ok": True, "hits": [], "text": ""}

        idx = self._index(docs)
        all_chunks, dfmap = idx["chunks"], idx["df"]
        if not all_chunks:
            return {"ok": True, "hits": [], "text": ""}
        avgdl, N = idx["avgdl"], idx["n"]
        k1, b = 1.5, 0.75
        qterms = set(qt)
        # idf 只跟查询词有关，先算一遍，循环里别再重复扫全库
        idf = {}
        for t in qterms:
            df = dfmap.get(t, 0)
            if df:
                idf[t] = math.log(1 + (N - df + 0.5) / (df + 0.5))

        scored = []
        for d, i, c, tf, dl in all_chunks:
            s = 0.0
            for t in qterms:
                f = tf.get(t)
                if not f:
                    continue
                s += idf.get(t, 0.0) * (f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / avgdl))
            if s > 0:
                scored.append((s, d["name"], i, c))
        scored.sort(key=lambda x: -x[0])

        hits, used, parts = [], 0, []
        for s, name, i, c in scored:
            # 命中块超长时截断而非整条丢弃：BM25 已按相关性排序，最相关的那段即使超长也该给一半
            if used + len(c) > max_chars:
                room = max_chars - used
                if room <= 0:
                    break
                c = c[:room]
            hits.append({"score": round(s, 2), "doc": name, "chunk": i, "chars": len(c)})
            parts.append("【%s · 第%d段】\n%s" % (name, i + 1, c))
            used += len(c)
            if len(hits) >= k:
                break
        return {"ok": True, "hits": hits, "text": "\n\n".join(parts), "chars": used}
