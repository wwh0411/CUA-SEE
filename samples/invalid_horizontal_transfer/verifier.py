#!/usr/bin/env python3
import json
import sys
from pathlib import Path


state = json.loads(Path(sys.argv[1]).read_text())
passed = state.get("files", {}).get("quarterly-report-2026.pdf", {}).get("format") == "pdf"
print(json.dumps({"passed": passed, "checks": {"pdf_exists": passed}}, indent=2))
raise SystemExit(0 if passed else 1)

