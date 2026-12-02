"""
GIMP adapter — Script-Fu TCP server (binary frame protocol).

GIMP 内置的 Script-Fu TCP 服务器使用二进制帧协议与外部通信：

发送帧格式（COMMAND_HEADER = 3 字节 + 命令体）：
  byte[0] = 0x47 ('G') MAGIC
  byte[1] = (len >> 8) & 0xFF   高字节
  byte[2] = len & 0xFF          低字节
  byte[3:] = UTF-8 命令字符串

接收帧格式（RESPONSE_HEADER = 4 字节 + 响应体）：
  byte[0] = 0x47 ('G') MAGIC
  byte[1] = 0/1         0=OK, 1=ERROR
  byte[2] = (len >> 8) & 0xFF
  byte[3] = len & 0xFF
  byte[4:] = UTF-8 响应字符串

响应字符串格式：
  成功时为 Scheme 值的文本表示，如 "2.10.38" 或 "(1 2 3)" 或 "42"
  失败时为错误消息

启动方式：在 GIMP 中选择：
  Filters → Script-Fu → Start Server（默认端口 10008）
"""

from __future__ import annotations

import platform
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, ClassVar


_GIMP_BIN_MACOS = "/Applications/GIMP.app/Contents/MacOS/gimp"
_GIMP_BIN_LINUX = "gimp"


def _gimp_bin() -> str:
    if platform.system() == "Darwin":
        return _GIMP_BIN_MACOS
    return shutil.which("gimp") or _GIMP_BIN_LINUX

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta


def _parse_id_list(raw) -> list[int]:
    """Parse GIMP procedure result into a list of integer IDs.

    GIMP 2.x: (n (id1 id2 ...)) → parsed as [n, [id1, id2, ...]]
    GIMP 3.x: (#(id1 id2 ...)) → parsed as ['#', [id1, id2, ...]]
    Plain:    (id1 id2 ...)    → parsed as [id1, id2, ...]
    """
    if raw is None:
        return []
    if isinstance(raw, int):
        return [raw]
    if not isinstance(raw, list):
        return []
    # GIMP 3.x vector: ['#', [id1, id2, ...]]
    if len(raw) >= 2 and raw[0] == '#' and isinstance(raw[1], list):
        return [int(x) for x in raw[1] if isinstance(x, (int, float)) and not isinstance(x, bool)]
    # GIMP 2.x count+vector: [count, '#', [id1, id2, ...]]  e.g. (n #(id1 id2 ...))
    if len(raw) >= 3 and isinstance(raw[0], int) and raw[1] == '#' and isinstance(raw[2], list):
        return [int(x) for x in raw[2] if isinstance(x, (int, float)) and not isinstance(x, bool)]
    # GIMP 2.x count+nested-list: [count, [id1, id2, ...]]
    if len(raw) == 2 and isinstance(raw[0], int) and isinstance(raw[1], list):
        return [int(x) for x in raw[1] if isinstance(x, (int, float)) and not isinstance(x, bool)]
    # Plain list of ints
    return [int(x) for x in raw if isinstance(x, (int, float)) and not isinstance(x, bool)]


# ── 常量 ──────────────────────────────────────────────────────────────────────

_DEFAULT_HOST = "127.0.0.1"
_DEFAULT_PORT = 10008
_MAGIC        = 0x47          # ord('G')
_CONNECT_TIMEOUT = 5.0
_RECV_TIMEOUT    = 10.0

# 图层混合模式整数→名称映射（GIMP 2.10/3.0）
_LAYER_MODES: dict[int, str] = {
    28:  "Normal",
    44:  "Dissolve",
    45:  "Behind",
    46:  "Multiply",
    47:  "Screen",
    48:  "Overlay",
    49:  "Dodge",
    50:  "Burn",
    51:  "Hard Light",
    52:  "Soft Light",
    53:  "Grain Extract",
    54:  "Grain Merge",
    55:  "Difference",
    56:  "Darken Only",
    57:  "Lighten Only",
    58:  "Hue",
    59:  "Saturation",
    60:  "Color",
    61:  "Value",
    62:  "Divide",
    63:  "Dodge",
    64:  "Burn",
    65:  "Hard Light",
    66:  "Soft Light",
    67:  "Grain Extract",
    68:  "Grain Merge",
    69:  "Vivid Light",
    70:  "Pin Light",
    71:  "Linear Light",
    72:  "Hard Mix",
    73:  "Exclusion",
    74:  "Linear Burn",
    75:  "Luma/Luminance Darken Only",
    76:  "Luma/Luminance Lighten Only",
    30:  "Normal (Legacy)",
    31:  "Dissolve (Legacy)",
    32:  "Behind (Legacy)",
    33:  "Multiply (Legacy)",
    34:  "Screen (Legacy)",
    35:  "Overlay (Legacy)",
    36:  "Dodge (Legacy)",
    37:  "Burn (Legacy)",
    38:  "Hard Light (Legacy)",
    39:  "Soft Light (Legacy)",
    40:  "Grain Extract (Legacy)",
    41:  "Grain Merge (Legacy)",
    42:  "Difference (Legacy)",
    43:  "Darken Only (Legacy)",
    # layer-mode-color-erase
    29:  "Color Erase",
}

