# GIMP State Catalog

## 概述

GIMPAdapter 通过 Script-Fu TCP 服务器（端口 10008）与 GIMP 通信，采集应用的完整可观察状态。
采集协议为 GIMP 原生二进制帧协议（magic byte `G` + 长度 + 命令体）。

---

## 启动方式

```bash
# 1. 打开 GIMP
open -a GIMP

# 2. 在 GIMP 菜单中启动 Script-Fu 服务器
# Filters → Script-Fu → Start Server（保持默认端口 10008，点 Start Server）

# 3. 连接并采集状态
python3 state_hooks/examples/test_gimp.py
# 或
python3 state_hooks/examples/validate.py gimp
```

---

## CanonicalState 命名空间

### `state.app`

应用级信息。

| 字段 | 类型 | Script-Fu 来源 | 说明 |
|------|------|--------------|------|
| `version` | `str` | `(gimp-version)` | GIMP 版本字符串，如 `"2.10.38"` |
| `display_ids` | `list[int]` | 2.x: `(gimp-display-list)` / 3.x: 不可用 | 所有显示窗口 ID 列表 |
| `image_ids` | `list[int]` | 2.x: `(gimp-image-list)` / 3.x: `(gimp-get-images)` | 所有打开图像 ID 列表（降序） |
| `image_count` | `int` | 计算 | 打开图像数量 |

---

### `state.images[]`

所有打开图像的列表，每项包含：

| 字段 | 类型 | Script-Fu 来源 | 说明 |
|------|------|--------------|------|
| `id` | `int` | — | 图像 ID |
| `width` | `int` | 2.x: `(gimp-image-width)` / 3.x: `(gimp-image-get-width)` | 宽度（像素） |
| `height` | `int` | 2.x: `(gimp-image-height)` / 3.x: `(gimp-image-get-height)` | 高度（像素） |
| `base_type` | `int` | 2.x: `(gimp-image-base-type)` / 3.x: `(gimp-image-get-base-type)` | 0=RGB, 1=GRAY, 2=INDEXED |
| `base_type_name` | `str` | 映射 | `"RGB"` / `"GRAY"` / `"INDEXED"` |
| `precision` | `int\|null` | `(gimp-image-get-precision image)` | 精度/位深枚举 |
| `precision_name` | `str\|null` | 映射 | 如 `"u8-non-linear"` |
| `unit` | `int\|null` | `(gimp-image-get-unit image)` | 测量单位（1=inch, 2=mm, 3=point, 4=pica） |
| `dirty` | `bool` | `(gimp-image-is-dirty image)` | 是否有未保存的修改 |
| `filename` | `str\|null` | 2.x: `(gimp-image-get-filename)` / 3.x: `(gimp-image-get-file)` | 文件路径（新图为 null） |
| `uri` | `str\|null` | 2.x: `(gimp-image-get-uri)` / 3.x: 不可用 | 文件 URI |
| `resolution_x` | `float` | `(gimp-image-get-resolution image)[0]` | X 方向分辨率（DPI） |
| `resolution_y` | `float` | `(gimp-image-get-resolution image)[1]` | Y 方向分辨率（DPI） |
| `layer_count` | `int` | `len(layer_ids)` | 图层数量 |
| `layers` | `list[LayerInfo]` | 见下方 | 最多 20 个图层详情 |
| `layer_ids` | `list[int]` | `(gimp-image-get-layers image)` | 所有图层 ID（可能超过 20） |
| `channel_count` | `int` | — | 通道数量 |
| `channels` | `list[{id, name}]` | `(gimp-image-get-channels image)` | 最多 10 个通道 |
| `vector_count` | `int` | — | 路径数量 |
| `vectors` | `list[{id, name}]` | `(gimp-image-get-vectors image)` | 最多 10 条路径 |
| `undo_stack_size` | `int\|null` | 3.x: `(gimp-image-get-undo-stack-size)` / 2.x: 不可用 | 撤销栈大小 |

#### 图层条目 (`LayerInfo`)

| 字段 | 类型 | Script-Fu 来源 | 说明 |
|------|------|--------------|------|
| `id` | `int` | — | 图层 ID |
| `name` | `str` | `(gimp-item-get-name layer)` | 图层名称 |
| `width` | `int` | `(gimp-drawable-width layer)` | 图层宽度 |
| `height` | `int` | `(gimp-drawable-height layer)` | 图层高度 |
| `offset_x` | `int` | `(gimp-drawable-offsets layer)[0]` | X 偏移（相对画布） |
| `offset_y` | `int` | `(gimp-drawable-offsets layer)[1]` | Y 偏移（相对画布） |
| `opacity` | `float` | `(gimp-layer-get-opacity layer)` | 不透明度（0-100） |
| `visible` | `bool` | `(gimp-drawable-get-visible layer)` | 是否可见 |
| `mode` | `int` | `(gimp-layer-get-mode layer)` | 混合模式整数 |
| `mode_name` | `str` | 映射 | 混合模式名称（如 `"Normal"`） |
| `is_floating` | `bool` | `(gimp-layer-is-floating-sel layer)` | 是否为浮动选区 |
| `has_alpha` | `bool` | `(gimp-drawable-has-alpha layer)` | 图层是否有 alpha 通道（透明度支持） |
| `lock_alpha` | `bool` | `(gimp-layer-get-lock-alpha layer)` | alpha 通道是否锁定 |
| `lock_content` | `bool` | `(gimp-item-get-lock-content layer)` | 内容（像素）是否锁定，即图层是否不可编辑 |
| `has_mask` | `bool` | `(gimp-layer-get-mask layer)` | 是否有图层蒙版（-1=无蒙版→false） |
| `mask_id` | `int\|null` | `(gimp-layer-get-mask layer)` | 蒙版 ID（无蒙版时为 null） |

