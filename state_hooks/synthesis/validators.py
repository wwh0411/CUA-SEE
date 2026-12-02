"""
Programmatic validators for synthesized verifier code.

Channel A — STATIC:
  - Verifier module parses and imports.
  - Exports a `CHECKPOINTS` list of (name, callable) pairs.
  - Each callable returns a `Reason` when called against a non-trivial state.

Channel B — ISOLATION MATRIX:
  - Given the PASS state and N FAIL states (one per checkpoint, expected to
    violate exactly that one), build a matrix:
        matrix[fixture, checkpoint] = bool   (True = checkpoint passed)
    Expected pattern:
        PASS row:        all True
        FAIL_<cp_k> row: only cp_k is False; all others True
  - Any deviation is reported with which cell broke and how.

No LLM judging. All checks are boolean / set / counting operations.
"""

from __future__ import annotations

import importlib.util
import inspect
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..adapter.core.schema import CanonicalState, Reason


# ── channel A: static ────────────────────────────────────────────────────────

@dataclass
class StaticReport:
    ok: bool
    issues: list[str] = field(default_factory=list)
    checkpoint_names: list[str] = field(default_factory=list)
    module: Any = None


def channel_a_static(module_path: Path, *, module_name: str = "synth_verifier") -> StaticReport:
    issues: list[str] = []

    if not module_path.exists():
        return StaticReport(False, [f"file missing: {module_path}"])

    # syntax check (independent of import) — gives a better error than import does
    src = module_path.read_text(encoding="utf-8")
    try:
        compile(src, str(module_path), "exec")
    except SyntaxError as e:
        return StaticReport(False, [f"SyntaxError: {e}"])

    # import
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    if spec is None or spec.loader is None:
        return StaticReport(False, ["could not build import spec"])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception as e:
        return StaticReport(False, [f"import failed: {type(e).__name__}: {e}",
                                    traceback.format_exc(limit=2)])

    # required exports
    cps = getattr(mod, "CHECKPOINTS", None)
    if not isinstance(cps, list) or not cps:
        issues.append("module must define non-empty list CHECKPOINTS")
        return StaticReport(False, issues, module=mod)

    names: list[str] = []
    for i, entry in enumerate(cps):
        if not (isinstance(entry, tuple) and len(entry) == 2):
            issues.append(f"CHECKPOINTS[{i}] is not a (name, callable) tuple: {entry!r}")
            continue
        name, fn = entry
        if not isinstance(name, str) or not name:
            issues.append(f"CHECKPOINTS[{i}].name is not a non-empty string: {name!r}")
            continue
        if not callable(fn):
            issues.append(f"CHECKPOINTS[{i}].fn is not callable")
            continue
        sig = inspect.signature(fn)
        if len(sig.parameters) != 1:
            issues.append(f"CHECKPOINTS[{i}] {name!r} must take exactly one arg (state), got {sig}")
            continue
        names.append(name)

    if len(set(names)) != len(names):
        dups = [n for n in names if names.count(n) > 1]
        issues.append(f"duplicate checkpoint names: {sorted(set(dups))}")

    return StaticReport(ok=(len(issues) == 0), issues=issues,
                        checkpoint_names=names, module=mod)


# ── channel B: isolation matrix ──────────────────────────────────────────────

@dataclass
class IsolationReport:
    ok: bool
    matrix: dict[str, dict[str, bool | str]] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)


def _run_checkpoint(fn, state) -> tuple[bool, str]:
    """Returns (passed, message). Wraps exceptions as message='ERROR: ...'.

    Passes the INNER state dict to the checkpoint function so catalog-style
    paths like `editors.active_file` work without extra nesting.
    """
    if hasattr(state, "state") and isinstance(getattr(state, "state"), dict):
        # CanonicalState object: use inner .state dict directly
        state_arg = state.state
    elif isinstance(state, dict) and "state" in state and "software" in state:
        # Outer serialized CanonicalState dict: unwrap inner 'state'
        state_arg = state.get("state") or state
    else:
        state_arg = state
    try:
        r = fn(state_arg)
    except Exception as e:
        return False, f"ERROR: {type(e).__name__}: {e}"
    if isinstance(r, Reason):
        return bool(r.passed), r.message
    return False, f"checkpoint returned non-Reason: {type(r).__name__}"


