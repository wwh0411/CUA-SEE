"""
Install:
  Copy this whole directory (and the sibling .desktop file) into Krita's
  pykrita folder:

    ~/.local/share/krita/pykrita/state_hooks_helper/        (Linux)
    ~/Library/Application Support/krita/pykrita/state_hooks_helper/  (macOS)
    %APPDATA%/krita/pykrita/state_hooks_helper/             (Windows)

  Then enable in: Settings → Configure Krita → Python Plugin Manager
  → check "OS-Gym State Hooks Helper" → restart Krita.

The plugin starts a background TCP server on 127.0.0.1:9335 that accepts
line-delimited JSON requests and runs them against the live `krita` API.

Set the env var `OS_GYM_KRITA_HOOK_PORT` before launching Krita to change
the port; otherwise 9335 is used.
"""

from __future__ import annotations

import os

from krita import Krita, Extension  # type: ignore

from . import server


class StateHooksHelperExtension(Extension):
    def __init__(self, parent):
        super().__init__(parent)
        self._server = None

    def setup(self):
        pass

    def createActions(self, window):
        # The plugin doesn't add menu items — its job is the background
        # eval server. Starting it from createActions ensures Krita's main
        # thread + scripting environment are up.
        if self._server is None:
            port = int(os.environ.get("OS_GYM_KRITA_HOOK_PORT", "9335"))
            self._server = server.start(port=port)


Krita.instance().addExtension(StateHooksHelperExtension(Krita.instance()))
