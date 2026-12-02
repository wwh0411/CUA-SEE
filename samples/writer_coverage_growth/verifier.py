#!/usr/bin/env python3
import json
import sys
from pathlib import Path


def verify(state):
    paragraphs = state.get("paragraphs", [])
    footnotes = state.get("footnotes", [])
    checks = {
        "heading_text": any(row.get("text") == "Quarterly Review" and row.get("style") == "Heading 1" for row in paragraphs),
        "body_text": any("net retention" in row.get("text", "") for row in paragraphs),
        "footnote_text": any(row.get("anchor") == "net retention" and row.get("text") == "Source: internal Q4 dashboard." for row in footnotes),
    }
    return {"passed": all(checks.values()), "checks": checks}


result = verify(json.loads(Path(sys.argv[1]).read_text()))
print(json.dumps(result, indent=2))
raise SystemExit(0 if result["passed"] else 1)

