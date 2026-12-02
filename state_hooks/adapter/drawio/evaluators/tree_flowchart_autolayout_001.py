"""
Task drawio-tree-flowchart-autolayout-001.

Instruction (paraphrased):
  Create six rectangle nodes labeled (系统启动, 初始化配置, 加载用户数据,
  检查数据库连接, 读取配置文件, 验证用户权限), connect with directed edges
  per the spec, then apply tree autolayout. Save.

State-based check:
  - All six required labels are present as vertex cells.
  - All five required directed edges exist (matching source/target labels).
  - Layout looks "auto-laid-out": cells have varied y-coordinates (i.e. the
    tree was actually expanded vertically, not left at the default stack).
  - File saved.

Caveat: We cannot tell from state whether the user clicked "Arrange > Layout"
versus manually positioning each node. The varied-y heuristic is a proxy:
applying autolayout on a tree of 6 nodes places them on multiple y-tiers.
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


REQUIRED_LABELS = ["系统启动", "初始化配置", "加载用户数据",
                   "检查数据库连接", "读取配置文件", "验证用户权限"]

REQUIRED_EDGES = [
    ("系统启动", "初始化配置"),
    ("系统启动", "加载用户数据"),
    ("初始化配置", "检查数据库连接"),
    ("初始化配置", "读取配置文件"),
    ("加载用户数据", "验证用户权限"),
]


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    page = h.active_page(post)
    if page is None:
        return EvalResult.from_reasons([Reason(False, "no pages")])

    cells = page.get("cells") or []
    by_id = {c["id"]: c for c in cells}
    label_to_id: dict[str, str] = {}
    for c in cells:
        if c.get("vertex") and c.get("value") in REQUIRED_LABELS:
            label_to_id.setdefault(c["value"], c["id"])

    label_reasons = [
        Reason(lbl in label_to_id, f"vertex {lbl!r} present")
        for lbl in REQUIRED_LABELS
    ]

    edge_reasons = []
    for src_label, dst_label in REQUIRED_EDGES:
        src_id = label_to_id.get(src_label)
        dst_id = label_to_id.get(dst_label)
        if src_id is None or dst_id is None:
            edge_reasons.append(Reason(False,
                f"edge {src_label}→{dst_label}: source or target vertex missing"))
            continue
        match = any(
            c.get("edge") and c.get("source") == src_id and c.get("target") == dst_id
            for c in cells
        )
        edge_reasons.append(Reason(match, f"edge {src_label}→{dst_label}"))

    # Layout heuristic: the 6 target vertices should occupy ≥3 distinct y-bands
    # (≤ a single-row stack would mean autolayout was not applied).
    ys = []
    for lbl in REQUIRED_LABELS:
        if lbl in label_to_id:
            g = (by_id[label_to_id[lbl]].get("geometry") or {})
            if g.get("y") is not None:
                ys.append(g["y"])
    distinct_y_bands = len({int(y // 20) for y in ys})
    layout_reason = Reason(distinct_y_bands >= 3,
        f"vertices span ≥3 y-bands (got {distinct_y_bands}): autolayout applied")

    save_reason = Reason(post.meta.modified is False,
        f"file saved (modified={post.meta.modified})")

    return EvalResult.from_reasons(label_reasons + edge_reasons + [layout_reason, save_reason])
