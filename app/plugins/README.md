# 千问助手 · 插件目录

把插件放进本目录（或其子目录），重启/刷新应用即生效。设置 → **插件** 页签能看到每个插件的状态、工具数量和报错原因。

```
plugins/
  demo-tools/          ← 可直接运行的示例，建议照抄
    plugin.json
    main.py
  你的插件/
    plugin.json
    ...
  plugins.state.json   ← 启用状态，由程序维护，不用手改
```

## 一、最小清单

`plugin.json`：

```json
{
  "id": "my-plugin",
  "name": "我的插件",
  "version": "1.0.0",
  "description": "一句话说明",
  "enabledByDefault": true,
  "css": ["style.css"],
  "js": ["main.js"],
  "tools": []
}
```

- `id`：小写字母/数字/`-`/`_`，1~32 位，全局唯一。
- `css` / `js`：可选，会注入到页面（适合换肤、加按钮）。路径必须在插件目录内。
- `tools`：可选，声明给智能体调用的工具（见下）。

## 二、声明工具

```json
"tools": [
  {
    "name": "my_tool",
    "description": "模型据此判断什么时候该调用它，写清楚用途和边界",
    "parameters": {
      "type": "object",
      "properties": { "text": { "type": "string", "description": "要处理的文字" } },
      "required": ["text"]
    },
    "timeout": 60,
    "exec": {
      "type": "stdio",
      "command": ["python", "main.py"],
      "cwd": "."
    }
  }
]
```

约束：

| 项 | 说明 |
|---|---|
| `name` | 小写字母开头，只含 `a-z0-9_`，2~40 位，全局唯一（重名会被面板提示并忽略） |
| `description` | 必填。模型靠它决定是否调用，模糊描述会导致乱调 |
| `parameters` | 标准 JSON Schema；省略则为无参 |
| `timeout` | 1~300 秒，默认 60 |
| `exec.type` | `stdio` 或 `http` |
| `cwd` | 必须落在插件目录内 |

### stdio 调用约定

程序从 **stdin** 读一个 JSON，把结果写到 **stdout**：

```
{"tool":"my_tool","plugin":"my-plugin","arguments":{"text":"你好"}}
```

- 退出码 0 = 成功，stdout 原样交给模型；
- 退出码非 0 = 失败，stderr 作为错误信息（也会交给模型，便于它自我修正）；
- stdout 上限 20000 字符，超出截断；
- 环境变量里额外提供 `QWEN_PLUGIN_ID`、`QWEN_TOOL_NAME`。

### http 调用约定

```json
"exec": { "type": "http", "url": "http://127.0.0.1:9000/tool", "method": "POST" }
```

POST 同样的 JSON 过去，响应体作为结果返回；2xx 视为成功。

## 三、安全模型

- 插件工具只在 **智能体模式开启 且 权限档位 ≥ 工作区内修改** 时才会出现在模型的工具列表里。
- **每次调用都会弹窗**，显示插件名、工具名和完整参数，用户点「允许调用」才执行。
- 插件在本机以当前用户身份运行，能力等同于你自己写的脚本 —— 只放你信任的插件。

## 四、接入 DeepSeek Harness 插件

DSH 的插件基于 **Cordis 依赖注入 + React slot**，宿主是 Electron 主进程，千问助手没有这套运行时，**无法直接加载**（在「插件」页签里会标为「不兼容」并给出原因）。

可行的接法是给 DSH 插件加一份**适配清单**：在它的目录里放一个 `qwen.plugin.json`，只声明工具，不碰它的 `client.js`：

```
~/.dsh/plugins/你的-dsh-插件/
  package.json          ← DSH 原有的
  qwen.plugin.json      ← 新增，只写 id/name 和 tools
```

`qwen.plugin.json` 的格式与 `plugin.json` 相同（`css`/`js` 会被忽略，防止加载 DSH 的前端资源）。放好后打开「设置 → 插件 → 重新扫描」，该插件会以「DSH」标签出现，工具可直接被模型调用。

`.dsh/plugins` 目录只读扫描，程序不会修改里面的任何文件。

## 五、调试

- 面板里勾掉开关 = 停用；启用/停用会自动刷新页面（css/js 需要重新注入）。
- 工具声明写错时，卡片下方会列出「被忽略的原因」，例如 `tools[0].name 不合法`。
- 想验证链路是否通：让模型调用示例插件 `demo_echo`，或直接看 `plugins/demo-tools/main.py` 的注释。
