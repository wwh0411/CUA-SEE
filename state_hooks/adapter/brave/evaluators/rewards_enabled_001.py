"""
Task brave-rewards-enabled-001.

Instruction:
  Enable Brave Rewards in the Brave browser.

State-based check:
  - brave.rewards.enabled == True

Note: This evaluator requires the adapter to be attached to a privileged
WebUI page (chrome://newtab/ or chrome://rewards-panel*) for the Rewards
API to be accessible.  On a regular https:// page the value will be null,
which the evaluator correctly reports as FAIL.
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    enabled = h.rewards_enabled(post)
    return h.result(
        h.assert_eq(enabled, True, "brave.rewards.enabled"),
    )