# 图像基础色彩模式
_BASE_TYPES: dict[int, str] = {
    0: "RGB",
    1: "GRAY",
    2: "INDEXED",
}

# 绘图/描边方法
_STROKE_METHODS: dict[int, str] = {
    0: "Line",
    1: "Emulate Paint Tool",
}

# 插值方式
_INTERPOLATION_TYPES: dict[int, str] = {
    0: "None",
    1: "Linear",
    2: "Cubic",
    3: "NoHalo",
    4: "LoHalo",
}


# ── 版本 API 映射 ────────────────────────────────────────────────────────────
# 将 2.x 与 3.x 间名称不同（或某版本不存在）的 Script-Fu 过程统一为键名。
# 值为 None 表示该版本不支持此查询，调用方应跳过。
# 带 {} 占位符的模板由调用方 .format(id) 填充。

_API_V2: dict[str, str | None] = {
    # app
    "image_list":            "(gimp-image-list)",
    "display_list":          "(gimp-display-list)",
    # image
    "image_width":           "(gimp-image-width {})",
    "image_height":          "(gimp-image-height {})",
    "image_base_type":       "(gimp-image-base-type {})",
    "image_filename":        "(gimp-image-get-filename {})",
    "image_resolution":      "(gimp-image-get-resolution {})",
    "image_uri":             "(gimp-image-get-uri {})",
    "active_layer":          "(gimp-image-get-active-layer {})",
    "undo_stack_size":       None,
    # layer / drawable
    "drawable_visible":      "(gimp-drawable-get-visible {})",
    # context — 2.x 没有
    "context_tool":          None,
    "context_brush_opacity": None,
    "context_font_size":     None,
}

_API_V3: dict[str, str | None] = {
    # app
    "image_list":            "(gimp-get-images)",
    "display_list":          None,
    # image
    "image_width":           "(gimp-image-get-width {})",
    "image_height":          "(gimp-image-get-height {})",
    "image_base_type":       "(gimp-image-get-base-type {})",
    "image_filename":        "(gimp-image-get-file {})",
    "image_resolution":      "(gimp-image-get-resolution {})",
    "image_uri":             None,
    "active_layer":          "(gimp-image-get-selected-layers {})",
    "undo_stack_size":       "(gimp-image-get-undo-stack-size {})",
    # layer / drawable
    "drawable_visible":      "(gimp-drawable-get-visible {})",
    # context — 3.x 有
    "context_tool":          "(gimp-context-get-tool)",
    "context_brush_opacity": "(gimp-context-get-brush-opacity)",
    "context_font_size":     "(gimp-context-get-font-size)",
}

# 精度（bit-depth）枚举
_PRECISIONS: dict[int, str] = {
    100: "u8-non-linear",
    150: "u8-perceptual",
    200: "u8-linear",
    300: "u16-non-linear",
    350: "u16-perceptual",
    400: "u16-linear",
    500: "half-non-linear",
    550: "half-perceptual",
    600: "half-linear",
    700: "u32-non-linear",
    750: "u32-perceptual",
    800: "u32-linear",
    900: "float-non-linear",
    950: "float-perceptual",
    1000: "float-linear",
    1100: "double-non-linear",
    1150: "double-perceptual",
    1200: "double-linear",
}


# ── Scheme 响应解析器 ─────────────────────────────────────────────────────────

