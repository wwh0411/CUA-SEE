# VS Code State Catalog

adapter: `state_hooks/vscode/adapter.py`  
transport: Chrome DevTools Protocol (CDP) via Electron renderer  
default port: `9229` (用 `--remote-debugging-port=9229` 启动)

---

## 启动方式

```bash
# 方式一：code CLI（推荐，PATH 中有 code）
code --remote-debugging-port=9229

# 方式二：macOS 完整路径
"/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code" \
    --remote-debugging-port=9229

# 方式三：直接启动 Electron 二进制（确保 CDP 标志生效）
"/Applications/Visual Studio Code.app/Contents/MacOS/Electron" \
    --remote-debugging-port=9229 \
    --remote-allow-origins='*'
```

> 注意：VS Code 有单实例机制。若已有实例运行，新实例会把参数转发给旧实例并立即退出，
> 导致 CDP 端口标志不生效。需先关闭旧实例，再用上述命令启动。

---

## 状态命名空间

### `workspace`

| 字段 | 类型 | JS 来源 | 说明 |
|------|------|---------|------|
| `root` | str \| None | `vscode.process.env.VSCODE_CWD` | 工作区根路径 |
| `folders` | list[str] | DOM `.part.sidebar .pane .pane-header .title` | 多根工作区文件夹名列表 |
| `name` | str \| None | DOM sidebar pane header / document.title | 工作区名称 |
| `trusted` | bool \| None | DOM `#status.workspaceTrust` | 工作区是否受信任 |
| `title` | str | `document.title` | 窗口标题 |

### `editors`

| 字段 | 类型 | JS 来源 | 说明 |
|------|------|---------|------|
| `count` | int | DOM `.tabs-container .tab` count | 当前打开的编辑器标签页数 |
| `active_file` | str \| None | `.tab.active .tab-label[aria-label]` | 活动文件完整路径 |
| `active_language` | str \| None | DOM `#status.editor.mode` | 语言标识符（如 "Python"） |
| `active_modified` | bool | `.tab.active.dirty` CSS class | 当前文件是否有未保存修改 |
| `open_files` | list[dict] | `.tabs-container .tab` elements | `[{path, name, modified, pinned}]` |
| `cursor.line` | int \| None | DOM `#status.editor.selection` text | 光标行号（1-based） |
| `cursor.col` | int \| None | 同上 | 光标列号（1-based） |
| `cursor.chars_selected` | int \| None | 同上，`(\d+ selected)` | 已选中字符数 |
| `cursor.lines_selected` | int \| None | 同上，`(\d+ lines)` | 已选中行数 |
| `cursor.raw` | str \| None | 同上 | 原始状态栏文本 |
| `selection` | None | 不可用（DOM 层） | 精确选区坐标，需 vscode API |
| `selected_text` | str \| None | 从 chars_selected 派生 | 描述性文本 |
| `encoding` | str \| None | DOM `#status.editor.encoding` | 文件编码（如 "UTF-8"） |
| `eol` | str \| None | DOM `#status.editor.eol` | 行尾格式（"LF" / "CRLF"） |
| `indent_type` | str | 解析 `#status.editor.indentation` | "spaces" 或 "tab" |
| `indent_size` | int | 同上 | 缩进大小（空格数或 tab size） |
| `breadcrumbs` | list[str] | DOM `.monaco-breadcrumb-item` | 面包屑路径片段 |
| `active_content` | None | 不可用（DOM 层） | 文件内容（需文件系统访问） |

### `git`

| 字段 | 类型 | JS 来源 | 说明 |
|------|------|---------|------|
| `branch` | str \| None | DOM `#status.scm` 或 `#status.scm.0` | 当前 git 分支名 |
| `remote` | None | 不可用（DOM 层） | 远程仓库名 |
| `staged_count` | None | 不可用（DOM 层） | 暂存文件数 |
| `unstaged_count` | None | 不可用（DOM 层） | 未暂存文件数 |
| `untracked_count` | None | 不可用（DOM 层） | 未追踪文件数 |
| `ahead` | None | 不可用（DOM 层） | 领先远程提交数 |
| `behind` | None | 不可用（DOM 层） | 落后远程提交数 |
| `repo_root` | None | 不可用（DOM 层） | 仓库根路径 |

