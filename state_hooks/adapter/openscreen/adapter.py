"""
Openscreen adapter.

Openscreen is an Electron screen-recording app whose renderer is a React
SPA. It exposes multiple BrowserWindow types selected by a `windowType=`
query parameter:

  - (none / main)     — the main launch window with screen/audio source pickers
  - windowType=hud-overlay  — the floating recording HUD
  - windowType=editor       — the post-recording video editor

We attach via CDP (launch with `--remote-debugging-port=9224`) and run a
single `Runtime.evaluate` per snapshot that scrapes the DOM for the
small set of UI states that survive React re-renders unchanged.

What we look at, from source inspection:

  - `location.search` for `windowType=` (electron/windows.ts:78,128)
  - `document.title`
  - Recording state: the renderer calls `window.electronAPI.setRecordingState`
    around the recording lifecycle. We can't read that variable from the
    page side without a probe, but the HUD overlay only opens when
    recording is active — so its presence as a CDP target is itself a
    signal. We also look for a recording-timer element in the DOM as a
    fallback.
  - Editor-only UI: `data-testid="export-button"` exists in
    `video-editor/SettingsPanel.tsx`. Its presence in the DOM identifies
    the editor window.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta
from ..core.transports.cdp import CDPClient, CDPError


_PROBE_JS = r"""
(function() {
  var errors = [];
  function _safe(name, f, def) { try { return f(); } catch(e) { errors.push(name + ': ' + e); return def; } }

  var url = location.href;
  var search = location.search || '';
  var query = {};
  search.replace(/^[?]/, '').split('&').filter(Boolean).forEach(function(kv) {
    var i = kv.indexOf('=');
    if (i < 0) query[decodeURIComponent(kv)] = '';
    else query[decodeURIComponent(kv.slice(0, i))] = decodeURIComponent(kv.slice(i + 1));
  });

  var window_type = query.windowType || 'main';

  // editor heuristics
  var has_export = _safe('export', function() {
    return !!document.querySelector('[data-testid="export-button"]');
  }, false);
  var has_video = _safe('video', function() {
    return document.querySelectorAll('video').length;
  }, 0);

  // recording heuristics
  var rec_active = _safe('rec', function() {
    // Look for a HUD timer element with leading mm:ss text. The HUD window
    // is its own renderer process; a probe attached to a non-HUD window
    // returns false here, which is what we want.
    var any = document.querySelector('[data-recording="true"], [aria-live="polite"][role="timer"]');
    if (any) return true;
    return /windowType=hud-overlay/.test(url);
  }, false);

  // First <video> element's REAL media state (standard DOM API, reliable).
  var media = _safe('media', function() {
    var v = document.querySelector('video');
    if (!v) return null;
    return {
      src:         v.currentSrc || v.src || null,
      duration:    isFinite(v.duration) ? v.duration : null,
      current_time:v.currentTime,
      paused:      v.paused,
      ended:       v.ended,
      muted:       v.muted,
      volume:      v.volume,
      width:       v.videoWidth,
      height:      v.videoHeight,
      ready_state: v.readyState,
    };
  }, null);

  // localStorage — Electron React apps persist project/editor/recording
  // settings here. App-agnostic and reliably readable. Cap key count and
  // per-value length so the snapshot stays small.
  var local_storage = _safe('localStorage', function() {
    var out = {}; var n = 0;
    for (var i = 0; i < localStorage.length && n < 40; i++) {
      var k = localStorage.key(i);
      var val = localStorage.getItem(k);
      out[k] = (val && val.length > 500) ? (val.slice(0, 500) + '…[' + val.length + ']') : val;
      n++;
    }
    return out;
  }, {});

  // Coarse DOM richness — distinguishes a loaded app from a blank/loading
  // window without depending on any specific selector.
  var dom = _safe('dom', function() {
    var btns = Array.prototype.slice.call(document.querySelectorAll('button'))
      .map(function(b) { return (b.textContent || '').trim(); })
      .filter(Boolean).slice(0, 30);
    return {
      ready_state:  document.readyState,
      body_text_len: (document.body && document.body.innerText || '').length,
      button_count: document.querySelectorAll('button').length,
      input_count:  document.querySelectorAll('input, select, textarea').length,
      button_labels: btns,
      active_element: document.activeElement ? document.activeElement.tagName : null,
    };
  }, null);

  return {
    ok: true,
    url: url,
    window_type: window_type,
    title: document.title,
    visibility_state: document.visibilityState,
    has_focus: document.hasFocus ? !!document.hasFocus() : null,
    viewport: { w: window.innerWidth, h: window.innerHeight, dpr: window.devicePixelRatio },
    editor: {
      open: has_export || (window_type === 'editor'),
      has_export_button: has_export,
      video_count: has_video,
      media: media,
    },
    recording: {
      active: !!rec_active,
    },
    dom: dom,
    local_storage: local_storage,
    errors: errors
  };
})()
"""


class OpenscreenAdapter(Adapter):
    software: ClassVar[str] = "openscreen"

    def __init__(self, port: int = 9224, *,
                 window_type: str | None = None):
        """
        Args:
          port: CDP port openscreen was launched with.
          window_type: if set, the adapter picks the first CDP page whose
            URL contains `windowType=<value>` (`main`, `hud-overlay`,
            `editor`). Default `None` = first page CDP returns.
        """
        self.port = port
        self.window_type = window_type
        self._cdp: CDPClient | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> None:
        page_filter = None
        if self.window_type == "main":
            page_filter = lambda p: "windowType=" not in (p.get("url") or "")
        elif self.window_type is not None:
            page_filter = lambda p: f"windowType={self.window_type}" in (p.get("url") or "")
        try:
            self._cdp = CDPClient(port=self.port, page_filter=page_filter).connect()
        except CDPError as e:
            raise AdapterError(str(e)) from e

    def is_alive(self) -> bool:
        return self._cdp is not None and self._cdp.is_alive()

    def close(self) -> None:
        if self._cdp is not None:
            self._cdp.close()
            self._cdp = None

    # ── snapshot ──────────────────────────────────────────────────────────

    def snapshot(self) -> CanonicalState:
        if self._cdp is None:
            raise AdapterError("not connected — call connect() first")

        try:
            payload = self._cdp.evaluate(_PROBE_JS, return_by_value=True)
        except CDPError as e:
            raise AdapterError(f"CDP query failed: {e}") from e
        if not payload or not payload.get("ok"):
            raise AdapterError(f"openscreen probe failed: {payload}")

        windows = self._list_windows()

        meta = Meta(
            software=self.software,
            app_version=None,
            window_title=payload.get("title"),
            filename=None,
            modified=None,
        )
        state = {
            "app": {
                "window_count": len(windows),
                "windows":      windows,
            },
            "window": {
                "type":             payload.get("window_type"),
                "url":              payload.get("url"),
                "title":            payload.get("title"),
                "visibility_state": payload.get("visibility_state"),
                "has_focus":        payload.get("has_focus"),
                "viewport":         payload.get("viewport"),
            },
            "editor":    payload.get("editor"),
            "recording": payload.get("recording"),
            "dom":       payload.get("dom"),
            "local_storage": payload.get("local_storage") or {},
        }
        extra = {"probe_errors": payload.get("errors") or []}
        return CanonicalState.new(self.software, meta=meta, state=state,
                                  raw=None, extra=extra)

    # ── helpers ───────────────────────────────────────────────────────────

    def _list_windows(self) -> list[dict]:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}/json", timeout=2) as r:
                pages = json.loads(r.read())
        except (urllib.error.URLError, json.JSONDecodeError, OSError):
            return []
        out = []
        for p in pages:
            if p.get("type") != "page":
                continue
            url = p.get("url") or ""
            wtype = "main"
            if "windowType=" in url:
                wtype = url.split("windowType=", 1)[1].split("&", 1)[0]
            out.append({
                "id":    p.get("id"),
                "url":   url,
                "title": p.get("title"),
                "type":  wtype,
            })
        return out
