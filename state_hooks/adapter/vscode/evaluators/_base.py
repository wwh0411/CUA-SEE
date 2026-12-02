"""
VS Code 评测基础工具函数。

每个函数接受一个 CanonicalState（或其 .state dict），返回 (passed: bool, message: str)。
"""

from __future__ import annotations

from typing import Any


def _get(state: dict, *keys, default=None) -> Any:
    """递归从嵌套 dict 取值，任一层缺失则返回 default。"""
    cur = state
    for k in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k, default)
    return cur


def check_field(state: dict, *keys, expected=None, contains: str | None = None,
                nonempty: bool = False) -> tuple[bool, str]:
    """
    通用字段检查。

    Parameters
    ----------
    state:
        CanonicalState.state dict
    *keys:
        路径，例如 "editors", "active_file"
    expected:
        精确匹配期望值（None 表示不检查）
    contains:
        字符串包含检查（值转 str 后检查）
    nonempty:
        为 True 时检查值非 None 且非空字符串
    """
    path = " > ".join(str(k) for k in keys)
    val = _get(state, *keys)

    if nonempty:
        ok = val is not None and str(val) != ""
        return ok, f"{path} = {val!r} ({'非空' if ok else '为空/None'})"

    if expected is not None:
        ok = val == expected
        return ok, f"{path}: 期望 {expected!r}, 实际 {val!r}"

    if contains is not None:
        ok = contains in str(val or "")
        return ok, f"{path} = {val!r} ({'含有' if ok else '不含'} {contains!r})"

    return val is not None, f"{path} = {val!r}"


def check_active_file(state: dict, expected_path: str | None = None,
                      expected_suffix: str | None = None) -> tuple[bool, str]:
    """检查当前活动文件。"""
    active = _get(state, "editors", "active_file")
    if expected_path:
        ok = active == expected_path
        return ok, f"active_file: 期望 {expected_path!r}, 实际 {active!r}"
    if expected_suffix:
        ok = bool(active and str(active).endswith(expected_suffix))
        return ok, f"active_file {active!r} {'以' if ok else '未以'} {expected_suffix!r} 结尾"
    ok = active is not None and str(active) != ""
    return ok, f"active_file = {active!r}"


def check_git_branch(state: dict, expected_branch: str) -> tuple[bool, str]:
    """检查 git 当前分支名。"""
    branch = _get(state, "git", "branch")
    ok = branch == expected_branch
    return ok, f"git.branch: 期望 {expected_branch!r}, 实际 {branch!r}"


def check_problem_count(state: dict, *, max_errors: int = 0,
                        max_warnings: int | None = None) -> tuple[bool, str]:
    """检查诊断问题数量。"""
    errors   = _get(state, "problems", "error_count", default=0) or 0
    warnings = _get(state, "problems", "warning_count", default=0) or 0
    err_ok   = errors <= max_errors
    warn_ok  = (max_warnings is None) or (warnings <= max_warnings)
    ok = err_ok and warn_ok
    parts = [f"错误:{errors}(上限{max_errors})"]
    if max_warnings is not None:
        parts.append(f"警告:{warnings}(上限{max_warnings})")
    return ok, "问题计数 " + ", ".join(parts) + (" [OK]" if ok else " [超限]")
