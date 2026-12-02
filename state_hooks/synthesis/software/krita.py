"""Krita synthesis pipeline — PyKrita embedded-CPython TCP helper.

Structurally identical to the GIMP pipeline: a small in-process server
(shipped as a PyKrita extension) exposes an eval/exec surface, and the
adapter reads a deep document+layer-tree snapshot over it. Pass code is
plain PyKrita Python (the `Krita` instance is in scope, plus `_safe`).
"""
from __future__ import annotations

import time
from pathlib import Path

from .registry import register
from ._generic_live import GenericLivePipeline


@register("krita")
class KritaSynthPipeline(GenericLivePipeline):
    SOFTWARE     = "krita"
    DEFAULT_PORT = 9335  # OS_GYM_KRITA_HOOK_PORT — helper TCP eval server

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("pass_code_lang", "python")
        super().__init__(*args, **kwargs)

    def _launch_app(self) -> None:
        from ...adapter.krita.adapter import KritaAdapter
        KritaAdapter(port=self.app_port).launch_if_needed(
            source_file=self.source_file_path)

    def _make_adapter(self):
        from ...adapter.krita.adapter import KritaAdapter
        a = KritaAdapter(port=self.app_port)
        a.connect()
        return a

    # ── initial state ────────────────────────────────────────────────────

    def _reset_state(self, adapter) -> dict:
        """Close every open document so PRE starts from a blank Krita.

        setBatchmode(True) suppresses the unsaved-changes dialog that would
        otherwise block close() and hang the headless run.
        """
        code = (
            "for _d in list(Krita.instance().documents()):\n"
            "    try:\n"
            "        _d.setBatchmode(True)\n"
            "        _d.close()\n"
            "    except Exception:\n"
            "        pass\n"
        )
        return adapter.execute(code)

    def _load_source(self, adapter) -> dict:
        """Open the task's source file using its REAL local path and make it
        the active document (addView), so the snapshot sees it as
        `active_document`."""
        if not self.source_file_path:
            return {"ok": True}
        p = Path(self.source_file_path).resolve()
        code = (
            f"Krita.instance().setBatchmode(True)\n"
            f"_app = Krita.instance()\n"
            f"_doc = _app.openDocument({str(p)!r})\n"
            f"if _doc is not None:\n"
            f"    _doc.setBatchmode(True)\n"
            f"    _w = _app.activeWindow()\n"
            f"    if _w is not None:\n"
            f"        _v = _w.addView(_doc)\n"
            f"        try:\n"
            f"            _w.showView(_v)\n"
            f"            _w.activate()\n"
            f"        except Exception:\n"
            f"            pass\n"
            f"    _doc.refreshProjection()\n"
            f"    _LOADED_OK = True\n"
            f"else:\n"
            f"    _LOADED_OK = False\n"
        )
        r = adapter.execute(code)
        if not r.get("ok"):
            return r
        ok = adapter.execute("_LOADED_OK", op="eval")
        if ok.get("ok") and ok.get("result") is False:
            return {"ok": False, "error": f"openDocument returned None for {p}"}
        # Krita defers rendering after openDocument/addView. Give the Qt event
        # loop time to finish before the next eval touches the document state;
        # without this pause the snapshot segfaults Krita 5.3.x.
        time.sleep(1)
        return {"ok": True}

    def _execute_pass(self, adapter, pass_code: str) -> dict:
        # preload=False tasks: a `# __LOAD_SOURCE__` marker means opening the
        # source file is part of the task — load it first, then run the script.
        if "__LOAD_SOURCE__" in pass_code:
            r = self._load_source(adapter)
            if not r.get("ok", True):
                return r
        return adapter.execute(pass_code)
