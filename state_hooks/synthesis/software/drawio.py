"""drawio synthesis pipeline — CDP JavaScript pass code execution."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .registry import register
from ._generic_live import GenericLivePipeline


_OPEN_FILE_JS_TEMPLATE = r"""
(function() {
  try {
    var ui = (typeof sb !== 'undefined' && sb.editorUi) ? sb.editorUi
           : (typeof window !== 'undefined' && window.editorUi) ? window.editorUi
           : null;
    if (!ui) return {ok: false, error: 'editorUi not found'};

    var xml = XMLPLACEHOLDER;

    // Use fileLoaded with a LocalFile to handle multi-page mxfile format
    if (typeof LocalFile === 'function') {
      var file = new LocalFile(ui, xml, FILENAMEPLACEHOLDER, false);
      ui.fileLoaded(file);
      return {ok: true, method: 'LocalFile'};
    }

    // Fallback: parse and set via editor
    var doc = mxUtils.parseXml(xml);
    var root = doc.documentElement;
    if (root.nodeName === 'mxfile') {
      var diagram = root.getElementsByTagName('diagram')[0];
      if (diagram) {
        var graphModel = diagram.getElementsByTagName('mxGraphModel')[0];
        if (graphModel) {
          ui.editor.setGraphXml(graphModel);
          return {ok: true, method: 'setGraphXml'};
        }
      }
    }
    ui.editor.setGraphXml(root);
    return {ok: true, method: 'setGraphXml-root'};
  } catch(e) {
    return {ok: false, error: e.message};
  }
})()
"""


@register("drawio")
class DrawioSynthPipeline(GenericLivePipeline):
    SOFTWARE     = "drawio"
    DEFAULT_PORT = 9222

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("pass_code_lang", "javascript")
        super().__init__(*args, **kwargs)

    def _launch_app(self) -> None:
        from ...adapter.drawio.launcher import DrawioLauncher
        DrawioLauncher(port=self.app_port).ensure()

    def _make_adapter(self):
        from ...adapter.drawio.adapter import DrawioAdapter
        a = DrawioAdapter(port=self.app_port)
        a.connect()
        return a

    def _reset_state(self, adapter) -> dict:
        # Reset to blank canvas to clear previous task's state
        try:
            adapter._cdp.evaluate("""
                (function() {
                    var ui = (typeof sb !== 'undefined' && sb.editorUi) ? sb.editorUi
                           : (typeof window !== 'undefined' && window.editorUi) ? window.editorUi
                           : null;
                    if (ui && ui.editor && ui.editor.graph) {
                        var graph = ui.editor.graph;
                        var model = graph.getModel();
                        model.beginUpdate();
                        try {
                            var parent = graph.getDefaultParent();
                            var children = model.getChildCells(parent, true, true);
                            for (var i = 0; i < children.length; i++) {
                                model.remove(children[i]);
                            }
                        } finally {
                            model.endUpdate();
                        }
                    }
                })()
            """, return_by_value=True)
        except Exception:
            pass
        return {"ok": True}

    def _load_source(self, adapter) -> dict:
        if not self.source_file_path:
            return {"ok": True}
        p = Path(self.source_file_path)
        if not p.exists():
            return {"ok": False, "error": f"source file not found: {p}"}
        xml_content = p.read_text(encoding="utf-8")
        filename = p.name

        js = _OPEN_FILE_JS_TEMPLATE
        js = js.replace("XMLPLACEHOLDER", json.dumps(xml_content))
        js = js.replace("FILENAMEPLACEHOLDER", json.dumps(filename))

        try:
            result = adapter._cdp.evaluate(js, return_by_value=True)
            if result and result.get("ok"):
                time.sleep(1.0)
                return {"ok": True}
            return {"ok": False, "error": str(result)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _execute_pass(self, adapter, pass_code: str) -> dict:
        # preload=False tasks: a `// __LOAD_SOURCE__` marker means loading the
        # source diagram is part of the task — load it first, then run the script.
        if "__LOAD_SOURCE__" in pass_code:
            self._load_source(adapter)
        try:
            result = adapter._cdp.evaluate(pass_code, return_by_value=True)
            if isinstance(result, str):
                if result.startswith("ERROR:"):
                    return {"ok": False, "error": result}
                return {"ok": True}
            if isinstance(result, dict) and not result.get("ok", True):
                return {"ok": False, "error": str(result.get("error", result))}
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}