> **扩展方案**：通过 `window.require('vscode').extensions.getExtension('vscode.git')?.exports?.getAPI(1)` 可获取完整 git 状态，但该 API 在 CDP 沙箱（`--remote-debugging-port`）中通常不可用，因为 VS Code 渲染进程不直接暴露扩展 API。

### `terminal`

| 字段 | 类型 | JS 来源 | 说明 |
|------|------|---------|------|
| `count` | int | DOM `.terminal-wrapper` count | 终端实例数 |
| `active_name` | str \| None | DOM `.panel .tabs-container .tab.active` | 活动终端标签名 |
| `active_cwd` | None | 不可用（DOM 层） | 终端当前工作目录 |

### `problems`

| 字段 | 类型 | JS 来源 | 说明 |
|------|------|---------|------|
| `error_count` | int | DOM `#status.problems` text 第1个数字 | 错误总数 |
| `warning_count` | int | 同上第2个数字 | 警告总数 |
| `info_count` | int | 固定 0（DOM 层无法区分） | 信息提示数 |
| `errors` | list | 空列表（DOM 层无法列举） | 错误详情列表 |
| `raw_text` | str \| None | 同上原始文本 | 状态栏原始文本 |

### `extensions`

| 字段 | 类型 | JS 来源 | 说明 |
|------|------|---------|------|
| `installed_count` | None | 不可用（DOM 层） | 已安装扩展数 |
| `enabled` | list | 空列表 | 已启用扩展 id 列表 |

> **扩展方案**：`code --list-extensions` CLI 可列举扩展；但 adapter 不执行 subprocess。

### `vscode_settings`

| 字段 | 类型 | 来源 | 说明 |
|------|------|------|------|
| *(entire dict)* | dict | `~/Library/Application Support/Code/User/settings.json` (macOS) 或 `~/.config/Code/User/settings.json` (Linux) | VS Code User settings.json 的完整内容，包含所有用户级设置键值对。例如 `vscode_settings.get("workbench.editor.wrapTabs")` |

> 由 `VSCodeSynthPipeline._inject_filesystem()` 注入到每次状态快照中。

### `filesystem` (config files)

| 字段 | 类型 | 来源 | 说明 |
|------|------|------|------|
| `files[]` | list[dict] | `_inject_filesystem()` | 配置文件列表，每项包含 `{path, exists, size, non_empty, mtime, content}` |

当前自动探测的配置文件：
- `keybindings.json` — 快捷键配置
- `settings.json` — 用户设置
- `locale.json` — 显示语言配置（如 `{"locale": "ar"}`）
- `snippets/python.json` — Python 用户代码片段（如 `{"Main Guard": {"prefix": "main", ...}}`）

路径：macOS `~/Library/Application Support/Code/User/`，Linux `~/.config/Code/User/`

> 由 `VSCodeSynthPipeline._inject_filesystem()` 注入。verifier 应从 `state["filesystem"]["files"]` 读取，不从磁盘直接读。

### `extensions` (enriched)

| 字段 | 类型 | 来源 | 说明 |
|------|------|------|------|
| `installed` | list[str] | `~/.vscode/extensions/` 目录名 | 已安装扩展目录名列表（如 `["ms-python.python-2024.0.1"]`） |
| `installed_count` | int | 同上 | 已安装扩展数 |
| `enabled` | list | CDP DOM（空列表） | 已启用扩展 id 列表（DOM 层不可用） |

> `installed` 和 `installed_count` 由 pipeline 注入；`enabled` 仍由 adapter 填充（目前为空）。

### `ui`

| 字段 | 类型 | JS 来源 | 说明 |
|------|------|---------|------|
| `sidebar_visible` | bool | DOM `.part.sidebar` offsetWidth > 0 | 侧边栏是否可见 |
| `panel_visible` | bool | DOM `.part.panel` offsetHeight > 0 | 底部面板是否可见 |
| `sidebar_view` | str \| None | `.activitybar .action-item.checked a[aria-label]` | 活动侧边栏视图名 |
| `active_panel` | str \| None | `.part.panel .tabs-container .tab.active` | 活动面板标签名 |
| `zoom_level` | None | 不可用（devicePixelRatio 非等价） | 缩放级别 |
| `theme` | str \| None | `document.body[data-vscode-theme-name]` | 当前主题名称 |
| `icon_theme` | None | 不可用（DOM 层） | 图标主题名称 |
| `sidebar_panels` | list[dict] | DOM `.part.sidebar .pane` headers | `[{name, expanded}]` |

