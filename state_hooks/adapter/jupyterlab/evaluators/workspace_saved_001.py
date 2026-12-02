"""
Task jupyterlab-workspace-saved-001.

Instruction:
  Save the current JupyterLab layout to a workspace named
  "my_project_layout".

State-based check:
  - state.workspaces contains a key "my_project_layout"
  - that workspace has either a `data` or `metadata` dict (the two shapes the
    server has used across JupyterLab 3.x/4.x)
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

WS_NAME = "my_project_layout"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    ws = h.workspaces(post).get(WS_NAME)
    if ws is None:
        return EvalResult.from_reasons([
            Reason(False, f"workspace {WS_NAME!r} not present; "
                          f"known={sorted(h.workspaces(post))}")])
    has_payload = isinstance(ws, dict) and (
        isinstance(ws.get("data"), dict) or isinstance(ws.get("metadata"), dict))
    return EvalResult.from_reasons([
        Reason(True, f"workspace {WS_NAME!r} present"),
        Reason(has_payload, "workspace carries `data` or `metadata` payload"),
    ])
