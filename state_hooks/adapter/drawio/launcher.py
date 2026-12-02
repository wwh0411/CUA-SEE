"""
drawio 进程管理：确保 drawio 以 CDP debug 模式运行。

用法：
    from state_hooks.drawio.launcher import ensure_drawio_debug

    with ensure_drawio_debug(port=9222) as adapter:
        snap = adapter.snapshot()

或单独调用：
    from state_hooks.drawio.launcher import DrawioLauncher
    launcher = DrawioLauncher(port=9222)
    launcher.ensure()          # 保证 debug 模式 drawio 在跑
    launcher.stop()            # 关闭由本模块启动的 drawio（不动用户自己开的）
"""

from __future__ import annotations

import os
import platform
import signal
import subprocess
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .adapter import DrawioAdapter
from ..core.transports.cdp import CDPError

# ── 平台配置 ──────────────────────────────────────────────────────────────────

def _find_drawio_binary() -> Path:
    """按优先级查找 drawio 可执行文件路径。"""
    candidates = [
        Path("/Applications/draw.io.app/Contents/MacOS/draw.io"),         # macOS
        Path("/usr/bin/drawio"),                                           # Linux flatpak/deb
        Path("/usr/local/bin/drawio"),
        Path(os.path.expanduser("~/.local/bin/drawio")),
        Path("/snap/bin/drawio"),
    ]
    for p in candidates:
        if p.exists():
            return p
    raise FileNotFoundError(
        "找不到 drawio 可执行文件。请安装 draw.io desktop，"
        f"或在 launcher.py 里手动添加路径。已尝试：{candidates}"
    )


def _drawio_pids() -> list[int]:
    """返回所有 drawio 主进程 PID（排除 Helper 子进程）。"""
    try:
        out = subprocess.check_output(
            ["pgrep", "-f", "draw.io.app/Contents/MacOS/draw.io"],
            text=True, stderr=subprocess.DEVNULL,
        )
        pids = [int(p) for p in out.split() if p.strip()]
        # 过滤 Helper 进程（只保留主进程：命令行里不含 --type=）
        result = []
        for pid in pids:
            try:
                cmdline = Path(f"/proc/{pid}/cmdline").read_text().replace("\x00", " ")
            except FileNotFoundError:
                # macOS 没有 /proc，用 ps 取命令行
                cmdline = subprocess.check_output(
                    ["ps", "-p", str(pid), "-o", "command="],
                    text=True, stderr=subprocess.DEVNULL,
                )
            if "--type=" not in cmdline:  # Helper 进程都带 --type=xxx
                result.append(pid)
        return result
    except subprocess.CalledProcessError:
        return []


def _is_debug_mode(pid: int) -> bool:
    """判断指定 PID 的 drawio 进程是否以 --remote-debugging-port 启动。"""
    try:
        cmdline = subprocess.check_output(
            ["ps", "-p", str(pid), "-o", "command="],
            text=True, stderr=subprocess.DEVNULL,
        )
        return "--remote-debugging-port" in cmdline
    except subprocess.CalledProcessError:
        return False


def _cdp_ready(port: int, timeout: float = 0.5, require_page: bool = False) -> bool:
    """快速探测 CDP HTTP 端口是否可用。

    require_page=True 时还要求至少存在一个 type=page 的标签页（drawio 窗口已就绪）。
    """
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=timeout) as r:
            if r.status != 200:
                return False
            if require_page:
                import json as _json
                pages = _json.loads(r.read())
                return any(p.get("type") == "page" for p in pages)
            return True
    except Exception:
        return False


# ── 主类 ──────────────────────────────────────────────────────────────────────