def channel_b_isolation(checkpoints: list[tuple[str, Any]],
                        fixtures: dict[str, CanonicalState]) -> IsolationReport:
    """
    fixtures keys MUST be 'PASS' and 'FAIL_<cp_name>' for each checkpoint name.
    Any fixture key not matching that pattern is included in the matrix but not
    used for diagonal checking.
    """
    cp_names = [n for n, _ in checkpoints]
    matrix: dict[str, dict[str, bool | str]] = {}

    for fixture_name, state in fixtures.items():
        row: dict[str, bool | str] = {}
        for cp_name, fn in checkpoints:
            passed, msg = _run_checkpoint(fn, state)
            # Store True on pass; store the full message on failure so the
            # revision LLM sees the actual Reason.message ("missing 'X' cell",
            # "expected '#FF0000', got '#FF6B6B'", "ERROR: ...") instead of a
            # bare False that carries no diagnostic information.
            row[cp_name] = True if passed else msg
        matrix[fixture_name] = row

    issues: list[str] = []

    pass_row = matrix.get("PASS")
    if pass_row is None:
        issues.append("missing PASS fixture in matrix")
    else:
        for cp_name in cp_names:
            v = pass_row.get(cp_name)
            if v is not True:
                issues.append(f"PASS fixture: checkpoint {cp_name!r} expected pass, got {v!r}")

    # PRE fixture: checkpoints that pass before the task is done are trivially true.
    # Only flag when >= 2 checkpoints pass on PRE (a single pass usually means a
    # legitimately pre-existing state, not a hardcoded-True pattern).
    pre_row = matrix.get("PRE")
    if pre_row is not None and pass_row is not None:
        pre_pass_names = [
            cp for cp in cp_names
            if pre_row.get(cp) is True and pass_row.get(cp) is True
        ]
        if len(pre_pass_names) >= 2:
            for cp_name in pre_pass_names:
                issues.append(
                    f"PRE fixture: checkpoint {cp_name!r} passes before task completes"
                    " — may be trivially true"
                )

    for cp_name in cp_names:
        key = f"FAIL_{cp_name}"
        row = matrix.get(key)
        if row is None:
            issues.append(f"missing fixture {key}")
            continue
        for other in cp_names:
            v = row.get(other)
            expected_pass = (other != cp_name)
            actual_pass = (v is True)
            if expected_pass != actual_pass:
                issues.append(
                    f"{key}: checkpoint {other!r} expected "
                    f"{'pass' if expected_pass else 'fail'}, got {v!r}"
                )

    return IsolationReport(ok=(len(issues) == 0), matrix=matrix, issues=issues)


# ── per-checkpoint failure diagnosis ─────────────────────────────────────────

import re as _re
from typing import Callable

# Patterns to classify failure messages into diagnostic categories
_MISSING_CELL_RE  = _re.compile(r"missing '([^']+)' (cell|node|diamond|edge)", _re.I)
_EXPECTED_GOT_RE  = _re.compile(r"expected (.+?), got (.+?)$", _re.I)
_NO_ACTIVE_PAGE   = _re.compile(r"no active page", _re.I)
_ERROR_RE         = _re.compile(r"^ERROR:", _re.I)


def _strip_html_val(text: str) -> str:
    s = _re.sub(r"<[^>]+>", "", text)
    return s.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").strip()


def _drawio_label_search(pass_state: "CanonicalState", searched: str) -> list[dict]:
    """Default state searcher for drawio: scan document.pages[*].cells by label."""
    searched_lower = searched.lower()
    try:
        state_dict = pass_state.to_dict() if hasattr(pass_state, "to_dict") else pass_state
        pages = (state_dict.get("state") or {}).get("document", {}).get("pages", [])
    except Exception:
        return []
    candidates = []
    for page in pages:
        for cell in page.get("cells", []):
            raw = cell.get("value") or ""
            stripped = _strip_html_val(raw).lower()
            if not stripped:
                continue
            if stripped == searched_lower or searched_lower in stripped:
                candidates.append(cell)
    candidates.sort(
        key=lambda c: 0 if _strip_html_val(c.get("value", "")).lower() == searched_lower else 1
    )
    return candidates


