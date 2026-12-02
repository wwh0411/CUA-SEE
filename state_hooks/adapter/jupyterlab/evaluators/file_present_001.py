"""
Task jupyterlab-file-present-001.

Instruction:
  Ensure that `data.csv` is in the JupyterLab root working directory
  (the directory the server was started from).

State-based check:
  - state.contents.entries has an entry whose name == "data.csv"
  - its type is "file"
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

TARGET = "data.csv"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    f = h.find_content(post, name=TARGET)
    if f is None:
        return EvalResult.from_reasons([
            Reason(False, f"no file named {TARGET!r} in root listing")])
    return EvalResult.from_reasons([
        Reason(True, f"file present (path={f.get('path')!r})"),
        h.assert_eq(f.get("type"), "file", "contents.type"),
    ])
