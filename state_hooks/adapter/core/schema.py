"""
Canonical state schema shared by all adapters.

A snapshot has three substantive sections plus an escape hatch:

- meta       : information about the running app and the open document
- raw        : the app's own canonical serialization, if it has one (str/bytes)
- state      : structured namespaced view, adapter decides namespaces
- extra      : adapter-defined free-form blob

Evaluators are expected to read `state` (and occasionally `raw`) and never
to know which transport produced the snapshot.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class Meta:
    software: str
    app_version: str | None = None
    window_title: str | None = None
    filename: str | None = None
    modified: bool | None = None


@dataclass
class Raw:
    format: str
    data: str | bytes


@dataclass
class CanonicalState:
    schema_version: int
    software: str
    captured_at: float
    meta: Meta
    state: dict[str, Any]
    raw: Raw | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def new(software: str, *, meta: Meta, state: dict, raw: Raw | None = None,
            extra: dict | None = None) -> "CanonicalState":
        return CanonicalState(
            schema_version=1,
            software=software,
            captured_at=time.time(),
            meta=meta,
            state=state,
            raw=raw,
            extra=extra or {},
        )

    def to_dict(self, *, include_raw: bool = True) -> dict:
        d = asdict(self)
        if not include_raw:
            d["raw"] = None
        return d

    def to_json(self, *, include_raw: bool = True, indent: int | None = None) -> str:
        def _default(o):
            if isinstance(o, bytes):
                return {"__bytes_b64__": True, "data": o.hex()}
            raise TypeError(f"Not JSON-serializable: {type(o)}")
        return json.dumps(self.to_dict(include_raw=include_raw),
                          indent=indent, ensure_ascii=False, default=_default)


@dataclass
class Reason:
    passed: bool
    message: str

    def __bool__(self) -> bool:
        return self.passed


@dataclass
class EvalResult:
    passed: bool
    reasons: list[Reason] = field(default_factory=list)
    score: float | None = None

    @staticmethod
    def from_reasons(reasons: list[Reason]) -> "EvalResult":
        ok = all(r.passed for r in reasons)
        return EvalResult(passed=ok, reasons=list(reasons), score=1.0 if ok else 0.0)

    def summary(self) -> str:
        head = "PASS" if self.passed else "FAIL"
        body = "\n".join(f"  [{'+' if r.passed else '-'}] {r.message}" for r in self.reasons)
        return f"{head}\n{body}" if body else head
