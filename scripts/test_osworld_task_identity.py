from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from osworld_task_identity import canonical_task_software, normalize_software


class CanonicalTaskSoftwareTests(unittest.TestCase):
    def test_related_app_overrides_unrelated_snapshot(self) -> None:
        task = {"snapshot": "chrome", "related_apps": ["vlc"]}
        self.assertEqual(
            canonical_task_software(task, "evaluation_examples/examples/vlc/task.json"),
            "vlc",
        )

    def test_related_app_handles_base_setup(self) -> None:
        task = {"snapshot": "base_setup", "related_apps": ["thunderbird"]}
        self.assertEqual(canonical_task_software(task), "thunderbird")

    def test_multi_app_uses_matching_source_directory(self) -> None:
        task = {"snapshot": "base_setup", "related_apps": ["chrome", "vlc"]}
        self.assertEqual(
            canonical_task_software(task, "evaluation_examples/examples/vlc/task.json"),
            "vlc",
        )

    def test_aliases_are_canonicalized(self) -> None:
        self.assertEqual(normalize_software("vs code"), "vscode")
        self.assertEqual(normalize_software("LibreOfficeWriter"), "libreoffice_writer")



if __name__ == "__main__":
    unittest.main()
