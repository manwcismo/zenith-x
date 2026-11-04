import io

p = 'ZenithX.py'
s = io.open(p, encoding='utf-8').read()

anchor = """            self._serve_file(os.path.join(MEDIA_DIR, name))
        elif path.startswith('/haloflux/'):"""
assert s.count(anchor) == 1, ('anchor', s.count(anchor))

add = """            self._serve_file(os.path.join(MEDIA_DIR, name))
        elif path.startswith('/models/'):
            # 3D 模型（GLB/VRM）：只按文件名取，禁止目录穿越
            name = os.path.basename(urllib.parse.unquote(path))
            if not re.match(r'^[\\w.\\-]+\\.(glb|gltf|vrm|bin)$', name, re.I):
                return self._json({"error": "bad file"}, 400)
            self._serve_file(os.path.join(DATA_DIR, 'models', name), cache="public, max-age=3600")
        elif path.startswith('/vendor/'):
            # 前端依赖（three.js 等）：限制在 APP_DIR/vendor 之内
            rel = urllib.parse.unquote(path[len('/vendor/'):]).lstrip('/')
            base = os.path.normpath(os.path.join(APP_DIR, 'vendor'))
            full = os.path.normpath(os.path.join(base, rel)) if rel else base
            if full != base and not full.startswith(base + os.sep):
                return self._json({"error": "bad path"}, 400)
            self._serve_file(full, cache="public, max-age=3600")
        elif path.startswith('/haloflux/'):"""

s = s.replace(anchor, add)
io.open(p, 'w', encoding='utf-8', newline='').write(s)
print('routes added, lines', s.count(chr(10)) + 1)