### `app`

| 字段 | 类型 | JS 来源 | 说明 |
|------|------|---------|------|
| `version` | str \| None | `vscode.version` 或 `<meta name="vs-code-version">` | VS Code 版本号 |
| `platform` | None | 不可用（DOM 层） | 操作系统平台 |
| `node_version` | None | 不可用（沙箱限制） | Node.js 版本 |
| `electron_version` | None | 不可用（沙箱限制） | Electron 版本 |
| `commit` | None | 不可用（DOM 层） | 构建 commit hash |

### `statusbar`（调试用）

原始状态栏字典，key 为元素 id 或 aria-label，value 为文本内容。
可用于发现新状态栏字段的 id。

---

## 常见任务映射表

| 任务描述 | 检查字段 | 示例值 |
|---------|---------|--------|
| 打开文件 `foo.py` | `editors.active_file` | `"/path/to/foo.py"` |
| 切换到文件 `bar.js` | `editors.active_file` ends with `"bar.js"` | - |
| 编辑文件（有未保存修改） | `editors.active_modified` | `True` |
| 保存文件 | `editors.active_modified` | `False` |
| 光标移到第 42 行 | `editors.cursor.line` | `42` |
| 切换 git 分支到 `main` | `git.branch` | `"main"` |
| 打开终端 | `terminal.count` | `>= 1` |
| 文件无错误 | `problems.error_count` | `0` |
| 隐藏侧边栏 (Ctrl+B) | `ui.sidebar_visible` | `False` |
| 切换到 Explorer 视图 | `ui.sidebar_view` | `"Explorer"` 或本地化名称 |
| 打开 Problems 面板 | `ui.active_panel` | `"Problems"` 或本地化名称 |
| 切换主题到 Dark+ | `ui.theme` | `"Default Dark+"` |
| 修改缩进为 4 空格 | `editors.indent_type`, `editors.indent_size` | `"spaces"`, `4` |
| 切换行尾为 CRLF | `editors.eol` | `"CRLF"` |
| 修改文件编码为 UTF-8 | `editors.encoding` | `"UTF-8"` |

---

## 已知限制

1. **git 详情缺失**：DOM 层只能读取分支名（statusbar）。staged/unstaged/ahead/behind 需要 vscode.git 扩展 API，该 API 在 CDP 沙箱中通常不可访问。
2. **文件内容不可读**：`active_content` 字段为 None。如需读取文件内容，使用文件系统适配器或 vscode Language Server 协议。
3. **扩展列表不可枚举**：Electron 渲染进程沙箱不允许列举扩展。可用 `code --list-extensions` CLI 补充。
4. **单实例锁**：VS Code 有单实例强制机制。若已有 VS Code 实例在运行但未开启 CDP，新启动的带 `--remote-debugging-port` 参数的进程会被转发给旧实例并退出，导致 CDP 不可用。需先关闭所有 VS Code 实例。
5. **本地化 UI**：`sidebar_view` / `active_panel` 等值依赖显示语言，中文 VS Code 会返回本地化名称（如"资源管理器"而非"Explorer"）。
6. **Extension Host 过滤**：adapter 在 `connect()` 中过滤掉 extension host 页面，只连接主渲染页面。
7. **app 信息字段**：`platform`、`node_version`、`electron_version`、`commit` 等字段在 DOM 层不可用，需通过 `vscode --version` CLI 或 `vscode.process` 对象（沙箱中受限）获取。

---

## 使用示例

```python
from state_hooks.vscode.adapter import VSCodeAdapter
from state_hooks.vscode.evaluators import check_active_file, check_git_branch

adapter = VSCodeAdapter(port=9229)
adapter.connect()

cs = adapter.snapshot()

# 检查当前文件
ok, msg = check_active_file(cs.state, expected_suffix=".py")
print(ok, msg)

# 检查 git 分支
ok, msg = check_git_branch(cs.state, expected_branch="main")
print(ok, msg)

adapter.close()
```

---

## 测试命令

```bash
# 手动测试脚本（推荐首次使用）
python3 state_hooks/examples/test_vscode.py

# 通用 validate 循环
python3 state_hooks/examples/validate.py vscode

# 一键启动 + 验证
bash state_hooks/examples/run_validate.sh vscode

# 环境变量定制
VSCODE_PORT=9229 python3 state_hooks/examples/test_vscode.py
```
