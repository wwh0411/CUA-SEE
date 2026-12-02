"""Validate a source verifier and one isolated negative JSON per checkpoint."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from state_hooks.synthesis.validators import channel_a_static


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    report = channel_a_static(args.directory / "01_verifier.py")
    if not report.ok:
        print(json.dumps({"passed": False, "errors": report.issues}, indent=2))
        return 1
    checkpoints = report.module.CHECKPOINTS
    matrix = {}
    passed = True
    for label in ["pass"] + ["fail_" + name for name, _ in checkpoints]:
        state = json.loads((args.directory / (label + ".json")).read_text())
        row = {}
        for name, checkpoint in checkpoints:
            reason = checkpoint(state)
            from state_hooks.adapter.core.schema import Reason
            if not isinstance(reason, Reason):
                raise TypeError(f"{name} must return Reason")
            row[name] = bool(reason)
            expected = label != "fail_" + name
            passed = passed and row[name] == expected
        matrix[label] = row
    print(json.dumps({"passed": passed, "matrix": matrix}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
