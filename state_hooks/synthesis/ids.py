"""Task ID derivation — single source of truth.

Format: {software}-synth-{hint}-{hash6}
  - hint: first 3+ char word from source_file name or instruction, lowercase, max 12 chars
  - hash6: sha256(instruction)[:6]
"""
from __future__ import annotations

import hashlib
import re


def derive_task_id(software: str, instruction: str,
                   source_file: dict | None = None,
                   index: int = 0) -> str:
    h = hashlib.sha256(instruction.encode("utf-8")).hexdigest()[:6]
    hint = ""
    if source_file and isinstance(source_file, dict):
        name = source_file.get("name") or ""
        m = re.search(r"([A-Za-z][A-Za-z0-9]{2,})", name)
        if m:
            hint = m.group(1).lower()[:12]
    if not hint:
        words = re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", instruction)
        hint = words[0].lower()[:12] if words else "task"
    return f"{software}-synth-{hint}-{h}"
