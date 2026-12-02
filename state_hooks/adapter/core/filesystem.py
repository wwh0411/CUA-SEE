"""
Filesystem probe for canonical state snapshots.

Provides a reusable function that any adapter can call to add a
"filesystem" namespace to its state dict. The probe checks a list of
paths and returns existence, size, and mtime for each.

Path remapping (synthesis mode):
    On macOS during synthesis, Ubuntu paths like /home/user/Desktop/out.mp3
    don't exist. Set SYNTH_FS_ROOT to a local directory (e.g. <project>/tmp)
    and the probe will check <SYNTH_FS_ROOT>/Desktop/out.mp3 instead, while
    still reporting the original /home/user/Desktop/out.mp3 in the state dict.

    export SYNTH_FS_ROOT=/path/to/project

    When unset (default), paths are probed as-is (for Ubuntu / production).
"""

from __future__ import annotations

import os
import platform
import re
from pathlib import Path
from typing import Any

_ABS_PATH_RE = re.compile(r'(/(?:home|tmp|root|var|usr|opt|etc)/\S*)')


def _get_fs_root() -> str | None:
    """Return the local filesystem root for path remapping, or None."""
    explicit = os.environ.get("SYNTH_FS_ROOT", "").strip()
    if explicit:
        return explicit
    if platform.system() == "Darwin":
        here = Path(__file__).resolve()
        project_root = here.parents[3]
        return str(project_root / "tmp")
    return None


def remap_path(canonical: str) -> str:
    """Map an absolute path to its local equivalent under SYNTH_FS_ROOT.

    Preserves the full path structure:
        /home/user/Desktop/a.txt   → <root>/home/user/Desktop/a.txt
        /home/bob/doc/b.pdf        → <root>/home/bob/doc/b.pdf
        /tmp/scratch/c.txt         → <root>/tmp/scratch/c.txt

    Idempotent: a path that is already under fs_root is returned unchanged, so
    remap_path(remap_path(x)) == remap_path(x). Without this guard, feeding an
    already-remapped (or any /tmp/...) path back in nests a second copy of the
    root — e.g. <root>=<project>/tmp turns /tmp/home/user/x into
    <project>/tmp/tmp/home/user/x — which then leaks junk dir trees into the repo.

    Returns the original path unchanged if no remapping is active.
    """
    fs_root = _get_fs_root()
    if not fs_root:
        return canonical
    if not canonical.startswith("/"):
        return canonical
    # Already under fs_root → don't remap again (idempotency / anti double-nest).
    root_norm = os.path.normpath(fs_root)
    cand_norm = os.path.normpath(canonical)
    if cand_norm == root_norm or cand_norm.startswith(root_norm + os.sep):
        return canonical
    return str(Path(fs_root) / canonical.lstrip("/"))


_TEXT_EXTENSIONS = frozenset({
    ".py", ".txt", ".md", ".json", ".xml", ".html", ".css", ".js",
    ".ts", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".csv",
    ".sh", ".bash", ".zsh", ".bat", ".ps1", ".rb", ".pl", ".lua",
    ".c", ".h", ".cpp", ".hpp", ".java", ".rs", ".go", ".swift",
    ".r", ".sql", ".log", ".env", ".gitignore", ".properties",
    ".code-workspace",
})

_CONTENT_MAX_SIZE = 50_000


def probe_filesystem(
    paths: list[str],
    *,
    check_non_empty: bool = True,
    include_content: bool = False,
) -> dict[str, Any]:
    """Probe a list of filesystem paths and return structured state.

    Paths are remapped via SYNTH_FS_ROOT if set (macOS synthesis mode).
    The returned "path" field always contains the ORIGINAL canonical path
    so verifier code doesn't need to know about remapping.

    When include_content=True, text files under 50KB get a "content" field
    with the full file text. Binary/large files get content=None.

    Returns:
        {
            "files": [
                {
                    "path": "/home/user/Desktop/out.mp3",  # original
                    "exists": True,
                    "size": 1048576,
                    "non_empty": True,
                    "mtime": 1717500000.0,
                    "content": None,  # only when include_content=True
                },
                ...
            ]
        }
    """
    files: list[dict[str, Any]] = []
    for p in paths:
        local_p = remap_path(p)
        entry: dict[str, Any] = {"path": p, "exists": False}
        try:
            st = os.stat(local_p)
            entry["exists"] = True
            entry["size"] = st.st_size
            if check_non_empty:
                entry["non_empty"] = st.st_size > 0
            entry["mtime"] = st.st_mtime
            if include_content:
                ext = os.path.splitext(p)[1].lower()
                if not ext:
                    ext = os.path.basename(p).lower()
                if ext in _TEXT_EXTENSIONS and st.st_size <= _CONTENT_MAX_SIZE:
                    try:
                        with open(local_p, "r", encoding="utf-8", errors="replace") as f:
                            entry["content"] = f.read()
                    except OSError:
                        entry["content"] = None
                else:
                    entry["content"] = None
        except OSError:
            entry["size"] = 0
            if check_non_empty:
                entry["non_empty"] = False
            entry["mtime"] = None
            if include_content:
                entry["content"] = None
        files.append(entry)

    return {"files": files}


def probe_directory(
    directory: str,
    *,
    pattern: str = "*",
    recursive: bool = False,
    include_content: bool = False,
) -> dict[str, Any]:
    """Probe a directory for matching files.

    Remaps directory path via SYNTH_FS_ROOT. Returned paths use the
    original canonical prefix.
    """
    local_dir = remap_path(directory)
    d = Path(local_dir)
    result: dict[str, Any] = {
        "directory": directory,
        "exists": d.is_dir(),
        "files": [],
    }
    if not d.is_dir():
        return result

    glob_fn = d.rglob if recursive else d.glob
    for f in sorted(glob_fn(pattern)):
        if f.is_file():
            try:
                st = f.stat()
                rel = f.relative_to(d)
                canonical_path = str(Path(directory) / rel)
                entry: dict[str, Any] = {
                    "path": canonical_path,
                    "name": f.name,
                    "size": st.st_size,
                    "non_empty": st.st_size > 0,
                }
                if include_content:
                    ext = f.suffix.lower()
                    if not ext:
                        ext = f.name.lower()
                    if ext in _TEXT_EXTENSIONS and st.st_size <= _CONTENT_MAX_SIZE:
                        try:
                            entry["content"] = f.read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            entry["content"] = None
                    else:
                        entry["content"] = None
                result["files"].append(entry)
            except (OSError, ValueError):
                pass

    return result
