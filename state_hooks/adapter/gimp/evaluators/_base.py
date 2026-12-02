"""
GIMP evaluator helper functions.

提供从 CanonicalState 中提取 GIMP 状态字段的常用工具函数，
供具体评测器（evaluator）使用。
"""

from __future__ import annotations
from typing import Any


# ── 图像相关 ──────────────────────────────────────────────────────────────────

def get_images(state: dict) -> list[dict]:
    """返回所有打开的图像列表。"""
    return state.get("state", {}).get("images", [])


def get_image_by_id(state: dict, image_id: int) -> dict | None:
    """按 image_id 查找图像信息字典。"""
    for img in get_images(state):
        if img.get("id") == image_id:
            return img
    return None


def get_active_image(state: dict) -> dict | None:
    """返回当前活动图像的状态字典（来自 state.active_image）。"""
    return state.get("state", {}).get("active_image")


def get_active_layer(state: dict) -> dict | None:
    """返回当前活动图层的状态字典（来自 state.active_layer）。"""
    return state.get("state", {}).get("active_layer")


def get_image_count(state: dict) -> int:
    """返回打开图像数量。"""
    return len(get_images(state))


def get_image_filename(state: dict) -> str | None:
    """返回活动图像的文件名（可能是 None）。"""
    img = get_active_image(state)
    if img:
        return img.get("filename")
    return None


def is_image_dirty(state: dict) -> bool | None:
    """返回活动图像是否有未保存的修改。None 表示无活动图像。"""
    img = get_active_image(state)
    if img is None:
        return None
    return bool(img.get("dirty"))


def get_image_size(state: dict) -> tuple[int, int] | None:
    """返回活动图像尺寸 (width, height)，无图像时返回 None。"""
    img = get_active_image(state)
    if img is None:
        return None
    w = img.get("width")
    h = img.get("height")
    if w is not None and h is not None:
        return (w, h)
    return None


def get_image_base_type(state: dict) -> str | None:
    """返回活动图像色彩模式名称：'RGB' / 'GRAY' / 'INDEXED' / None。"""
    img = get_active_image(state)
    if img is None:
        return None
    return img.get("base_type_name")


# ── 图层相关 ──────────────────────────────────────────────────────────────────

def get_layers(state: dict) -> list[dict]:
    """返回活动图像的图层列表。"""
    img = get_active_image(state)
    if img is None:
        return []
    return img.get("layers", [])


def get_layer_count(state: dict) -> int:
    """返回活动图像的图层数量。"""
    return len(get_layers(state))


def get_active_layer_name(state: dict) -> str | None:
    """返回活动图层的名称。"""
    layer = get_active_layer(state)
    if layer is None:
        return None
    return layer.get("name")


def get_active_layer_opacity(state: dict) -> float | None:
    """返回活动图层的不透明度（0.0-100.0）。"""
    layer = get_active_layer(state)
    if layer is None:
        return None
    return layer.get("opacity")


def get_active_layer_visible(state: dict) -> bool | None:
    """返回活动图层是否可见。"""
    layer = get_active_layer(state)
    if layer is None:
        return None
    return layer.get("visible")


def get_active_layer_mode(state: dict) -> str | None:
    """返回活动图层的混合模式名称。"""
    layer = get_active_layer(state)
    if layer is None:
        return None
    return layer.get("mode_name")


# ── 选区相关 ──────────────────────────────────────────────────────────────────

def get_selection(state: dict) -> dict | None:
    """返回选区信息字典。"""
    return state.get("state", {}).get("selection")


def is_selection_empty(state: dict) -> bool:
    """返回当前图像是否没有活动选区。"""
    sel = get_selection(state)
    if sel is None:
        return True
    return bool(sel.get("is_empty", True))


def get_selection_bounds(state: dict) -> dict | None:
    """返回选区边界 {x1, y1, x2, y2}，无选区时返回 None。"""
    sel = get_selection(state)
    if sel is None or sel.get("is_empty"):
        return None
    return sel.get("bounds")


# ── 上下文（工具/颜色）相关 ────────────────────────────────────────────────────

def get_context(state: dict) -> dict:
    """返回 context 字典。"""
    return state.get("state", {}).get("context", {})


def get_active_tool(state: dict) -> str | None:
    """返回当前工具名称。"""
    return get_context(state).get("tool")


def get_foreground_color(state: dict) -> str | None:
    """返回前景色 '#rrggbb' 字符串。"""
    return get_context(state).get("foreground")


def get_background_color(state: dict) -> str | None:
    """返回背景色 '#rrggbb' 字符串。"""
    return get_context(state).get("background")


def get_brush(state: dict) -> str | None:
    """返回当前画笔名称。"""
    return get_context(state).get("brush")


def get_brush_size(state: dict) -> float | None:
    """返回当前画笔大小。"""
    return get_context(state).get("brush_size")


def get_font(state: dict) -> str | None:
    """返回当前字体名称。"""
    return get_context(state).get("font")


# ── 比较工具 ──────────────────────────────────────────────────────────────────

def color_matches(actual: str | None, expected: str) -> bool:
    """
    检查颜色是否匹配。两者都是 '#rrggbb' 格式，忽略大小写。
    actual 为 None 时返回 False。
    """
    if actual is None:
        return False
    return actual.strip().lower() == expected.strip().lower()


def layer_exists_by_name(state: dict, name: str) -> bool:
    """检查活动图像中是否存在指定名称的图层。"""
    for layer in get_layers(state):
        if layer.get("name") == name:
            return True
    return False


def image_has_filename_suffix(state: dict, suffix: str) -> bool:
    """检查活动图像文件名是否以指定后缀结尾（不区分大小写）。"""
    fn = get_image_filename(state)
    if fn is None:
        return False
    return fn.lower().endswith(suffix.lower())