def _parse_scheme_value(text: str) -> Any:
    """
    把 Script-Fu 返回的 Scheme 值文本解析为 Python 类型。

    支持：
      - 整数: "42"  → 42
      - 浮点: "3.14" → 3.14
      - 字符串: '"hello"' → "hello"
      - 布尔: "TRUE" / "FALSE" → True / False
      - 空列表: "()" → []
      - 列表: "(1 2 3)" → [1, 2, 3]
      - 嵌套: "((1 2) (3 4))" → [[1,2],[3,4]]
    """
    text = text.strip()
    if not text:
        return None

    # 布尔
    if text.upper() == "TRUE":
        return True
    if text.upper() == "FALSE":
        return False

    # 字符串（带引号）
    if text.startswith('"') and text.endswith('"'):
        return text[1:-1]

    # 数字
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass

    # 列表 / 括号表达式
    if text.startswith("(") and text.endswith(")"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return _parse_scheme_list(inner)

    # 裸字符（symbol）
    return text


def _parse_scheme_list(text: str) -> list:
    """把 Scheme 列表内容（不含外层括号）解析为 Python list。"""
    items = []
    i = 0
    n = len(text)
    while i < n:
        # 跳过空白
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break

        if text[i] == '"':
            # 字符串 token
            j = i + 1
            while j < n and text[j] != '"':
                if text[j] == '\\':
                    j += 1   # 跳过转义字符
                j += 1
            token = text[i:j+1]
            items.append(_parse_scheme_value(token))
            i = j + 1
        elif text[i] == '(':
            # 嵌套列表
            depth = 0
            j = i
            while j < n:
                if text[j] == '(':
                    depth += 1
                elif text[j] == ')':
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            token = text[i:j+1]
            items.append(_parse_scheme_value(token))
            i = j + 1
        else:
            # 普通 token（数字、bool、symbol）
            j = i
            while j < n and not text[j].isspace() and text[j] not in ('(', ')'):
                j += 1
            token = text[i:j]
            if token:
                items.append(_parse_scheme_value(token))
            i = j
    return items


def _color_to_hex(color_val: Any) -> str | None:
    """
    把 Script-Fu 返回的颜色值转为 '#rrggbb' 字符串。

    GIMP Script-Fu 中 (gimp-context-get-foreground) 返回的格式：
      成功时响应字符串为 "(39 96 162)" 或类似三元组列表
    """
    if color_val is None:
        return None
    # GIMP 2.x wraps single return values: [[r, g, b]] → unwrap
    if isinstance(color_val, list) and len(color_val) == 1 and isinstance(color_val[0], list):
        color_val = color_val[0]
    if isinstance(color_val, list) and len(color_val) >= 3:
        try:
            r, g, b = int(color_val[0]), int(color_val[1]), int(color_val[2])
            return f"#{r:02x}{g:02x}{b:02x}"
        except (ValueError, TypeError):
            pass
    if isinstance(color_val, str):
        # 可能已是 "#rrggbb"
        if re.match(r'^#[0-9a-fA-F]{6}$', color_val):
            return color_val.lower()
    return None


# ── GIMPAdapter ───────────────────────────────────────────────────────────────

class GIMPAdapter(Adapter):
    """
    通过 Script-Fu TCP 服务器连接 GIMP，读取完整应用状态。

    使用前请在 GIMP 中启动 Script-Fu 服务器：
      Filters → Script-Fu → Start Server（端口保持默认 10008）
    """

    software: ClassVar[str] = "gimp"

    def __init__(
        self,
        host: str = _DEFAULT_HOST,
        port: int = _DEFAULT_PORT,
    ) -> None:
        self._host = host
        self._port = port
        self._sock: socket.socket | None = None
        self._connected = False
        self._version: str | None = None
        self._gimp_major: int | None = None

    # ── 公共接口 ──────────────────────────────────────────────────────────────

    @staticmethod
    def _clear_crash_recovery():
        """Remove GIMP swap/autosave files to prevent the crash recovery dialog."""
        import glob
        home = Path.home()
        patterns = [
            str(home / "Library/Application Support/GIMP/2.*/tmp/.gimp*"),
            str(home / "Library/Application Support/GIMP/2.*/tmp/*.swap"),
            str(home / ".config/GIMP/2.*/tmp/.gimp*"),
            str(home / ".config/GIMP/2.*/tmp/*.swap"),
            "/tmp/.gimp*",
            # The "Image Recovery" modal that BLOCKS the Script-Fu server thread
            # is driven by these backup-*.xcf files, NOT the swap files above.
            str(home / "Library/Application Support/GIMP/2.*/backups/*.xcf"),
            str(home / ".config/GIMP/2.*/backups/*.xcf"),
        ]
        for pat in patterns:
            for f in glob.glob(pat):
                try:
                    Path(f).unlink()
                except OSError:
                    pass

    def launch_if_needed(self, source_file: str | None = None) -> None:
        """Launch GIMP with Script-Fu server if not already running.

        All versions / platforms: uses --batch-interpreter plug-in-script-fu-eval
        with (plug-in-script-fu-server 1 "127.0.0.1" port logfile) to start it.
        GIMP 3.x on macOS: falls back to AppleScript if --batch path fails.
        """
        if self._is_port_open():
            return

        self._clear_crash_recovery()

        gimp_major = self._gimp_major_version()

        if gimp_major >= 3 and platform.system() == "Darwin":
            # GIMP 3.x dropped (server-start) from Script-Fu.
            # Open GIMP GUI with the source file, then trigger the server via AppleScript.
            open_cmd = ["open", "-a", "GIMP"]
            if source_file:
                open_cmd += [source_file]
            subprocess.Popen(open_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(6)   # wait for GIMP to fully initialise

            # AppleScript: activate GIMP and click Filters → Script-Fu → Start Server
            _apple_start_server = f"""
tell application "GIMP"
    activate
end tell
delay 1
tell application "System Events"
    tell process "GIMP"
        click menu item "Script-Fu" of menu "Filters" of menu bar 1
        delay 0.5
        click menu item "Start Server…" of menu "Script-Fu" of menu "Filters" of menu bar 1
        delay 1
        -- confirm the dialog (default port, click Start)
        try
            click button "Start" of window 1
        end try
    end tell
end tell
"""
            try:
                subprocess.run(["osascript", "-e", _apple_start_server],
                               capture_output=True, timeout=15)
            except Exception:
                pass

        else:
            # GIMP 2.x: use plug-in-script-fu-server via --batch-interpreter
            # IP must be "127.0.0.1": an empty IP string fails to bind on the
            # macOS MacPorts GIMP 2.10 build (server never listens). logfile
            # /tmp/sfu.log surfaces "Script-Fu server initialized and listening".
            cmd = [_gimp_bin(), "--no-splash",
                   "--stack-trace-mode=never",
                   "--batch-interpreter", "plug-in-script-fu-eval",
                   "--batch", f'(plug-in-script-fu-server 1 "127.0.0.1" {self._port} "/tmp/sfu.log")']
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        for _ in range(30):
            time.sleep(1)
            if self._is_port_open():
                time.sleep(0.5)
                return
        raise AdapterError(
            f"GIMP Script-Fu server not available on port {self._port} after 30s.\n"
            "Manual start: in GIMP → Filters → Script-Fu → Start Server"
        )

    def _gimp_major_version(self) -> int:
        """Return GIMP major version (2 or 3) by running gimp --version."""
        try:
            out = subprocess.run(
                [_gimp_bin(), "--version"],
                capture_output=True, text=True, timeout=5,
            ).stdout + subprocess.run(
                [_gimp_bin(), "--version"],
                capture_output=True, text=True, timeout=5,
            ).stderr
            import re
            m = re.search(r"version (\d+)", out)
            return int(m.group(1)) if m else 2
        except Exception:
            return 2

    def _is_port_open(self) -> bool:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1)
            s.connect((self._host, self._port))
            s.close()
            return True
        except OSError:
            return False

    def connect(self) -> None:
        """连接 Script-Fu TCP 服务器，发送 (gimp-version) 验证连接。"""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(_CONNECT_TIMEOUT)
            sock.connect((self._host, self._port))
            sock.settimeout(_RECV_TIMEOUT)
            self._sock = sock
        except OSError as e:
            raise AdapterError(
                f"无法连接 GIMP Script-Fu 服务器 {self._host}:{self._port} — {e}\n"
                "请确认：\n"
                "  1. GIMP 已运行\n"
                "  2. 已启动 Script-Fu 服务器：Filters → Script-Fu → Start Server\n"
                "  3. 端口默认为 10008"
            ) from e

        # 验证连接
        try:
            result = self._run("(gimp-version)")
            # GIMP 2.x wraps scalar returns: ['2.10.36'] → '2.10.36'
            if isinstance(result, list) and len(result) == 1 and isinstance(result[0], str):
                result = result[0]
            self._version = result if isinstance(result, str) else str(result)
            try:
                self._gimp_major = int(self._version.split(".")[0])
            except (ValueError, AttributeError):
                self._gimp_major = 2
            self._connected = True
        except Exception as e:
            self._sock.close()
            self._sock = None
            raise AdapterError(f"Script-Fu 服务器连接测试失败: {e}") from e

    def is_alive(self) -> bool:
        """检查连接是否仍然有效。"""
        if not self._connected or self._sock is None:
            return False
        try:
            result = self._run("(gimp-version)")
            return result is not None
        except Exception:
            self._connected = False
            return False

    def close(self) -> None:
        """关闭 TCP 连接。"""
        self._connected = False
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def snapshot(self) -> CanonicalState:
        """
        采集 GIMP 完整状态，返回 CanonicalState。

        命名空间：
          app           — 版本、显示列表
          images[]      — 所有打开图像的信息（图层、通道、路径、选区）
          active_image  — 当前活动图像（冗余方便访问）
          active_layer  — 当前活动图层
          selection     — 当前选区
          context       — 工具上下文（工具、颜色、画笔、字体等）
          display       — 显示器/画布信息
        """
        if not self._connected:
            raise AdapterError("尚未连接，请先调用 connect()")

        probe_errors: list[str] = []

        def q(cmd: str, err_label: str = "") -> Any:
            """执行命令并捕获错误，失败时记录到 probe_errors 并返回 None。"""
            try:
                return self._run(cmd)
            except Exception as e:
                label = err_label or cmd[:60]
                probe_errors.append(f"{label}: {e}")
                return None

        # ── 版本 API 选择 ────────────────────────────────────────────────────
        version = q("(gimp-version)")
        if isinstance(version, list) and len(version) == 1:
            version = version[0]
        major = self._gimp_major or 2
        api = _API_V3 if major >= 3 else _API_V2

        def qv(key: str, *fmt_args: Any) -> Any:
            """按版本 API 表查询；该版本不支持则返回 None 且不记 error。"""
            tmpl = api[key]
            if tmpl is None:
                return None
            cmd = tmpl.format(*fmt_args) if fmt_args else tmpl
            return q(cmd)

        # ── app ───────────────────────────────────────────────────────────────
        image_ids   = _parse_id_list(qv("image_list"))
        display_ids = _parse_id_list(qv("display_list"))

        app: dict[str, Any] = {
            "version":      str(version) if version is not None else None,
            "display_ids":  display_ids,
            "image_ids":    image_ids,
            "image_count":  len(image_ids),
        }

        # ── context ───────────────────────────────────────────────────────────
        tool_raw          = qv("context_tool")
        fg_raw            = q("(gimp-context-get-foreground)")
        bg_raw            = q("(gimp-context-get-background)")
        brush_raw         = q("(gimp-context-get-brush)")
        brush_size_raw    = q("(gimp-context-get-brush-size)")
        brush_opacity_raw = qv("context_brush_opacity")
        opacity_raw       = q("(gimp-context-get-opacity)")
        paint_mode_raw    = q("(gimp-context-get-paint-mode)")
        font_raw          = q("(gimp-context-get-font)")
        font_size_raw     = qv("context_font_size")
        line_width_raw    = q("(gimp-context-get-line-width)")
        stroke_method_raw = q("(gimp-context-get-stroke-method)")
        interpolation_raw = q("(gimp-context-get-interpolation)")
        gradient_raw      = q("(gimp-context-get-gradient)")
        pattern_raw       = q("(gimp-context-get-pattern)")

        # tool: Script-Fu 返回 "gimp-paintbrush" 等字符串
        tool_name: str | None = None
        if isinstance(tool_raw, str):
            tool_name = tool_raw
        elif isinstance(tool_raw, list) and tool_raw:
            tool_name = str(tool_raw[0])

        # 颜色：返回值为 (r g b) 列表
        fg_color = _color_to_hex(fg_raw if isinstance(fg_raw, list) else None)
        bg_color = _color_to_hex(bg_raw if isinstance(bg_raw, list) else None)

        # 画笔名
        brush_name: str | None = None
        if isinstance(brush_raw, str):
            brush_name = brush_raw
        elif isinstance(brush_raw, list) and brush_raw:
            brush_name = str(brush_raw[0])

        # 字体名
        font_name: str | None = None
        if isinstance(font_raw, str):
            font_name = font_raw
        elif isinstance(font_raw, list) and font_raw:
            font_name = str(font_raw[0])

        # 描边方法
        stroke_method_int = None
        if isinstance(stroke_method_raw, int):
            stroke_method_int = stroke_method_raw
        elif isinstance(stroke_method_raw, list) and stroke_method_raw:
            try:
                stroke_method_int = int(stroke_method_raw[0])
            except (ValueError, TypeError):
                pass

        # 插值方式
        interpolation_int = None
        if isinstance(interpolation_raw, int):
            interpolation_int = interpolation_raw
        elif isinstance(interpolation_raw, list) and interpolation_raw:
            try:
                interpolation_int = int(interpolation_raw[0])
            except (ValueError, TypeError):
                pass

        # paint mode
        paint_mode_int = None
        if isinstance(paint_mode_raw, int):
            paint_mode_int = paint_mode_raw
        elif isinstance(paint_mode_raw, list) and paint_mode_raw:
            try:
                paint_mode_int = int(paint_mode_raw[0])
            except (ValueError, TypeError):
                pass

        gradient_name = _scalar_str(gradient_raw)
        pattern_name  = _scalar_str(pattern_raw)

        context: dict[str, Any] = {
            "tool":             tool_name,
            "foreground":       fg_color,
            "background":       bg_color,
            "brush":            brush_name,
            "brush_size":       _as_float(brush_size_raw),
            "brush_opacity":    _as_float(brush_opacity_raw),
            "opacity":          _as_float(opacity_raw),
            "paint_mode":       paint_mode_int,
            "paint_mode_name":  _LAYER_MODES.get(paint_mode_int, str(paint_mode_int)) if paint_mode_int is not None else None,
            "font":             font_name,
            "font_size":        _as_float(font_size_raw),
            "gradient":         gradient_name,
            "pattern":          pattern_name,
            "line_width":       _as_float(line_width_raw),
            "stroke_method":    stroke_method_int,
            "stroke_method_name": _STROKE_METHODS.get(stroke_method_int, str(stroke_method_int)) if stroke_method_int is not None else None,
            "interpolation":    interpolation_int,
            "interpolation_name": _INTERPOLATION_TYPES.get(interpolation_int, str(interpolation_int)) if interpolation_int is not None else None,
        }

        # ── 遍历图像 ──────────────────────────────────────────────────────────
        images: list[dict[str, Any]] = []
        active_image_state: dict | None = None
        active_layer_state: dict | None = None
        selection_state: dict | None = None

        for img_id in image_ids:
            img_state = self._collect_image(img_id, q, probe_errors, api)
            images.append(img_state)

        # 确定活动图像（display_ids 里第一个对应的图像）
        # GIMP 中最近打开的图像 ID 最大（image-list 以降序返回）
        active_img_id: int | None = None
        if image_ids:
            # gimp-display-get-image 逐个查询显示关联的图像
            for disp_id in display_ids:
                r = q(f"(gimp-display-get-image {disp_id})")
                if r is not None:
                    candidate = r if isinstance(r, int) else (r[0] if isinstance(r, list) and r else None)
                    if candidate is not None and int(candidate) in image_ids:
                        active_img_id = int(candidate)
                        break
            # fallback: image_list 第一个（最新的）
            if active_img_id is None:
                active_img_id = image_ids[0]

        # 从已收集列表里找到 active image
        for img_state in images:
            if img_state.get("id") == active_img_id:
                active_image_state = img_state
                break

        # 活动图像下的活动图层与选区
        if active_img_id is not None:
            active_layer_raw = qv("active_layer", active_img_id)
            if major >= 3:
                inner = active_layer_raw[1] if (isinstance(active_layer_raw, list) and len(active_layer_raw) >= 2 and isinstance(active_layer_raw[1], list)) else active_layer_raw
                active_layer_id = _scalar_int(inner[0] if isinstance(inner, list) and inner else inner)
            else:
                active_layer_id = _scalar_int(active_layer_raw)
            if active_layer_id is not None and active_layer_id >= 0:
                active_layer_state = self._collect_layer(active_layer_id, q, probe_errors, api)

            selection_state = self._collect_selection(active_img_id, q, probe_errors)

        # ── display ───────────────────────────────────────────────────────────
        display: dict[str, Any] = {
            "display_ids": display_ids,
            "active_image_id": active_img_id,
        }

        # ── preferences (gimprc) ─────────────────────────────────────────────
        _GIMPRC_KEYS = [
            "theme", "minimum-undo-levels", "undo-levels",
            "icon-theme", "icon-size", "toolbox-groups",
            # OSWorld round-0 config getters also inspect these persisted
            # gimprc options.  Keep them in the task-neutral snapshot so one
            # calibrated mapping covers every task using the same getter.
            "hide-docks", "layer-new-name",
        ]
        preferences: dict[str, Any] = {}
        for _grc_key in _GIMPRC_KEYS:
            _grc_raw = q(f'(gimp-gimprc-query "{_grc_key}")', f"pref:{_grc_key}")
            _grc_val = _scalar_str(_grc_raw)
            if _grc_val is not None:
                preferences[_grc_key] = _grc_val

        # ── 活动图像 Meta ─────────────────────────────────────────────────────
        active_filename: str | None = None
        is_dirty: bool | None = None
        if active_image_state:
            active_filename = active_image_state.get("filename")
            is_dirty = active_image_state.get("dirty")

        return CanonicalState.new(
            self.software,
            meta=Meta(
                software=self.software,
                app_version=str(version) if version is not None else None,
                filename=active_filename,
                modified=is_dirty,
            ),
            state={
                "app":          app,
                "images":       images,
                "active_image": active_image_state,
                "active_layer": active_layer_state,
                "selection":    selection_state,
                "context":      context,
                "display":      display,
                "preferences":  preferences,
            },
            extra={"probe_errors": probe_errors},
        )

    # ── 内部：收集图像信息 ────────────────────────────────────────────────────

    def _collect_image(
        self, img_id: int,
        q,
        probe_errors: list[str],
        api: dict[str, str | None],
    ) -> dict[str, Any]:
        """收集单个图像的完整状态。"""

        def qi(cmd_tmpl: str) -> Any:
            return q(cmd_tmpl.format(img_id), f"image[{img_id}]:{cmd_tmpl.split()[0]}")

        def qiv(key: str) -> Any:
            """按版本 API 表查询图像级命令。"""
            tmpl = api[key]
            if tmpl is None:
                return None
            return q(tmpl.format(img_id), f"image[{img_id}]:{key}")

        width_raw     = qiv("image_width")
        height_raw    = qiv("image_height")
        base_type_raw = qiv("image_base_type")
        dirty_raw     = qi("(gimp-image-is-dirty {})")
        filename_raw  = qiv("image_filename")
        uri_raw       = qiv("image_uri")
        layers_raw    = qi("(gimp-image-get-layers {})")
        channels_raw  = qi("(gimp-image-get-channels {})")
        vectors_raw   = qi("(gimp-image-get-vectors {})")
        res_raw       = qiv("image_resolution")
        precision_raw = qi("(gimp-image-get-precision {})")
        unit_raw      = qi("(gimp-image-get-unit {})")

        # 尺寸
        width  = _scalar_int(width_raw)
        height = _scalar_int(height_raw)

        # 色彩模式
        base_type_int = _scalar_int(base_type_raw)
        base_type_name = _BASE_TYPES.get(base_type_int, str(base_type_int)) if base_type_int is not None else None

        # 脏标记
        dirty = _scalar_bool(dirty_raw)

        # 文件名
        filename: str | None = None
        if isinstance(filename_raw, str):
            filename = filename_raw
        elif isinstance(filename_raw, list) and filename_raw:
            fn = filename_raw[0]
            filename = fn if isinstance(fn, str) else None

        # URI
        uri: str | None = None
        if isinstance(uri_raw, str):
            uri = uri_raw
        elif isinstance(uri_raw, list) and uri_raw:
            u = uri_raw[0]
            uri = u if isinstance(u, str) else None

        # 图层 / 通道 / 路径 ID 列表（兼容 GIMP 2.x 和 3.x 格式）
        layer_ids   = _parse_id_list(layers_raw)
        channel_ids = _parse_id_list(channels_raw)
        vector_ids  = _parse_id_list(vectors_raw)

        # 分辨率
        x_res: float | None = None
        y_res: float | None = None
        if isinstance(res_raw, list) and len(res_raw) >= 2:
            try:
                x_res = float(res_raw[0])
                y_res = float(res_raw[1])
            except (ValueError, TypeError):
                pass

        # precision / unit
        precision_int = _scalar_int(precision_raw)
        precision_name = _PRECISIONS.get(precision_int, str(precision_int)) if precision_int is not None else None
        unit_int = _scalar_int(unit_raw)

        # 收集图层详情（只取前 20 层，防止大图卡顿）
        layers_info: list[dict] = []
        for lid in layer_ids[:20]:
            linfo = self._collect_layer(lid, q, probe_errors, api)
            layers_info.append(linfo)

        # 通道名称（轻量）
        channels_info: list[dict] = []
        for cid in channel_ids[:10]:
            name_raw = q(f"(gimp-item-get-name {cid})", f"channel[{cid}]:name")
            cname = name_raw if isinstance(name_raw, str) else (
                name_raw[0] if isinstance(name_raw, list) and name_raw else str(cid)
            )
            channels_info.append({"id": cid, "name": cname})

        # 路径名称（轻量）
        vectors_info: list[dict] = []
        for vid in vector_ids[:10]:
            name_raw = q(f"(gimp-item-get-name {vid})", f"vector[{vid}]:name")
            vname = name_raw if isinstance(name_raw, str) else (
                name_raw[0] if isinstance(name_raw, list) and name_raw else str(vid)
            )
            vectors_info.append({"id": vid, "name": vname})

        undo_size = _scalar_int(qiv("undo_stack_size"))

        return {
            "id":             img_id,
            "width":          width,
            "height":         height,
            "base_type":      base_type_int,
            "base_type_name": base_type_name,
            "precision":      precision_int,
            "precision_name": precision_name,
            "unit":           unit_int,
            "dirty":          dirty,
            "filename":       filename,
            "uri":            uri,
            "resolution_x":   x_res,
            "resolution_y":   y_res,
            "layer_count":    len(layer_ids),
            "layers":         layers_info,
            "layer_ids":      layer_ids,
            "channel_count":  len(channel_ids),
            "channels":       channels_info,
            "vector_count":   len(vector_ids),
            "vectors":        vectors_info,
            "undo_stack_size": undo_size,
        }

    def _collect_layer(
        self, layer_id: int,
        q,
        probe_errors: list[str],
        api: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        """收集单个图层的详细信息。"""

        name_raw       = q(f"(gimp-item-get-name {layer_id})")
        width_raw      = q(f"(gimp-drawable-width {layer_id})")
        height_raw     = q(f"(gimp-drawable-height {layer_id})")
        offsets_raw    = q(f"(gimp-drawable-offsets {layer_id})")
        opacity_raw    = q(f"(gimp-layer-get-opacity {layer_id})")
        # drawable-visible: 2.x = gimp-drawable-get-visible, 3.x 同名
        vis_tmpl = api["drawable_visible"] if api else "(gimp-drawable-get-visible {})"
        visible_raw    = q(vis_tmpl.format(layer_id)) if vis_tmpl else None
        mode_raw       = q(f"(gimp-layer-get-mode {layer_id})")
        floating_raw   = q(f"(gimp-layer-is-floating-sel {layer_id})")
        mask_raw       = q(f"(gimp-layer-get-mask {layer_id})")
        lock_alpha_raw = q(f"(gimp-layer-get-lock-alpha {layer_id})")
        lock_content_raw = q(f"(gimp-item-get-lock-content {layer_id})")
        has_alpha_raw    = q(f"(gimp-drawable-has-alpha {layer_id})")

        name: str | None = None
        if isinstance(name_raw, str):
            name = name_raw
        elif isinstance(name_raw, list) and name_raw:
            name = str(name_raw[0])

        width  = _scalar_int(width_raw)
        height = _scalar_int(height_raw)

        off_x: int | None = None
        off_y: int | None = None
        if isinstance(offsets_raw, list) and len(offsets_raw) >= 2:
            try:
                off_x = int(offsets_raw[0])
                off_y = int(offsets_raw[1])
            except (ValueError, TypeError):
                pass

        opacity    = _as_float(opacity_raw)
        visible    = _scalar_bool(visible_raw)
        mode_int   = _scalar_int(mode_raw)
        mode_name  = _LAYER_MODES.get(mode_int, str(mode_int)) if mode_int is not None else None
        is_float   = _scalar_bool(floating_raw)
        mask_id    = _scalar_int(mask_raw)
        lock_alpha = _scalar_bool(lock_alpha_raw)
        lock_content = _scalar_bool(lock_content_raw)
        has_alpha = _scalar_bool(has_alpha_raw)

        return {
            "id":         layer_id,
            "name":       name,
            "width":      width,
            "height":     height,
            "offset_x":   off_x,
            "offset_y":   off_y,
            "opacity":    opacity,
            "visible":    visible,
            "mode":       mode_int,
            "mode_name":  mode_name,
            "is_floating": is_float,
            "lock_alpha": lock_alpha,
            "lock_content": lock_content,
            "has_alpha":  has_alpha,
            "has_mask":   mask_id is not None and mask_id >= 0,
            "mask_id":    mask_id if (mask_id is not None and mask_id >= 0) else None,
        }

    def _collect_selection(
        self, img_id: int,
        q,
        probe_errors: list[str],
    ) -> dict[str, Any]:
        """收集图像选区信息。"""
        empty_raw  = q(f"(gimp-selection-is-empty {img_id})", "selection:is-empty")
        bounds_raw = q(f"(gimp-selection-bounds {img_id})", "selection:bounds")

        is_empty = _scalar_bool(empty_raw)

        # (gimp-selection-bounds img) 返回 (non-empty x1 y1 x2 y2)
        # 以列表形式: [non_empty, x1, y1, x2, y2]
        bounds: dict | None = None
        if isinstance(bounds_raw, list) and len(bounds_raw) >= 5:
            try:
                non_empty = int(bounds_raw[0])
                if non_empty:
                    bounds = {
                        "x1": int(bounds_raw[1]),
                        "y1": int(bounds_raw[2]),
                        "x2": int(bounds_raw[3]),
                        "y2": int(bounds_raw[4]),
                    }
            except (ValueError, TypeError):
                pass
        elif isinstance(bounds_raw, list) and len(bounds_raw) == 4:
            # 有的版本直接返回 4 个坐标
            try:
                bounds = {
                    "x1": int(bounds_raw[0]),
                    "y1": int(bounds_raw[1]),
                    "x2": int(bounds_raw[2]),
                    "y2": int(bounds_raw[3]),
                }
            except (ValueError, TypeError):
                pass

        sel: dict[str, Any] = {
            "is_empty": is_empty if is_empty is not None else True,
            "bounds":   bounds,
        }
        if bounds:
            sel["width"]  = bounds["x2"] - bounds["x1"]
            sel["height"] = bounds["y2"] - bounds["y1"]

        return sel

    # ── 底层传输 ──────────────────────────────────────────────────────────────

    def execute(self, script_fu: str) -> dict:
        """Execute a Script-Fu expression and return {"ok": bool, "result": ...}."""
        try:
            result = self._run(script_fu)
            return {"ok": True, "result": result}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _run(self, command: str) -> Any:
        """
        通过 Script-Fu 二进制帧协议发送命令，返回解析后的 Python 值。

        协议（参见 script-fu-server.c）：
          发送: MAGIC(1) + LEN_H(1) + LEN_L(1) + CMD(n)
          接收: MAGIC(1) + ERR(1)   + LEN_H(1) + LEN_L(1) + MSG(n)
        """
        if self._sock is None:
            raise AdapterError("socket 未连接")

        cmd_bytes = command.encode("utf-8")
        n = len(cmd_bytes)
        header = bytes([_MAGIC, (n >> 8) & 0xFF, n & 0xFF])
        self._sock.sendall(header + cmd_bytes)

        # 接收 4 字节响应头
        resp_header = self._recvn(4)
        if resp_header[0] != _MAGIC:
            raise AdapterError(f"非法魔数字节: 0x{resp_header[0]:02x}")

        error_byte = resp_header[1]
        resp_len = (resp_header[2] << 8) | resp_header[3]

        # 接收响应体
        resp_body = self._recvn(resp_len).decode("utf-8", errors="replace")

        if error_byte:
            raise AdapterError(f"Script-Fu 错误: {resp_body}")

        return _parse_scheme_value(resp_body)

    def _recvn(self, n: int) -> bytes:
        """精确接收 n 个字节。"""
        buf = bytearray()
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                raise AdapterError("连接被对端关闭")
            buf.extend(chunk)
        return bytes(buf)


# ── 辅助函数 ──────────────────────────────────────────────────────────────────

def _scalar_int(val: Any) -> int | None:
    """把 Script-Fu 返回值强制转为标量 int，失败返回 None。"""
    if val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val)
    if isinstance(val, list):
        if len(val) == 1:
            return _scalar_int(val[0])
        if len(val) == 0:
            return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def _scalar_str(val: Any) -> str | None:
    """把 Script-Fu 返回值提取为标量字符串。"""
    if val is None:
        return None
    if isinstance(val, str):
        return val
    if isinstance(val, list) and len(val) == 1:
        return _scalar_str(val[0])
    return None


def _scalar_bool(val: Any) -> bool | None:
    """把 Script-Fu 返回值强制转为 bool，失败返回 None。"""
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return bool(val)
    if isinstance(val, list) and len(val) == 1:
        return _scalar_bool(val[0])
    if isinstance(val, str):
        if val.upper() == "TRUE":
            return True
        if val.upper() == "FALSE":
            return False
    return None


def _as_float(val: Any) -> float | None:
    """把 Script-Fu 返回值转为 float，失败返回 None。"""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, list):
        if len(val) == 1:
            return _as_float(val[0])
    try:
        return float(val)
    except (ValueError, TypeError):
        return None
