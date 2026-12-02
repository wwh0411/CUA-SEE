#!/usr/bin/env python3
"""Summarize canonical action-family evidence from an OSWorld traj.json."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path


PATTERNS = {
    "click": re.compile(r"pyautogui\.(?:click|doubleClick|rightClick)\s*\("),
    "type": re.compile(r"pyautogui\.(?:write|typewrite)\s*\("),
    "shortcut": re.compile(r"pyautogui\.hotkey\s*\(|pyautogui\.keyDown\s*\(\s*['\"](?:ctrl|alt|shift|command|win)"),
    "drag": re.compile(r"pyautogui\.drag(?:To|Rel)\s*\(|pyautogui\.mouseDown\s*\("),
    "scroll": re.compile(r"pyautogui\.(?:scroll|hscroll|vscroll)\s*\("),
}
MENU_RE = re.compile(r"\b(menu|submenu|menu bar)\b", re.IGNORECASE)
DIALOG_RE = re.compile(r"\b(dialog|dialogue|modal|popup)\b", re.IGNORECASE)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("traj", type=Path, help="traj.json path")
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def load_steps(path: Path) -> list[dict]:
    data = json.loads(path.read_text())
    if isinstance(data, dict) and "0" in data:
        return data.get("0", {}).get("traj", [])
    if isinstance(data, dict):
        return data.get("traj", [])
    return []


def summarize(path: Path) -> dict:
    trace = []
    counts = Counter()
    for index, step in enumerate(load_steps(path), 1):
        action = step.get("action") or {}
        code = str(action.get("code") or "")
        text = " ".join(
            str(value or "")
            for value in (step.get("prediction"), action.get("prediction"), action.get("reasoning_content"))
        )
        families = []
        evidence = {}
        for family, pattern in PATTERNS.items():
            if pattern.search(code):
                families.append(family)
                evidence[family] = "primitive_code"
        if "click" in families and MENU_RE.search(text):
            families.append("menu_navigation")
            evidence["menu_navigation"] = "semantic_text"
        if ("click" in families or "type" in families) and DIALOG_RE.search(text):
            families.append("dialog_entry")
            evidence["dialog_entry"] = "semantic_text"
        families = list(dict.fromkeys(families))
        for family in families:
            counts[family] += 1
        if families:
            trace.append(
                {
                    "step": step.get("step", index),
                    "families": families,
                    "evidence": evidence,
                }
            )
    return {
        "schema_version": "diagnostic_action_observation.v1",
        "measurement_scope": "observed_trace",
        "observed_action_counts": dict(counts),
        "observed_action_trace": trace,
        "evidence_quality": {
            "primitive_actions": "high",
            "menu_and_dialog_context": "low",
        },
        "family_outcomes": {},
        "outcome_note": "Counts establish observed action exposure. Populate family_outcomes only when checkpoints or trace evidence localize success or failure.",
    }


def main() -> None:
    args = parse_args()
    result = summarize(args.traj)
    text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
