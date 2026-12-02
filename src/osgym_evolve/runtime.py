"""Minimal Codex JSONL runtime used by the evolution pipeline."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


BENIGN_ERRORS = (
    "is deprecated",
    "fallback metadata",
    "reconnecting",
    "falling back from websockets",
    "stream disconnected before completion",
)


@dataclass
class CodexRun:
    returncode: int = -1
    timed_out: bool = False
    completed: bool = False
    errors: list[str] = field(default_factory=list)
    tool_counts: dict[str, int] = field(default_factory=dict)
    turns: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    duration_ms: int = 0
    last_agent_message: str = ""

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def failed(self) -> bool:
        real = [error for error in self.errors if not any(x in error.casefold() for x in BENIGN_ERRORS)]
        return self.returncode != 0 or self.timed_out or not self.completed or bool(real)

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["total_tokens"] = self.total_tokens
        value["failed"] = self.failed
        return value

    def feed(self, line: str) -> None:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return
        kind = event.get("type")
        if kind == "turn.started":
            self.turns += 1
        elif kind == "turn.completed":
            self.completed = True
            usage = event.get("usage") or {}
            self.input_tokens += int(usage.get("input_tokens") or 0)
            self.cached_input_tokens += int(usage.get("cached_input_tokens") or 0)
            self.output_tokens += int(usage.get("output_tokens") or 0)
            self.reasoning_tokens += int(usage.get("reasoning_output_tokens") or 0)
        elif kind == "turn.failed":
            self.errors.append(str(event.get("error") or "turn failed"))
        elif kind in {"error", "item.completed"}:
            item = event.get("item") if kind == "item.completed" else event
            item = item if isinstance(item, dict) else {}
            item_type = str(item.get("type") or "")
            if item_type == "agent_message":
                self.last_agent_message = str(item.get("text") or item.get("message") or "")
            elif item_type in {"command_execution", "mcp_tool_call", "web_search", "file_change"}:
                self.tool_counts[item_type] = self.tool_counts.get(item_type, 0) + 1
            elif kind == "error" or item_type == "error":
                self.errors.append(str(item.get("message") or item.get("error") or item))


def preflight(codex_bin: str | None = None) -> str:
    executable = codex_bin or shutil.which("codex")
    if not executable:
        raise RuntimeError("codex executable not found")
    result = subprocess.run(
        [executable, "login", "status"], capture_output=True, text=True, timeout=30
    )
    status = "\n".join(value.strip() for value in (result.stdout, result.stderr) if value.strip())
    if result.returncode != 0:
        raise RuntimeError(f"Codex authentication unavailable: {status or result.returncode}")
    return status or "Codex authentication available"


def run_codex(
    *,
    prompt: str,
    workdir: str | Path,
    log_path: str | Path,
    last_message_path: str | Path,
    model: str,
    codex_bin: str | None = None,
    timeout: int = 2700,
) -> CodexRun:
    executable = codex_bin or shutil.which("codex") or "codex"
    workdir = Path(workdir).resolve()
    log_path = Path(log_path)
    last_message_path = Path(last_message_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    result = CodexRun()
    command = [
        executable,
        "exec",
        "--json",
        "--skip-git-repo-check",
        "--ephemeral",
        "--dangerously-bypass-approvals-and-sandbox",
        "--output-last-message",
        str(last_message_path),
        "-m",
        model,
        "-C",
        str(workdir),
        prompt,
    ]
    started = time.time()
    with log_path.open("w", buffering=1) as log:
        log.write(f"=== started: {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        log.write(f"--- prompt ---\n{prompt}\n--- end prompt ---\n")
        process = subprocess.Popen(
            command,
            cwd=workdir,
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
        )

        def kill() -> None:
            result.timed_out = True
            process.kill()

        timer = threading.Timer(timeout, kill) if timeout > 0 else None
        if timer:
            timer.start()
        try:
            assert process.stdout is not None
            for line in process.stdout:
                log.write(line)
                result.feed(line)
            result.returncode = process.wait()
        finally:
            if timer:
                timer.cancel()
        result.duration_ms = int((time.time() - started) * 1000)
        log.write(f"=== exit_code: {result.returncode}; duration_ms: {result.duration_ms} ===\n")
    return result
