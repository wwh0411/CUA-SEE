"""Canonical software identity for OSWorld task JSON files.

OSWorld ``snapshot`` names describe the environment image or initial desktop
state. They are not always the application whose state the evaluator rewards.
Use ``related_apps`` as the primary application identity when it is
unambiguous, with the source-task directory and explicit fields as fallbacks.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


GENERIC_SNAPSHOTS = {"", "base_setup"}


def normalize_software(value: Any) -> str:
    text = str(value or "").strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "libreofficecalc": "libreoffice_calc",
        "libreofficewriter": "libreoffice_writer",
        "libreofficeimpress": "libreoffice_impress",
        "vs_code": "vscode",
    }
    while "__" in text:
        text = text.replace("__", "_")
    return aliases.get(text, text)


def normalized_related_apps(task: dict[str, Any]) -> list[str]:
    raw = task.get("related_apps")
    if not isinstance(raw, list):
        return []
    apps: list[str] = []
    for value in raw:
        app = normalize_software(value)
        if app and app not in apps:
            apps.append(app)
    return apps


def canonical_task_software(
    task: dict[str, Any], source_task_path: str | Path | None = None
) -> str:
    """Resolve the application whose state the task evaluates.

    Resolution order:

    1. exactly one ``related_apps`` entry;
    2. source-task parent directory when it matches a multi-app declaration;
    3. snapshot/explicit software when it matches a multi-app declaration;
    4. source directory, explicit software, then non-generic snapshot.

    A generic or unrelated snapshot never overrides an unambiguous related app.
    """
    related_apps = normalized_related_apps(task)
    if len(related_apps) == 1:
        return related_apps[0]

    path_app = ""
    if source_task_path:
        path_app = normalize_software(Path(source_task_path).parent.name)
    snapshot = normalize_software(task.get("snapshot"))
    explicit = normalize_software(task.get("software"))

    if related_apps:
        for candidate in (path_app, explicit, snapshot):
            if candidate in related_apps:
                return candidate
        raise ValueError(
            "ambiguous related_apps without a matching source directory, "
            f"software, or snapshot: {related_apps}"
        )

    if path_app and path_app not in {"examples", "evaluation_examples"}:
        return path_app
    if explicit:
        return explicit
    return "" if snapshot in GENERIC_SNAPSHOTS else snapshot

