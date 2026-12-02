"""Abstract base for software-specific synthesis pipelines."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass
class PipelineResult:
    task_id: str
    output_dir: Path
    static_ok: bool
    isolation_ok: bool
    quality_score: float
    summary_path: Path
    error: str | None = None


class BaseSynthPipeline(ABC):
    """Minimal interface every software pipeline must implement.

    Constructor receives the same kwargs that pipeline.run_pipeline() accepts.
    Unknown kwargs are silently absorbed via **_extra so callers don't need to
    filter before passing through.
    """

    def __init__(
        self,
        task_id: str,
        task_instruction: str,
        output_dir: Path,
        *,
        log: Callable[[str], None] = print,
        **_extra,
    ):
        self.task_id = task_id
        self.task_instruction = task_instruction
        self.output_dir = Path(output_dir)
        self.log = log
        self.extra = _extra

    @abstractmethod
    def run(self) -> "PipelineResult":
        ...
