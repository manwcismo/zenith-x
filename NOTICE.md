# 第三方组件与许可（NOTICE）

本仓库（ZENITH-X）自带若干第三方组件。它们各自的许可条款独立于本项目，
分发程序时必须一并保留相应的许可证文本与署名。下面逐项列出**实际随包的**组件、
它们的许可、以及对二次分发（尤其是商业分发）的影响。

> **许可范围说明**：本仓库由 manwcismo 创作的代码与文档以根目录 [`LICENSE`](LICENSE) 的 **MIT** 许可发布。
> `app/vendor/` 与 `app/plugins/` 中随包的第三方组件**不在 MIT 范围内**，各自遵循本文件列出的许可；
> 其中 haloFlux 仅限非商业使用，因此**带着 `app/vendor/haloflux/` 的整个发行包不能用于商业用途**。

---

## 1. haloFlux —— ⚠ 仅限非商业使用

- 位置：`app/vendor/haloflux/`（`lab.html`、`native/index.html`、`native/wp.js`、`audio/sw421k.mp3`、`static/*`）
- 上游：https://github.com/Ryder191/haloflux
- 许可：**PolyForm Noncommercial License 1.0.0**
- 授权原文（`app/vendor/haloflux/LICENSE`）：

  > Required Notice: Copyright (c) 2026 Ryder191 (RYDER CODE / Ms MAIKEBAIs CAT) - https://github.com/Ryder191/haloflux
  > Required Notice: Noncommercial use only. Any commercial use is strictly prohibited. No commercial licenses are offered.

- 用途：欢迎页的整屏光环背景（ZenithX.py 里 `HALO_DIR` 指向它，配套 CSS 类 `.halo-layer` / `.halo-bg` / `.halo-bg-on`）。
- **分发影响**：只要程序里还带着这份代码，整个发行包就不能用于商业用途；
  作者明确不提供商业授权。要做商业版，唯一合规做法是把 `app/vendor/haloflux/`
  整个目录删掉——ZenithX.py:323 的 `HALO_OK = os.path.isfile(HALO_DIR/lab.html)`
  （以及 :326 `HALO_NATIVE_OK`）会在目录缺失时自动降级，不需要改代码。
- `LICENSE` 必须随包分发，不能删。

## 2. three.js —— MIT

- 位置：`app/vendor/three/three.min.js`、`app/vendor/three/GLTFLoader.js`
- 上游：https://github.com/mrdoob/three.js
- 许可：MIT。**注意随包的这两份文件是被裁剪/压缩过的，头部版权声明已被去掉**，
  所以这里补一份 `app/vendor/three/LICENSE`（MIT 全文 + 上游署名）。
- 用途：3D 吉祥物页面 `app/vendor/mascot3d.html`。
- 分发影响：MIT 允许商业使用，但必须保留版权与许可声明。

## 3. OpenCV Zoo 人脸模型 —— ⚠ 上游许可待确认

- 位置：`app/models/face/face_detection_yunet_2023mar.onnx`（232 KB）、
  `app/models/face/face_recognition_sface_2021dec.onnx`（36.9 MB）
- 上游：https://github.com/opencv/opencv_zoo
- 用途：本地人脸识别（YuNet 检测 + SFace 特征），全程离线，只存 128 维特征向量。
- 许可状态：**未确认**。opencv_zoo 仓库主体是 MIT，但模型卡里对个别模型的条款
  （尤以训练数据来源相关的限制）需要逐个核对；本仓库没有附带模型卡。
  在确认之前，请勿把这两个 onnx 当作"可无条件商用"的资产。
- 待办：从上游模型目录取回对应的 LICENSE / README，放一份到 `app/models/face/`。

## 4. Python / 前端运行依赖

- 程序本身只用 Python 标准库 + 本机已安装的第三方包（`cv2`、`numpy` 等），
  这些包不随本仓库分发，许可随各自的安装包（OpenCV 为 Apache-2.0，NumPy 为 BSD-3-Clause）。
- 前端不引外部 CDN：`vendor/` 下的文件就是全部。

## 5. 吉祥物美术资产

- `app/zx_data/media/*`（`mascot_full_open.png` 等）与 `data/models/mascot.glb`
  是本项目自制/自有的美术资产，不在任何第三方许可之下。
  `mascot.glb` 由 Blender 脚本生成（见 `workspace/mascot_fix/`），未使用第三方模型。

## 6. 其他随包的前端库、字体与皮肤

- **marked 4.3.0**（`app/vendor/lib/marked-4.3.0.min.js`）—— MIT，Copyright (c) 2011-2023 Christopher Jeffrey，https://github.com/markedjs/marked
- **highlight.js 11.8.0**（`app/vendor/lib/highlight-11.8.0.min.js`、`atom-one-dark-11.8.0.min.css`）—— BSD-3-Clause，https://github.com/highlightjs/highlight.js
- **claude-style 换肤插件**（`app/plugins/claude-style/`）—— 移植自 [Nwflower/dsh-claude-style](https://github.com/Nwflower/dsh-claude-style)；其中 `fonts/` 随包分发 Inter（Rasmus Andersson，SIL OFL 1.1）、JetBrains Mono（JetBrains，SIL OFL 1.1）、Noto Serif（Google，SIL OFL 1.1）三款可变字体，均未改动。
- **haloFlux 自带音乐** `audio/sw421k.mp3` —— The Cynic Project（cynicmusic），CC0，不受 haloFlux 许可约束（见 `app/vendor/haloflux/README.md` 的 Credits）。

---

## 分发前检查清单

- [ ] 保留根目录 `LICENSE`（自有代码 MIT）
- [ ] 保留 `app/vendor/haloflux/LICENSE`（非商业限制必须在场）
- [ ] 保留 `app/vendor/three/LICENSE`
- [ ] 保留 marked / highlight.js / 字体 / claude-style 的上游署名（见第 6 节）
- [ ] 确认两个 onnx 模型的许可，并把模型卡的 LICENSE 放进 `app/models/face/`
- [ ] 如果要做商业发行：删除 `app/vendor/haloflux/`，确认 halo 背景已降级
