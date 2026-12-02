#!/usr/bin/env python3
import json
import sys
from pathlib import Path


def verify(state):
    cells = state.get("cells", {})
    expected = {"B2": 1234.50, "B3": 1450.25, "B4": 1675.75, "B5": 1800.00}
    checks = {
        "monthly_values": all(cells.get(cell, {}).get("value") == value for cell, value in expected.items()),
        "two_decimal_format": all(cells.get(cell, {}).get("format") == "0.00" for cell in expected),
        "total_formula": cells.get("B6", {}).get("formula") == "=SUM(B2:B5)" and cells.get("B6", {}).get("value") == 6160.50,
        "average_formula": cells.get("B7", {}).get("formula") == "=AVERAGE(B2:B5)" and cells.get("B7", {}).get("value") == 1540.125,
    }
    return {"passed": all(checks.values()), "checks": checks}


result = verify(json.loads(Path(sys.argv[1]).read_text()))
print(json.dumps(result, indent=2))
raise SystemExit(0 if result["passed"] else 1)

