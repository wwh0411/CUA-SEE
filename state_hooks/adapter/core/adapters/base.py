"""Adapter base class."""

from __future__ import annotations

from typing import ClassVar, Protocol, runtime_checkable

from ..schema import CanonicalState


@runtime_checkable
class Adapter(Protocol):
    software: ClassVar[str]

    def connect(self) -> None: ...
    def is_alive(self) -> bool: ...
    def snapshot(self) -> CanonicalState: ...
    def close(self) -> None: ...


class AdapterError(RuntimeError):
    pass
