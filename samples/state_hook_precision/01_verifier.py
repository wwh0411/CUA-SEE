"""Synthetic Calc task: set B2=12.5, format it to two decimals, and set B3=2*B2.

This fixture demonstrates the state-hook interface. Its cells namespace is a
synthetic schema; it does not claim to be a live LibreOffice snapshot.
"""
from state_hooks.adapter.core.schema import Reason
from state_hooks.adapter.core.state_access import inner_state

TASK_ID = "synthetic-state-hook-precision"
TERMINAL_EVALUATOR = "state_hook"


def value(state):
    actual = inner_state(state).get("cells", {}).get("B2", {}).get("value")
    return Reason(actual == 12.5, f"B2 value: expected 12.5, got {actual!r}")


def precision(state):
    actual = inner_state(state).get("cells", {}).get("B2", {}).get("format")
    return Reason(actual == "0.00", f"B2 format: expected 0.00, got {actual!r}")


def formula(state):
    cell = inner_state(state).get("cells", {}).get("B3", {})
    ok = cell.get("formula") == "=2*B2" and cell.get("value") == 25
    return Reason(ok, f"B3: expected =2*B2 and 25, got {cell!r}")


CHECKPOINTS = [("value", value), ("precision", precision), ("formula", formula)]
