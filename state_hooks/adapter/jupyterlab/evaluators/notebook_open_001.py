"""
Task jupyterlab-notebook-open-001.

Instruction:
  Open the notebook `analysis.ipynb` in JupyterLab so that a kernel is
  attached to it.

State-based check:
  - a session exists whose path basename matches `analysis.ipynb`
  - that session has a non-null `kernel_id`
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

TARGET = "analysis.ipynb"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    sess = h.find_session(post, path_basename=TARGET)
    if sess is None:
        return EvalResult.from_reasons([
            Reason(False, f"no JupyterLab session with notebook {TARGET!r}")])
    return EvalResult.from_reasons([
        Reason(True, f"session present (id={sess.get('id')}, path={sess.get('path')!r})"),
        h.assert_eq(sess.get("type"), "notebook", "session.type"),
        Reason(sess.get("kernel_id") is not None,
               f"kernel attached (kernel_id={sess.get('kernel_id')!r})"),
    ])
