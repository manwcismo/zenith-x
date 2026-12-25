# ZENITH-X

> 一个跑在自己电脑上的 AI 助手：本地大模型 + 云端接口 + 会自己动手的工具箱 + 可换皮肤的桌面界面。
>
> A self-hosted AI desktop assistant for Windows: local LLM inference, OpenAI-compatible cloud endpoints, tool calling that actually touches your files, and a hackable HTML/Canvas UI.

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows&logoColor=white)
![UI](https://img.shields.io/badge/UI-vanilla%20HTML%2FCanvas-E34F26?logo=html5&logoColor=white)
![Deps](https://img.shields.io/badge/backend-stdlib%20%2B%20pywebview-4B8BBE)

---

## 这是什么

ZENITH-X 是一个「本地优先」的 AI 工作台。它把下面这些原本各管一摊的东西，整合进了一个窗口：

- **本地模型**：通过 llama.cpp 服务端加载 GGUF 模型，离线也能对话；
- **云端模型**：任何 OpenAI 兼容接口（填地址和 Key 即可）都能接进来；
- **工具箱**：读写文件、执行命令（带权限分级）、搜索网页、截屏看图、画图、做视频、3D 建模；
- **插件系统**：丢一个文件夹进 `app/plugins/`，重启即生效，可以挂自己的按钮、样式和工具；
- **驾驶舱界面**：原生 HTML + Canvas，没有前端构建链，改一行刷新就见效。

后端只依赖 Python 标准库和 `pywebview`（桌面窗口壳，缺了会自动退化成浏览器模式），其余依赖全部是「装了多一块功能、没装也能启动」的可选件。

## 亮点

| 模块 | 做了什么 |
| --- | --- |
| `zx_autotune.py` | 按模型结构和**此刻真实可用显存**自动算 `--n-cpu-moe` 和上下文长度，不把某一台机器的魔数写死 |
| `zx_llama.py` / `zx_gpu.py` | 拉起并看护 llama.cpp 服务；GPU 指标用 ctypes 直调 `nvml.dll`，零第三方包 |
| `agent_tools.py` | 文件读写、目录浏览、命令执行，按危险级别分级授权，并有独立的安全测试 |
| `zx_tiers.py` | 推理档位（关 / 低 / 中 / 高）+ 深度思考预算；默认开「高」，复杂任务不再「不降智」 |
| `zx_routes.py` | 94 个 HTTP 路由分支，拆出宿主独立成 mixin，便于单测 |
| `image_service.py` / `zx_media.py` | 对接本地 Forge / A1111 画图接口，以及视频、媒体处理 |
| `kb_service.py` | 本地知识库：把资料切片、检索、拼进上下文 |
| `zx_plugins.py` + `plugins/` | 插件加载、启停、CSS/JS 注入、工具注册，自带一个完整示例 `demo-tools/` |
| `screen_tools.py` | 屏幕读取、截图、OCR，让模型「看得到屏幕」 |
| `web_tools.py` | 网页抓取与搜索，结果清洗后回灌给模型 |
| `app/web/index.html` | 单文件前端：对话、驾驶舱、设置、插件页，全部原生实现 |

详细调优记录（含每次改动的动机、实测数据和被否决的方案）见 [`提速说明.md`](提速说明.md)。

## 快速开始

```powershell
# 1) 装依赖（Windows，Python 3.10+）
python -m pip install -r requirements.txt

# 2) 启动（桌面窗口）
python app\\ZenithX.py

# 或者不要桌面壳，直接当网页用
python app\\ZenithX.py --web
```

也可以直接双击根目录的 `ZENITH-X.bat`，它会按「便携 Python → PATH → py 启动器 → 常见安装目录」的顺序自动找解释器。

**模型放哪里？** 模型文件（`*.gguf`）体积巨大，不进仓库。首次启动后，在「设置 → 模型」里选择本机的模型路径即可；llama.cpp 运行时同样按需下载，不随仓库分发。

**跑测试（42 个用例，全部离线，不加载模型、不占端口）：**

```powershell
python -m unittest discover -s tests
```

## 目录结构

```
app/
  ZenithX.py          主程序与 HTTP 服务入口
  zx_main.py          启动流程
  zx_routes.py        GET/POST 路由（94 个分支）
  zx_config.py        配置读写与迁移
  zx_llama.py         本地模型服务管理
  zx_autotune.py      显存/上下文自适应
  zx_tiers.py         推理档位与思考预算
  zx_gpu.py           GPU 指标（nvml 直调）
  zx_plugins.py       插件引擎
  zx_vision.py        视觉模型接入
  zx_media.py         媒体处理
  agent_tools.py      文件/命令工具与权限分级
  file_tools.py       文件读写工具
  web_tools.py        网页抓取与搜索
  screen_tools.py     截屏与 OCR
  image_service.py    本地画图服务对接
  kb_service.py       知识库
  keepalive.py        常驻看护
  zx_train.py         训练相关
  plugins/            插件目录（含示例 demo-tools/、换肤插件 claude-style/）
  vendor/             前端第三方库与本地化资源
  web/                前端页面
tests/                配置、权限、工具、静态检查的单元测试
tools/                基准测试、性能探针、素材生成脚本
optimized_models/     模型优化报告与校验记录
cel_models/           模型卡通化（Cel）处理报告
installer/            安装 / 卸载脚本
```

## 设计取舍

- **零构建前端**：没有 npm、没有打包器。一个 `index.html` + 几个 `<script>`，断网也能跑，改完刷新即生效。
- **可选依赖全部静默降级**：每一项第三方库都用 `try/except ImportError` 包住，缺了只是少一块功能，应用照样启动。
- **配置可迁移**：老版本的配置项在启动时一次性迁移到新默认值，之后由用户自己调。
- **安全边界写在代码里**：命令执行按危险程度分级；HTTP 入口有 Host/Origin 守卫，防止网页被别的站点跨域调用本地接口。

## 许可与鸣谢

- **自有代码**：本仓库中由 manwcismo 创作的代码与文档以 [MIT](LICENSE) 许可发布。
- **第三方组件**：`app/vendor/`、`app/plugins/` 内随包的组件不在 MIT 范围内，各自遵循原许可，逐条写在 [`NOTICE.md`](NOTICE.md)。**其中 haloFlux 仅限非商业使用，带着 `app/vendor/haloflux/` 的整包不能商用**；要做商业发行请按 NOTICE 的清单移除它。
- **鸣谢**：感谢 [Ryder191/haloflux](https://github.com/Ryder191/haloflux) 的 haloFlux（欢迎页光环背景）、[Nwflower/dsh-claude-style](https://github.com/Nwflower/dsh-claude-style)（`claude-style` 换肤插件的移植来源），以及 three.js、OpenCV Zoo、marked、highlight.js、Inter / JetBrains Mono / Noto Serif 字体等所有开源项目的作者。

## 状态

仍在持续迭代中。版本号、更新日志以提交记录为准。