class DrawioLauncher:
    """负责管理 drawio 进程，确保其以 CDP debug 模式运行。

    策略：
    1. 检测是否已有 debug 模式的 drawio 在跑 → 直接用
    2. 有 drawio 在跑但不是 debug 模式 → 关掉，重启为 debug 模式
    3. 没有 drawio → 直接启动 debug 模式
    """

    def __init__(self, port: int = 9222, startup_timeout: float = 15.0):
        self.port = port
        self.startup_timeout = startup_timeout
        self._launched_pid: int | None = None   # 本模块启动的进程 PID
        self._binary: Path | None = None

    def _binary_path(self) -> Path:
        if self._binary is None:
            self._binary = _find_drawio_binary()
        return self._binary

    # ── 状态检测 ────────────────────────────────────────────────────────────

    def status(self) -> dict:
        """返回当前状态快照，用于诊断。"""
        pids = _drawio_pids()
        debug_pids = [p for p in pids if _is_debug_mode(p)]
        cdp_ok = _cdp_ready(self.port)
        return {
            "running_pids": pids,
            "debug_mode_pids": debug_pids,
            "cdp_ready": cdp_ok,
            "port": self.port,
        }

    # ── 进程控制 ────────────────────────────────────────────────────────────

    def _kill_all(self, graceful_wait: float = 3.0) -> None:
        """关闭所有 drawio 主进程。先 SIGTERM，等待后 SIGKILL。"""
        pids = _drawio_pids()
        if not pids:
            return
        print(f"[launcher] 关闭 drawio 进程 {pids}（SIGTERM）...")
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

        deadline = time.time() + graceful_wait
        while time.time() < deadline:
            if not _drawio_pids():
                break
            time.sleep(0.3)

        remaining = _drawio_pids()
        if remaining:
            print(f"[launcher] 强制 SIGKILL {remaining}")
            for pid in remaining:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            time.sleep(0.5)

    def _launch(self) -> None:
        """以 debug 模式启动 drawio，记录 PID。"""
        binary = self._binary_path()
        cmd = [str(binary),
               f"--remote-debugging-port={self.port}",
               "--remote-allow-origins=*"]
        if self.port != 9222:
            user_data = f"/tmp/drawio-{self.port}"
            cmd.append(f"--user-data-dir={user_data}")
        print(f"[launcher] 启动 drawio: {' '.join(cmd)}")
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self._launched_pid = proc.pid
        print(f"[launcher] drawio PID={proc.pid}")

    def _wait_for_cdp(self) -> None:
        """轮询直到 CDP 端口就绪且至少有一个可用页面，超时则抛异常。"""
        deadline = time.time() + self.startup_timeout
        dots = 0
        port_ok = False
        while time.time() < deadline:
            if not port_ok:
                if _cdp_ready(self.port, timeout=1.0):
                    port_ok = True
                    print(f"\n[launcher] CDP 端口 {self.port} 就绪，等待页面...")
            else:
                if _cdp_ready(self.port, timeout=1.0, require_page=True):
                    print(f"[launcher] drawio 页面已就绪 ✓")
                    return
            time.sleep(0.5)
            dots += 1
            if dots % 4 == 0:
                print(f"[launcher] 等待 drawio CDP... ({dots//2}s)")
        raise TimeoutError(
            f"drawio 在 {self.startup_timeout}s 内未就绪（port {self.port}）"
        )

    # ── 主入口 ──────────────────────────────────────────────────────────────

    def ensure(self, multi_instance: bool = False) -> "DrawioLauncher":
        """确保 drawio 以 debug 模式运行。返回 self，支持链式调用。

        multi_instance=False（默认）：
        - 若 CDP 已可用 → 什么都不做
        - 若有非 debug 模式的 drawio → 关掉后重启为 debug 模式
        - 若没有 drawio → 直接启动

        multi_instance=True：
        - 若目标端口 CDP 已可用 → 什么都不做
        - 否则直接启动新实例（不杀其他端口的 drawio）
        """
        if _cdp_ready(self.port, require_page=True):
            print(f"[launcher] drawio 已在 debug 模式运行（port {self.port}）✓")
            return self

        if multi_instance:
            print(f"[launcher] 启动 drawio 新实例（port {self.port}）...")
        else:
            pids = _drawio_pids()
            if pids:
                print(f"[launcher] drawio 在运行（{pids}）但不是 debug 模式，重启...")
                self._kill_all()
            else:
                print("[launcher] drawio 未运行，启动中...")

        self._launch()
        self._wait_for_cdp()
        return self

    def stop(self) -> None:
        """只关闭本模块启动的 drawio（不影响用户手动开的进程）。"""
        if self._launched_pid is None:
            return
        try:
            os.kill(self._launched_pid, signal.SIGTERM)
            print(f"[launcher] 已关闭 drawio（PID {self._launched_pid}）")
        except ProcessLookupError:
            pass
        self._launched_pid = None

    def connect(self) -> DrawioAdapter:
        """ensure() 后返回已连接的 adapter。"""
        self.ensure()
        adapter = DrawioAdapter(port=self.port)
        try:
            adapter.connect()
        except CDPError as e:
            raise RuntimeError(f"drawio CDP 连接失败（已确认端口就绪）: {e}") from e
        return adapter


# ── 便捷 context manager ──────────────────────────────────────────────────────

@contextmanager
def ensure_drawio_debug(port: int = 9222,
                        startup_timeout: float = 15.0,
                        stop_on_exit: bool = False) -> Iterator[DrawioAdapter]:
    """Context manager：进入时确保 drawio debug 模式，退出时可选关闭。

    stop_on_exit=False（默认）：退出后不关闭 drawio（保留用户界面）
    stop_on_exit=True：退出后关闭本模块启动的 drawio
    """
    launcher = DrawioLauncher(port=port, startup_timeout=startup_timeout)
    adapter = launcher.connect()
    try:
        yield adapter
    finally:
        adapter.close()
        if stop_on_exit:
            launcher.stop()
