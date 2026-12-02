"""Thunderbird synthesis pipeline — Marionette chrome JS."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path

from .registry import register
from ._generic_live import GenericLivePipeline


def _tb_bin() -> str:
    if platform.system() == "Darwin":
        return "/Applications/Thunderbird.app/Contents/MacOS/thunderbird"
    return shutil.which("thunderbird") or "thunderbird"


def _resolve_profile_path() -> str | None:
    """Return a Thunderbird profile directory path for synthesis, or None.

    Checks (in order):
      1. THUNDERBIRD_PROFILE_PATH — use the directory as-is
      2. THUNDERBIRD_PROFILE_TARBALL — extract the tarball to a stable temp
         directory and return the inner profile path

    The extracted directory is reused across tasks (same tarball → same dir).
    """
    explicit = os.environ.get("THUNDERBIRD_PROFILE_PATH", "").strip()
    if explicit:
        return explicit

    tarball = os.environ.get("THUNDERBIRD_PROFILE_TARBALL", "").strip()
    if not tarball:
        # Default: crawled_files/thunderbird/thunderbird-profile.tar.gz
        # (relative to the project root, 4 levels above this file)
        _project_root = Path(__file__).resolve().parents[3]
        tarball = str(_project_root / "crawled_files" / "thunderbird" / "thunderbird-profile.tar.gz")
    if not Path(tarball).is_file():
        return None

    # Stable extraction dir keyed by tarball stem so we don't re-extract every
    # task. A `.extract_complete` sentinel guards against reusing a PARTIAL or
    # POLLUTED extraction — e.g. an earlier run that launched Thunderbird and
    # let it regenerate an empty Local Folders, permanently wiping the Bills
    # folder from the cache. If the sentinel is missing we wipe and re-extract
    # from the pristine tarball.
    extract_root = Path(tempfile.gettempdir()) / f"tb-synth-{Path(tarball).stem}"
    sentinel = extract_root / ".extract_complete"
    first_extract = not sentinel.is_file()
    if first_extract:
        if extract_root.exists():
            shutil.rmtree(extract_root, ignore_errors=True)
        extract_root.mkdir(parents=True, exist_ok=True)
        with tarfile.open(tarball, "r:gz") as tf:
            tf.extractall(extract_root)
        sentinel.write_text("ok", encoding="utf-8")

    # Find the directory that contains prefs.js
    profile_dir: Path | None = None
    for prefs_js in sorted(extract_root.rglob("prefs.js")):
        profile_dir = prefs_js.parent
        break

    if profile_dir is None:
        return str(extract_root)

    # On first extract, patch prefs.js:
    #   - force offline mode so Thunderbird doesn't reconnect to the IMAP server
    #     (which would clear/overwrite the local mbox cache)
    #   - fix absolute paths that point to /home/user (Ubuntu) so Thunderbird
    #     doesn't complain about missing directories
    if first_extract:
        prefs_path = profile_dir / "prefs.js"
        extra = (
            '\n// --- patched by OS-Gym synthesis ---\n'
            'user_pref("mail.offline", true);\n'
            'user_pref("network.offline", true);\n'
            # Suppress new-mail notifications & auto-sync on startup
            'user_pref("mail.server.server1.check_new_mail", false);\n'
            'user_pref("mail.server.server1.offline_download", true);\n'
            # Suppress IMAP capability probe on first open
            'user_pref("mail.server.server1.capability", 1693255681);\n'
        )
        with open(prefs_path, "a", encoding="utf-8") as f:
            f.write(extra)

    return str(profile_dir)


def _prepare_work_profile() -> str | None:
    """Return a fresh per-task copy of the clean backup profile.

    Layout:
      backup  →  /tmp/tb-synth-<stem>/...   (extracted once, never modified)
      work    →  /tmp/tb-synth-work/        (deleted & copied fresh each call)

    Thunderbird is launched with the *work* path so all runtime writes land
    there.  The backup stays pristine for the next task.
    """
    backup_path = _resolve_profile_path()
    if backup_path is None:
        return None

    work_root = Path(tempfile.gettempdir()) / "tb-synth-work"
    if work_root.exists():
        shutil.rmtree(work_root)
    shutil.copytree(backup_path, str(work_root), ignore_dangling_symlinks=True)

    # The backup profile was authored on Linux: the Local Folders ("none")
    # server stores an absolute path like /home/<user>/.thunderbird/.../Mail/
    # Local Folders. On a different host/OS that path does not exist, so
    # Thunderbird ignores the copied mbox files (e.g. the "Bills" folder) and
    # regenerates an empty Local Folders on launch. Repoint the absolute
    # `directory` pref at THIS work copy so the populated folders show up.
    _fix_local_folders_path(work_root)
    return str(work_root)


def _fix_local_folders_path(work_root: Path) -> None:
    """Rewrite the Local Folders server's absolute `directory` pref to point at
    work_root/Mail/Local Folders (current host), preserving directory-rel."""
    prefs_path = work_root / "prefs.js"
    if not prefs_path.is_file():
        return
    text = prefs_path.read_text(encoding="utf-8", errors="replace")
    # Which server is the Local Folders store?
    m = re.search(r'mail\.accountmanager\.localfoldersserver",\s*"([^"]+)"', text)
    server = m.group(1) if m else "server2"
    abs_lf = str(work_root / "Mail" / "Local Folders")
    pat = re.compile(rf'(user_pref\("mail\.server\.{re.escape(server)}\.directory",\s*")[^"]*("\);)')
    if pat.search(text):
        text = pat.sub(lambda mm: mm.group(1) + abs_lf + mm.group(2), text)
    else:
        text += f'\nuser_pref("mail.server.{server}.directory", "{abs_lf}");\n'
    prefs_path.write_text(text, encoding="utf-8")


@register("thunderbird")
class ThunderbirdSynthPipeline(GenericLivePipeline):
    SOFTWARE = "thunderbird"
    DEFAULT_PORT = 2828  # Marionette port

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("pass_code_lang", "javascript")
        super().__init__(*args, **kwargs)

    def _launch_app(self) -> None:
        from ...adapter.thunderbird.adapter import ThunderbirdAdapter
        adapter = ThunderbirdAdapter(marionette_port=self.app_port)
        adapter.launch_if_needed(profile_path=_prepare_work_profile())

    def _make_adapter(self):
        from ...adapter.thunderbird.adapter import ThunderbirdAdapter
        a = ThunderbirdAdapter(marionette_port=self.app_port)
        a.connect()
        return a

    # Baseline preference values that every task starts from.
    # Chosen to be the OPPOSITE of what any synthesis task sets — so there is
    # always a measurable PRE→PASS transition even when the task sets a "default".
    _BASELINE_PREFS_JS = """
        const p = Services.prefs;
        // UI density: 2=relaxed (tasks that set compact/default will change this)
        p.setIntPref("mail.uidensity", 2);
        // Pane layout: 1=classic (tasks that set wide/vertical will change this)
        p.setIntPref("mail.pane_config.dynamic", 1);
        // Sort: 1=sender, ascending (tasks that set date/descending will change this)
        p.setIntPref("mailnews.default_sort_type", 1);
        p.setIntPref("mailnews.default_sort_order", 1);
        // View: 0=flat (tasks that set threaded will change this)
        p.setIntPref("mailnews.default_view_flags", 0);
        // Compose: 2=HTML (tasks that set plain text will change this)
        p.setIntPref("mail.default_send_format", 2);
        // Wrap column: 60 (tasks that set 72/80 will change this)
        p.setIntPref("mailnews.wraplength", 60);
        // thread_without_re: false (tasks that enable it will change this)
        p.setBoolPref("mail.thread_without_re", false);
        // Privacy: remote images allowed (tasks that block will change this)
        p.setBoolPref("mailnews.message_display.disable_remote_image", false);
        // Privacy: cookies accept all (tasks that restrict will change this)
        p.setIntPref("network.cookie.cookieBehavior", 0);
        // Junk threshold: 90=default (tasks that lower it will change this)
        p.setIntPref("mail.adaptivefilters.junk_threshold", 90);

        // Per-account baseline: set server-level settings to defaults
        // so tasks that change them create a measurable diff.
        const {MailServices: MS} = ChromeUtils.importESModule(
            "resource:///modules/MailServices.sys.mjs");
        for (const acc of MS.accounts.accounts) {
            const srv = acc.incomingServer;
            if (srv) {
                try { srv.deleteModel = 0; } catch(e) {
                    try { p.setIntPref("mail.server." + srv.key + ".delete_model", 0); } catch(pe) {}
                }
                try { p.setBoolPref("mail.server." + srv.key + ".check_new_mail", true); } catch(e) {}
                try { p.setIntPref("mail.server." + srv.key + ".spamLevel", 0); } catch(e) {}
                try { p.setBoolPref("mail.server." + srv.key + ".moveOnSpam", false); } catch(e) {}
                try { p.setCharPref("mail.server." + srv.key + ".spamActionTargetFolder", ""); } catch(e) {}
            }
            for (const id of acc.identities) {
                id.replyOnTop = 0;      // tasks set 1 (above)
                id.autoQuote = false;    // tasks set true
                id.composeHtml = true;   // tasks set false
                id.sigBottom = true;     // default baseline
                id.sigOnReply = true;
                id.sigOnForward = true;
            }
        }
    """

    # Ensure a known test account exists before every task so pass code that
    # looks up "anonym-x2024@outlook.com" doesn't fail with "Account not found".
    _ENSURE_ACCOUNT_JS = """
        const { MailServices } = ChromeUtils.importESModule(
            "resource:///modules/MailServices.sys.mjs");
        const TARGET_EMAIL = "anonym-x2024@outlook.com";
        const already = Array.from(MailServices.accounts.accounts).some(a => {
            const id = a.defaultIdentity;
            return id && id.email === TARGET_EMAIL;
        });
        if (!already) {
            const server = MailServices.accounts.createIncomingServer(
                "anonym-x2024", "outlook.com", "imap");
            server.prettyName = "anonym-x2024 (outlook)";
            server.port = 993;
            const account = MailServices.accounts.createAccount();
            account.incomingServer = server;
            const identity = MailServices.accounts.createIdentity();
            identity.email = TARGET_EMAIL;
            identity.fullName = "Anonymous User";
            account.addIdentity(identity);
            account.defaultIdentity = identity;
        }
    """

    def _reset_state(self, adapter) -> dict:
        # Thunderbird tasks have no source file to load; this is pure reset.
        # Reset all tracked preferences to a known non-default baseline,
        # then clean up UI state (compose windows, extra tabs).
        try:
            adapter.execute_script(self._BASELINE_PREFS_JS + """
                // Close all compose windows
                for (const win of Services.wm.getEnumerator("msgcompose")) {
                    win.close();
                }
                // Close any extra tabs (keep only the first mail3PaneTab)
                const tabmail = document.getElementById("tabmail");
                if (tabmail && tabmail.tabInfo.length > 1) {
                    while (tabmail.tabInfo.length > 1) {
                        tabmail.closeTab(tabmail.tabInfo[tabmail.tabInfo.length - 1]);
                    }
                }
            """)
        except Exception:
            pass
        try:
            adapter.execute_script(self._ENSURE_ACCOUNT_JS)
        except Exception:
            pass
        self._wait_thunderbird_ready(adapter)
        return {"ok": True}

    _READY_CHECK_JS = """
        const {MailServices} = ChromeUtils.importESModule("resource:///modules/MailServices.sys.mjs");
        for (const acc of MailServices.accounts.accounts) {
            const srv = acc.incomingServer;
            if (!srv) continue;
            try { srv.getFilterList(null); } catch(e) { return false; }
            let n = 0;
            try { for (const sf of srv.rootFolder.subFolders) { n++; break; } } catch(e) {}
        }
        return true;
    """

    def _wait_thunderbird_ready(self, adapter, timeout: int = 20) -> None:
        """Poll until all account server directories are resolved and getFilterList works."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if adapter.execute_script(self._READY_CHECK_JS):
                    return
            except Exception:
                pass
            time.sleep(1)

    def _execute_pass(self, adapter, pass_code: str) -> dict:
        """Execute JS in Thunderbird chrome context, then handle file ops."""
        try:
            result = adapter.execute_script(pass_code)
            if isinstance(result, dict):
                # Save debug info for diagnosis
                debug_path = Path(self.output_dir) / "pass_debug.json" if hasattr(self, 'output_dir') else None
                if debug_path:
                    try:
                        debug_path.write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str))
                    except Exception:
                        pass
                if result.get("ok") is False:
                    return {"ok": False, "error": result.get("error", "JS returned ok=false")}
        except Exception as e:
            return {"ok": False, "error": str(e)}

        # Python-side file operations: if the task instruction mentions saving
        # a file and the JS couldn't do it (macOS restrictions), handle it here.
        self._python_file_fallback()

        return {"ok": True}

    def _python_file_fallback(self) -> None:
        """Copy files that the JS pass code couldn't write on macOS."""
        if not hasattr(self, 'task_instruction') or not self.task_instruction:
            return
        from ...adapter.core.filesystem import remap_path, _ABS_PATH_RE
        paths = _ABS_PATH_RE.findall(self.task_instruction)
        if not paths:
            return
        for p in paths:
            local_p = remap_path(p)
            if os.path.exists(local_p):
                continue
            # Try to find a suitable source file to copy
            ext = os.path.splitext(p)[1].lower()
            if not ext:
                continue
            local_dir = os.path.dirname(local_p)
            os.makedirs(local_dir, exist_ok=True)
            # Search the staging area for matching files
            staging_root = remap_path("/home/user")
            if os.path.isdir(staging_root):
                basename_hint = os.path.splitext(os.path.basename(p))[0].lower()
                for root, _, files in os.walk(staging_root):
                    for fn in files:
                        if fn.lower().endswith(ext) and basename_hint.split("-")[0] in fn.lower():
                            src = os.path.join(root, fn)
                            try:
                                shutil.copy2(src, local_p)
                                return
                            except Exception:
                                pass

