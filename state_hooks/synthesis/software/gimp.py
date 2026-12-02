"""GIMP synthesis pipeline — Script-Fu TCP server."""
from __future__ import annotations
from .registry import register
from ._generic_live import GenericLivePipeline


@register("gimp")
class GIMPSynthPipeline(GenericLivePipeline):
    SOFTWARE     = "gimp"
    DEFAULT_PORT = 10008  # Filters → Script-Fu → Start Server

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("pass_code_lang", "scheme")
        super().__init__(*args, **kwargs)

    def _launch_app(self) -> None:
        from ...adapter.gimp.adapter import GIMPAdapter
        GIMPAdapter(port=self.app_port).launch_if_needed(
            source_file=self.source_file_path)

    def _make_adapter(self):
        from ...adapter.gimp.adapter import GIMPAdapter
        a = GIMPAdapter(port=self.app_port)
        a.connect()
        return a

    def _reset_state(self, adapter) -> dict:
        """Close all open images (Python-side, version-agnostic).

        GIMP 2.x: uses (gimp-image-list) → (n (id1 id2 ...))
        GIMP 3.x: uses (gimp-get-images) → (#(id1 id2 ...),)
        """
        self._close_all_gimp_images(adapter)
        return {"ok": True}

    def _load_source(self, adapter) -> dict:
        """Load the source file using its REAL local path."""
        if not self.source_file_path:
            return {"ok": True}

        # ── load source file using REAL local path (not Linux /home/user/...) ──
        from pathlib import Path
        p = Path(self.source_file_path).resolve()
        r = adapter.execute(
            f'(gimp-file-load RUN-NONINTERACTIVE "{p}" "{p.name}")'
        )
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error", "")}

        # NOTE: deliberately do NOT call gimp-display-new. A display is purely
        # cosmetic (UI visibility) — the snapshot reads image state via the PDB
        # and falls back to the most-recently-loaded image when no display
        # exists. Creating displays leaks them (GIMP 2.10 has no display
        # enumeration API to clean them up), so we skip it entirely.
        return {"ok": True}

    # Upper bound for probe-deleting stale display IDs. GIMP 2.10 has no PDB
    # call to enumerate open displays, and each task creates one via
    # gimp-display-new, so stale displays accumulate and block image deletion.
    # We probe IDs 1..N; the Script-Fu server returns an error string for
    # invalid IDs (no GUI dialog), so over-probing is harmless.
    _DISPLAY_PROBE_MAX = 128

    def _image_ids(self, adapter) -> list[int]:
        from state_hooks.adapter.gimp.adapter import _parse_id_list
        r = adapter.execute("(gimp-get-images)")        # GIMP 3.x
        if not r.get("ok"):
            r = adapter.execute("(gimp-image-list)")    # GIMP 2.x
        return _parse_id_list(r.get("result")) if r.get("ok") else []

    def _close_all_gimp_images(self, adapter) -> None:
        """Delete all open GIMP images and their displays (2.x / 3.x compatible).

        GIMP 2.10 has no display-enumeration PDB call, so a display created by a
        prior task's gimp-display-new blocks gimp-image-delete. Strategy:
          1. fast path — return immediately when nothing is open;
          2. delete images directly (succeeds for any without a live display);
          3. for survivors, probe-delete a bounded range of display IDs and
             retry image deletion; then flush displays.
        """
        ids = self._image_ids(adapter)
        if not ids:
            return  # fast path — clean state, no round-trips needed

        for img_id in ids:
            adapter.execute(f"(gimp-image-delete {img_id})")

        # Survivors still have a live display — probe-delete displays, then retry.
        ids = self._image_ids(adapter)
        if ids:
            for disp_id in range(1, self._DISPLAY_PROBE_MAX + 1):
                adapter.execute(f"(gimp-display-delete {disp_id})")
            for img_id in self._image_ids(adapter):
                adapter.execute(f"(gimp-image-delete {img_id})")

        adapter.execute("(gimp-displays-flush)")

    def _execute_pass(self, adapter, pass_code: str) -> dict:
        # preload=False tasks: a `; __LOAD_SOURCE__` marker means loading the
        # source file is part of the task — load it first, then run the script.
        if "__LOAD_SOURCE__" in pass_code:
            r = self._load_source(adapter)
            if not r.get("ok", True):
                return r
        return adapter.execute(pass_code)

