"""LibreOffice synthesis adapter — connects to running LibreOffice via UNO HTTP bridge."""
from __future__ import annotations

from pathlib import Path

from ._generic_live import GenericLivePipeline
from .registry import register

_CLOSE_ALL_CODE = """
import uno, time
ctx = uno.getComponentContext()
smgr = ctx.ServiceManager
desktop = smgr.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
try:
    for _attempt in range(3):
        en = desktop.getComponents().createEnumeration()
        docs = []
        while en.hasMoreElements():
            docs.append(en.nextElement())
        if not docs:
            break
        for d in docs:
            try:
                d.setModified(False)
            except Exception:
                pass
            try:
                d.close(True)
            except Exception:
                pass
        time.sleep(0.5)
except Exception:
    pass
"""


@register("libreoffice")
class LibreOfficePipeline(GenericLivePipeline):
    SOFTWARE     = "libreoffice"
    DEFAULT_PORT = 2017

    def __init__(self, *args,
                 lo_port: int = 2017,
                 **kwargs):
        kwargs.setdefault("app_port", lo_port)
        kwargs.setdefault("pass_code_lang", "python")
        super().__init__(*args, **kwargs)

    def _make_adapter(self):
        from ...adapter.libreoffice.adapter import LibreOfficeAdapter
        a = LibreOfficeAdapter(port=self.app_port)
        a.connect()
        return a

    def _reset_state(self, adapter) -> dict:
        import time
        adapter.execute(_CLOSE_ALL_CODE)
        for _ in range(10):
            try:
                snap = adapter.snapshot()
                doc_count = snap.state.get("app", {}).get("doc_count", 0)
                if doc_count == 0:
                    break
            except Exception:
                pass
            time.sleep(0.5)
        return {"ok": True}

    def _load_source(self, adapter) -> dict:
        if self.source_file_path:
            return adapter.open_file(self.source_file_path)
        return {"ok": True}

    def _execute_pass(self, adapter, pass_code: str) -> dict:
        # preload=False tasks: a leading `# __LOAD_SOURCE__` marker means opening
        # the source file is part of the task — do it first, then run the script.
        if "__LOAD_SOURCE__" in pass_code:
            r = self._load_source(adapter)
            if not r.get("ok", True):
                return r
        return adapter.execute(pass_code)

    def _post_capture(self, adapter, states_dir: Path, label: str = "PASS") -> None:
        odt_path = (states_dir / f"{label}.odt").resolve()
        save_code = f"""
import uno
ctx = uno.getComponentContext()
smgr = ctx.ServiceManager
desktop = smgr.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
doc = desktop.getCurrentFrame().getController().getModel()
pv = uno.createUnoStruct("com.sun.star.beans.PropertyValue")
pv.Name = "FilterName"; pv.Value = "writer8"
doc.storeToURL(uno.systemPathToFileUrl({str(odt_path)!r}), (pv,))
"""
        r = adapter.execute(save_code)
        if r.get("ok") and odt_path.exists():
            self.log(f"  [lo] {label}.odt saved")
        else:
            self.log(f"  [lo] {label}.odt save failed: {r.get('error','')[:60]}")