def diagnose_pass_failures(
    pass_row: dict[str, str | bool],
    pass_state: "CanonicalState | None",
    *,
    state_searcher: "Callable[[CanonicalState, str], list[dict]] | None" = _drawio_label_search,
) -> dict[str, str]:
    """Return a {cp_name: diagnosis_text} dict for every CP that failed on PASS.

    Failure types detected from the Reason message:
      - "missing 'X' cell/node/...": cell-not-found — calls *state_searcher* to
        find similar labels in the canonical state and show them as hints.
      - "expected A, got B": value mismatch — message is already specific enough.
      - "ERROR: ...": runtime exception.
      - "no active page": page access error (drawio-specific).
      - Other: generic logic failure.

    *state_searcher* is a callable(pass_state, searched_label) → list[dict] that
    looks up similar entries in the canonical state. Pass None to skip the search
    (appropriate when the state is flat / has no label-indexed elements, e.g.
    SMPlayer). New software can provide their own searcher function.
    """
    result: dict[str, str] = {}

    for cp_name, v in pass_row.items():
        if v is True:
            continue
        msg = v if isinstance(v, str) else "(no message)"
        lines = [f"failure message: {msg!r}"]

        if _ERROR_RE.match(msg):
            lines.append("type: runtime exception — fix the code causing this error")

        elif _NO_ACTIVE_PAGE.search(msg):
            lines.append("type: page access — check active_page() usage")

        elif _MISSING_CELL_RE.search(msg):
            m = _MISSING_CELL_RE.search(msg)
            searched = m.group(1)
            lines.append(f"type: cell-not-found — searched for label={searched!r}")
            if pass_state is not None and state_searcher is not None:
                candidates = state_searcher(pass_state, searched)
                if candidates:
                    lines.append("  closest matches in canonical state:")
                    for c in candidates[:4]:
                        raw = c.get("value", "")
                        stripped = _strip_html_val(raw)
                        style = c.get("style") or {}
                        style_bits = ", ".join(
                            f"{k}={sv!r}" for k, sv in list(style.items())[:4]
                        )
                        lines.append(f"    id={c['id']!r}  raw_value={raw[:80]!r}")
                        lines.append(f"    stripped={stripped!r}  style: {style_bits}")
                else:
                    lines.append("  no similar labels found in canonical state")
            elif state_searcher is None:
                lines.append("  (state search not available for this software)")

        elif _EXPECTED_GOT_RE.search(msg):
            lines.append("type: value mismatch — update the expected value in the checkpoint")

        else:
            lines.append("type: logic failure — review the checkpoint against canonical state")

        result[cp_name] = "\n".join(lines)

    return result


# ── overall score ─────────────────────────────────────────────────────────────

@dataclass
class QualityScore:
    static_ok: bool
    isolation_ok: bool
    # granular subscores
    pass_cp_score: float   # fraction of CPs that pass on the PASS fixture  [0, 1]
    isolation_score: float # fraction of FAIL fixtures with correct isolation [0, 1]
    score: float           # weighted total [0, 1]

    @staticmethod
    def from_reports(static_r: StaticReport, isolation_r: IsolationReport | None) -> "QualityScore":
        # Syntax / import error → nothing works
        if not static_r.ok:
            return QualityScore(static_ok=False, isolation_ok=False,
                                pass_cp_score=0.0, isolation_score=0.0, score=0.0)

        cp_names = static_r.checkpoint_names
        n = len(cp_names)

        # ── PASS fixture: per-CP pass rate (primary signal) ───────────────────
        # A CP that passes on PASS *and* PRE is "trivially true" — it cannot
        # distinguish the pre-task state from the post-task state.  Such CPs
        # contribute negatively (TRIVIAL_PENALTY per CP) so a verifier full of
        # trivially-true CPs never outscores one with genuinely discriminating CPs.
        TRIVIAL_PENALTY = 0.3   # each trivially-true CP costs 0.3 of a credit
        if isolation_r and n > 0:
            pass_row = isolation_r.matrix.get("PASS", {})
            pre_row  = isolation_r.matrix.get("PRE",  {})
            discriminating   = sum(1 for cp in cp_names
                                   if pass_row.get(cp) is True
                                   and pre_row.get(cp) is not True)
            trivially_true   = sum(1 for cp in cp_names
                                   if pass_row.get(cp) is True
                                   and pre_row.get(cp) is True)
            pass_cp_score = max(0.0,
                                (discriminating - TRIVIAL_PENALTY * trivially_true) / n)
        else:
            # No isolation run (offline / no drawio) — can't measure per-CP;
            # give full credit if static structure passed.
            pass_cp_score = 1.0

        # ── FAIL fixtures: isolation correctness (secondary signal) ──────────
        if isolation_r and n > 0:
            correct = 0
            for cp_name in cp_names:
                key = f"FAIL_{cp_name}"
                row = isolation_r.matrix.get(key)
                if row is None:
                    continue
                target_fails  = row.get(cp_name) is not True   # False or ERROR
                others_pass   = all(row.get(other) is True
                                    for other in cp_names if other != cp_name)
                if target_fails and others_pass:
                    correct += 1
            isolation_score = correct / n
        else:
            isolation_score = 0.0

        # If FAIL fixtures were generated (LLM mode): weighted score.
        # If no FAIL fixtures exist (live mode): score IS pass rate — no 0.75 penalty
        # since there's no isolation component to weigh against.
        has_fail_fixtures = isolation_r and any(
            k.startswith("FAIL_") for k in isolation_r.matrix
        )
        if has_fail_fixtures:
            score = 0.75 * pass_cp_score + 0.25 * isolation_score
        else:
            score = pass_cp_score

        return QualityScore(
            static_ok=static_r.ok,
            isolation_ok=bool(isolation_r and isolation_r.ok),
            pass_cp_score=pass_cp_score,
            isolation_score=isolation_score,
            score=score,
        )
