"""
Task chromium-active-tab-url-001.

Instruction:
  In the browser, navigate to the GitHub homepage so the active tab's URL
  is on host `github.com` and the page title contains "GitHub".

State-based check:
  - active.url's host == github.com
  - active.title contains "GitHub"
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    a = h.active(post)
    title = a.get("title") or ""
    return EvalResult.from_reasons([
        h.assert_host(a.get("url"), "github.com", "active.url"),
        Reason("GitHub" in title, f"active.title contains 'GitHub' (got={title!r})"),
    ])