---

### `state.active_image`

当前活动图像的完整状态字典（与 `images[]` 中对应条目相同结构）。
无图像打开时为 `null`。

---

### `state.active_layer`

当前活动图层的状态字典（`LayerInfo` 结构）。
通过 `(gimp-image-get-active-layer image)` 确定图层 ID，再详细采集。
无活动图层时为 `null`。

---

### `state.selection`

当前图像的选区状态。

| 字段 | 类型 | Script-Fu 来源 | 说明 |
|------|------|--------------|------|
| `is_empty` | `bool` | `(gimp-selection-is-empty image)` | 无选区为 `true` |
| `bounds` | `{x1,y1,x2,y2}\|null` | `(gimp-selection-bounds image)` | 选区边界坐标（无选区为 null） |
| `width` | `int\|null` | 计算 | 选区宽度（有选区时） |
| `height` | `int\|null` | 计算 | 选区高度（有选区时） |

---

### `state.context`

当前工具上下文状态（全局，不依赖活动图像）。

| 字段 | 类型 | Script-Fu 来源 | 说明 |
|------|------|--------------|------|
| `tool` | `str\|null` | 3.x: `(gimp-context-get-tool)` / 2.x: 不可用 | 工具名，如 `"gimp-paintbrush"` |
| `foreground` | `str` | `(gimp-context-get-foreground)` | 前景色 `#rrggbb` |
| `background` | `str` | `(gimp-context-get-background)` | 背景色 `#rrggbb` |
| `brush` | `str` | `(gimp-context-get-brush)` | 画笔预设名称 |
| `brush_size` | `float` | `(gimp-context-get-brush-size)` | 画笔大小（像素） |
| `brush_opacity` | `float\|null` | 3.x: `(gimp-context-get-brush-opacity)` / 2.x: 不可用 | 画笔不透明度（0-100） |
| `opacity` | `float` | `(gimp-context-get-opacity)` | 工具不透明度（0-100） |
| `paint_mode` | `int` | `(gimp-context-get-paint-mode)` | 绘制模式整数 |
| `paint_mode_name` | `str` | 映射 | 绘制模式名称 |
| `font` | `str` | `(gimp-context-get-font)` | 字体名称 |
| `font_size` | `float\|null` | 3.x: `(gimp-context-get-font-size)` / 2.x: 不可用 | 字体大小（pt） |
| `gradient` | `str` | `(gimp-context-get-gradient)` | 渐变预设名称 |
| `pattern` | `str` | `(gimp-context-get-pattern)` | 图案预设名称 |
| `line_width` | `float` | `(gimp-context-get-line-width)` | 描边线宽 |
| `stroke_method` | `int` | `(gimp-context-get-stroke-method)` | 描边方法整数（0=Line, 1=Emulate） |
| `stroke_method_name` | `str` | 映射 | 描边方法名称 |
| `interpolation` | `int` | `(gimp-context-get-interpolation)` | 插值方式整数 |
| `interpolation_name` | `str` | 映射 | 插值方式名称 |

---

### `state.display`

显示器/画布信息（轻量级）。

| 字段 | 类型 | Script-Fu 来源 | 说明 |
|------|------|--------------|------|
| `display_ids` | `list[int]` | `(gimp-display-list)` | 显示窗口 ID 列表 |
| `active_image_id` | `int\|null` | `(gimp-display-get-image dispId)` | 当前活动图像 ID |

---

### `state.preferences`

GIMP preferences read via `(gimp-gimprc-query "key")`.

| 字段 | 类型 | Script-Fu 来源 | 说明 |
|------|------|--------------|------|
| `theme` | `str` | `(gimp-gimprc-query "theme")` | UI 主题名，如 `"Blue"`, `"Dark"`, `"Light"`, `"System"` |
| `minimum-undo-levels` | `str` | `(gimp-gimprc-query "minimum-undo-levels")` | 每个图像的最小撤销历史大小 |
| `undo-levels` | `str` | `(gimp-gimprc-query "undo-levels")` | 每个图像的最大撤销历史大小 |
| `icon-theme` | `str` | `(gimp-gimprc-query "icon-theme")` | 图标主题名称 |
| `icon-size` | `str` | `(gimp-gimprc-query "icon-size")` | 图标大小偏好 |
| `toolbox-groups` | `str` | `(gimp-gimprc-query "toolbox-groups")` | 工具箱分组是否启用 |

