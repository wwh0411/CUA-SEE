"""
Task jupyterlab-python-kernel-001.

Instruction:
  A Python 3 kernel must be running in the lab.

State-based check:
  - at least one kernel exists whose name starts with "python"
  - that kernel's execution_state is one of {"idle", "busy", "starting"}
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

LIVE_STATES = {"idle", "busy", "starting"}


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    py_kernels = [k for k in h.kernels(post)
                  if (k.get("name") or "").lower().startswith("python")]
    if not py_kernels:
        return EvalResult.from_reasons([
            Reason(False, f"no python kernel running (kernels={h.kernels(post)})")])
    return EvalResult.from_reasons([
        Reason(True, f"python kernel running (name={py_kernels[0].get('name')!r})"),
        Reason(py_kernels[0].get("execution_state") in LIVE_STATES,
               f"kernel state is live "
               f"(state={py_kernels[0].get('execution_state')!r}, "
               f"allowed={sorted(LIVE_STATES)})"),
    ])
