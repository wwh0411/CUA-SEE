"""
Task chromium-specific-tab-open-001.

Instruction:
  Open the Wikipedia article on "Operating system" in any tab.

State-based check:
  - some tab's URL is on host `en.wikipedia.org` and path contains
    "Operating_system"
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    tab = h.find_tab(post, host="en.wikipedia.org",
                     url_substring="Operating_system")
    if tab is None:
        return EvalResult.from_reasons([
            Reason(False, "no tab on en.wikipedia.org matching 'Operating_system'")])
    return EvalResult.from_reasons([
        Reason(True, f"matching tab found (url={tab.get('url')!r}, title={tab.get('title')!r})"),
    ])
