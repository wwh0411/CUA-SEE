from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text())


def read_object(path: str | Path) -> dict[str, Any]:
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def write_json(path: str | Path, value: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def normalize_round(value: str) -> str:
    match = re.fullmatch(r"e?([1-9]\d*)", str(value).strip().lower())
    if not match:
        raise ValueError(f"invalid target round: {value!r}")
    return f"e{int(match.group(1))}"


def source_round(value: str) -> str:
    target = normalize_round(value)
    return f"round{int(target[1:]) - 1}"


def evol_id(source_task_id: str, target_round: str) -> str:
    base = re.sub(r"-e\d+$", "", source_task_id)
    return f"{base}-{normalize_round(target_round)}"


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)

