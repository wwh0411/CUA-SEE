"""
State-access helpers shared by all adapter `_base.py` modules.

Problem this solves: `CanonicalState` is a dataclass — `state.meta.modified` —
but every adapter's `state_catalog.md` documents fields as dot paths like
`meta.modified`. LLMs synthesizing verifiers naturally write `state["meta"]
["modified"]` from those paths, which crashes on a dataclass.

Resolution: every `_base.py` helper that takes `state` runs it through
`inner_state(state)` / `meta_get(state, field)` first, which transparently
handle both the dataclass and its `to_dict()` serialization.

The synthesis pipeline always passes the **dict form** to LLM-generated
checkpoints (see `state_hooks/synthesis/validators._run_checkpoint`), while
human-written evaluators continue to receive the dataclass directly.
Both work.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any


def inner_state(s: Any) -> dict:
    """Return the inner state namespace dict (the one with keys like
    "document", "ui", "playback", etc.) regardless of input type.

    Accepts:
      - CanonicalState dataclass → returns `s.state`
      - full canonical dict (from `to_dict()`) → returns `s["state"]`
      - already-inner dict (no `state` key) → returns as-is
    """
    if isinstance(s, dict):
        v = s.get("state")
        if isinstance(v, dict):
            return v
        return s
    return getattr(s, "state", {}) or {}


def meta_get(s: Any, field: str, default=None):
    """Read `meta.<field>` regardless of input type.

    Examples:
        meta_get(state, "modified")  -> bool/None
        meta_get(state, "filename")  -> str/None
    """
    if isinstance(s, dict):
        return (s.get("meta") or {}).get(field, default)
    m = getattr(s, "meta", None)
    if m is None:
        return default
    if isinstance(m, dict):
        return m.get(field, default)
    return getattr(m, field, default)


def raw_data(s: Any) -> str | bytes | None:
    """Return the raw blob (e.g. drawio's mxfile XML), or None if not present."""
    if isinstance(s, dict):
        return (s.get("raw") or {}).get("data") if s.get("raw") else None
    raw = getattr(s, "raw", None)
    if raw is None:
        return None
    if isinstance(raw, dict):
        return raw.get("data")
    return getattr(raw, "data", None)


def to_plain_dict(s: Any) -> dict:
    """Idempotent serialization: dataclass → dict, dict → dict."""
    if isinstance(s, dict):
        return s
    if hasattr(s, "to_dict"):
        return s.to_dict()
    return asdict(s)