---

## 常见任务对应字段表

| 任务场景 | 检查字段路径 |
|----------|------------|
| 验证图像已打开 | `state.app.image_count > 0` |
| 验证特定文件已加载 | `state.active_image.filename` |
| 检查图像尺寸 | `state.active_image.{width,height}` |
| 检查图像色彩模式 | `state.active_image.base_type_name` |
| 验证图像有未保存更改 | `state.active_image.dirty == true` |
| 检查图层数量 | `state.active_image.layer_count` |
| 查找特定图层是否存在 | `state.active_image.layers[*].name` |
| 检查图层不透明度 | `state.active_layer.opacity` |
| 检查图层混合模式 | `state.active_layer.mode_name` |
| 检查图层可见性 | `state.active_layer.visible` |
| 检查是否有选区 | `state.selection.is_empty == false` |
| 获取选区边界 | `state.selection.bounds` |
| 检查当前工具 | `state.context.tool` |
| 检查前景色/背景色 | `state.context.{foreground,background}` |
| 检查画笔大小 | `state.context.brush_size` |
| 检查字体 | `state.context.font` |
| 检查图层 alpha 锁定 | `state.active_layer.lock_alpha` |
| 检查图层内容锁定 | `state.active_layer.lock_content` |
| 检查图层是否有蒙版 | `state.active_image.layers[*].has_mask` |
| 检查撤销历史深度 | `state.active_image.undo_stack_size`（仅 3.x） |
| 检查图像 DPI | `state.active_image.{resolution_x,resolution_y}` |
| 检查图像位深/精度 | `state.active_image.precision_name` |
| 检查渐变/图案预设 | `state.context.{gradient,pattern}` |
| 检查通道数量 | `state.active_image.channel_count` |
| 检查路径数量 | `state.active_image.vector_count` |
| 检查 GIMP 主题 | `state.preferences.theme` |
| 检查撤销历史最小值 | `state.preferences["minimum-undo-levels"]` |
| 检查撤销历史最大值 | `state.preferences["undo-levels"]` |

---

## 图层混合模式整数映射（部分）

| 整数值 | 名称 |
|--------|------|
| 28 | Normal |
| 44 | Dissolve |
| 46 | Multiply |
| 47 | Screen |
| 48 | Overlay |
| 50 | Burn |
| 55 | Difference |
| 56 | Darken Only |
| 57 | Lighten Only |
| 62 | Divide |
| 73 | Exclusion |

完整映射见 `adapter.py` 中的 `_LAYER_MODES` 字典。

---

## Filesystem namespace (auto-injected by pipeline)

The synthesis pipeline automatically probes file paths mentioned in the task
instruction and injects a `filesystem` namespace into the state dict.

| Field | Type | Description |
|-------|------|-------------|
| `filesystem.files[].path` | str | Original path (e.g. `/home/user/Desktop/compressed.jpeg`) |
| `filesystem.files[].exists` | bool | Whether the file exists on disk |
| `filesystem.files[].size` | int | File size in bytes |
| `filesystem.files[].non_empty` | bool | `size > 0` |

Use this for export/save-as tasks where the outcome is a file on disk.

---

## 已知限制

1. **Script-Fu 服务器必须手动启动**：GIMP 启动时不会自动打开 Script-Fu TCP 服务器，每次都需要在菜单中手动触发（Filters → Script-Fu → Start Server）。

2. **颜色格式（GIMP 3.x 变化）**：GIMP 3.0 中 `(gimp-context-get-foreground)` 可能返回 `GeglColor` 对象而非 RGB 三元组，适配器已对常见格式进行处理，但极端情况可能返回 `null`。

3. **图层上限**：每次 snapshot 最多采集前 20 个图层、10 个通道/路径，超过部分只记录 ID 不记录详情，防止大图文件时请求过多 Script-Fu 命令导致超时。

4. **没有像素级数据**：Script-Fu 协议适合读取结构性元数据，不适合采集像素内容（histogram、颜色取样等需要额外命令）。

5. **无画布滚动/缩放比例**：GIMP Script-Fu API 没有直接暴露画布视口缩放和滚动位置（`(gimp-context-get-zoom)` 在部分版本不可用）。

6. **撤销栈大小**：`(gimp-image-get-undo-stack-size)` 仅在 GIMP 3.x 可用，2.x 版本该字段为 `null`。

7. **活动图像判断**：通过 `(gimp-display-get-image dispId)` 逐个查询确定活动图像，若所有显示都查询失败则回退到 `image-list` 第一项（最新图像）。

8. **颜色格式适配器限制**：颜色以 `#rrggbb` 16 进制字符串存储，不含 alpha 通道。若 GIMP 使用了带 alpha 的颜色上下文，alpha 值将被静默丢弃。
