"""
Thunderbird adapter — Marionette protocol (TCP JSON-RPC).

Thunderbird (based on Gecko/Firefox) exposes the Marionette WebDriver automation
protocol on TCP port 2828. This adapter uses Marionette's chrome context to access
Thunderbird-specific XUL services (MailServices, tabmail, Services.prefs, etc.).

Launch Thunderbird with:
    thunderbird --marionette -remote-allow-system-access

macOS:
    /Applications/Thunderbird.app/Contents/MacOS/thunderbird \\
        --marionette -remote-allow-system-access

Ubuntu:
    thunderbird --marionette -remote-allow-system-access

Once Marionette is enabled, connect to port 2828. The adapter creates one WebDriver
session and switches to chrome context for access to Thunderbird internals.

State namespaces:
  app          : version, build, window geometry
  accounts     : configured mail/news accounts with server info
  ui           : tab state, active space, pane layout, toolbar visibility
  preferences  : mail-related prefs from Services.prefs
  compose      : open compose windows (if any)
  addressbook  : address book list and contact counts
"""

from __future__ import annotations

import json
import platform
import shutil
import socket
import subprocess
import time
from typing import ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta

_DEFAULT_HOST = "127.0.0.1"
_DEFAULT_MARIONETTE_PORT = 2828
_TB_BIN_MACOS = "/Applications/Thunderbird.app/Contents/MacOS/thunderbird"


def _tb_bin() -> str:
    if platform.system() == "Darwin":
        return _TB_BIN_MACOS
    return shutil.which("thunderbird") or "thunderbird"


# ── Marionette transport ───────────────────────────────────────────────────────

class MarionetteError(RuntimeError):
    pass


class MarionetteClient:
    """Minimal synchronous Marionette client.

    Marionette protocol: each message is length-prefixed:
        "N:{json_payload}"
    where N is the byte-length of the JSON string (no trailing newline needed).
    """

    def __init__(self, host: str = _DEFAULT_HOST, port: int = _DEFAULT_MARIONETTE_PORT):
        self._host = host
        self._port = port
        self._sock: socket.socket | None = None
        self._buf = b""
        self._msgid = 0
        self._session_id: str | None = None

    def connect(self) -> "MarionetteClient":
        env_no_proxy = {"no_proxy": "127.0.0.1,localhost"}
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(20)
        try:
            sock.connect((self._host, self._port))
        except OSError as e:
            sock.close()
            raise MarionetteError(f"Cannot connect to Marionette on {self._host}:{self._port}: {e}") from e
        self._sock = sock
        self._buf = b""
        # Read initial greeting packet
        greeting = self._recv_msg()
        if not isinstance(greeting, dict) or greeting.get("applicationType") != "gecko":
            raise MarionetteError(f"Unexpected Marionette greeting: {greeting!r}")
        # Create a new WebDriver session
        self._new_session()
        # Switch to chrome context for Thunderbird internals
        self._set_context("chrome")
        return self

    def _recv_msg(self):
        assert self._sock is not None
        while b":" not in self._buf:
            chunk = self._sock.recv(8192)
            if not chunk:
                raise MarionetteError("Marionette connection closed")
            self._buf += chunk
        colon = self._buf.index(b":")
        n = int(self._buf[:colon])
        start = colon + 1
        while len(self._buf) < start + n:
            chunk = self._sock.recv(8192)
            if not chunk:
                raise MarionetteError("Marionette connection closed mid-message")
            self._buf += chunk
        msg = json.loads(self._buf[start : start + n])
        self._buf = self._buf[start + n :]
        return msg

    def _send_msg(self, msg) -> None:
        assert self._sock is not None
        data = json.dumps(msg).encode()
        frame = f"{len(data)}:{data.decode()}".encode()
        self._sock.sendall(frame)

    def _cmd(self, command: str, params: dict):
        self._msgid += 1
        self._send_msg([0, self._msgid, command, params])
        while True:
            resp = self._recv_msg()
            if not isinstance(resp, list) or len(resp) < 3:
                continue
            if resp[1] != self._msgid:
                continue  # stale / async event
            if isinstance(resp[2], dict) and "error" in resp[2]:
                raise MarionetteError(resp[2].get("message", str(resp[2])))
            return resp[3] if len(resp) > 3 else resp[2]

    def _new_session(self) -> None:
        result = self._cmd("WebDriver:NewSession", {"capabilities": {}})
        self._session_id = result.get("sessionId")

    def _set_context(self, ctx: str) -> None:
        self._cmd("Marionette:SetContext", {"value": ctx})

    def _get_windows(self) -> list[str]:
        result = self._cmd("WebDriver:GetWindowHandles", {})
        if isinstance(result, list):
            return result
        if isinstance(result, dict):
            return result.get("value", [])
        return []

    def _switch_window(self, handle: str) -> None:
        self._cmd("WebDriver:SwitchToWindow", {"handle": handle, "focus": False})

    def execute_script(self, script: str, args: list | None = None) -> dict:
        """Execute script in chrome context and return the .value."""
        result = self._cmd("WebDriver:ExecuteScript", {
            "script": script,
            "args": args or [],
        })
        if isinstance(result, dict) and "value" in result:
            return result["value"]
        return result

    def is_alive(self) -> bool:
        if self._sock is None:
            return False
        try:
            wins = self._get_windows()
            return bool(wins)
        except (MarionetteError, OSError):
            return False

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None


# ── JS probe script ────────────────────────────────────────────────────────────

_PROBE_JS = r"""
// Marionette chrome context probe — must use direct `return`, not IIFE
// (Marionette's ExecuteScript wraps the body, so `return` exits the wrapper)
const ret = {};

// ── App info ────────────────────────────────────────────────────────────────
try {
    ret.app = {
        version: Services.appinfo.version,
        platformVersion: Services.appinfo.platformVersion,
        appBuildID: Services.appinfo.appBuildID,
        name: Services.appinfo.name,
    };
} catch(e) { ret.app = {error: String(e)}; }

// ── Window geometry ─────────────────────────────────────────────────────────
try {
    const mainWin = Services.wm.getMostRecentWindow("mail:3pane") || window;
    ret.window = {
        width: mainWin.outerWidth,
        height: mainWin.outerHeight,
        x: mainWin.screenX,
        y: mainWin.screenY,
        fullscreen: mainWin.document.documentElement.getAttribute("sizemode") === "fullscreen",
        maximized: mainWin.document.documentElement.getAttribute("sizemode") === "maximized",
    };
} catch(e) { ret.window = {error: String(e)}; }

// ── Accounts ────────────────────────────────────────────────────────────────
try {
    const {MailServices} = ChromeUtils.importESModule("resource:///modules/MailServices.sys.mjs");
    ret.accounts = Array.from(MailServices.accounts.accounts).map(acc => {
        const srv = acc.incomingServer;
        let deleteModel = null;
        if (srv) {
            try { deleteModel = srv.deleteModel ?? null; } catch(e2) {}
            try {
                const dm = Services.prefs.getIntPref("mail.server." + srv.key + ".delete_model");
                if (dm != null) deleteModel = dm;
            } catch(pe) {}
        }
        let checkNewMail = null, spamLevel = null, moveOnSpam = null, spamActionTarget = null;
        if (srv) {
            try { checkNewMail = Services.prefs.getBoolPref("mail.server." + srv.key + ".check_new_mail"); } catch(e3) { try { checkNewMail = !!srv.getBoolValue("check_new_mail"); } catch(e4) {} }
            try { spamLevel = Services.prefs.getIntPref("mail.server." + srv.key + ".spamLevel", 0); } catch(e3) {}
            try { moveOnSpam = Services.prefs.getBoolPref("mail.server." + srv.key + ".moveOnSpam", false); } catch(e3) {}
            try { spamActionTarget = Services.prefs.getCharPref("mail.server." + srv.key + ".spamActionTargetFolder", ""); } catch(e3) {}
        }
        return {
            key: acc.key,
            name: srv ? srv.prettyName : null,
            type: srv ? srv.type : null,
            host: srv ? srv.hostName : null,
            username: srv ? srv.username : null,
            port: srv ? srv.port : null,
            authMethod: srv ? srv.authMethod : null,
            socketType: srv ? srv.socketType : null,
            delete_model: deleteModel,
            check_new_mail: checkNewMail,
            spam_level: spamLevel,
            move_on_spam: moveOnSpam,
            spam_action_target_folder: spamActionTarget || null,
            identities: acc.identities.map(id => ({
                email: id.email,
                fullName: id.fullName,
                replyTo: id.replyTo || null,
                label: id.label || null,
                bccAddress: id.doBcc ? id.doBccList : null,
                smtpServerKey: id.smtpServerKey || null,
                htmlSigText: id.htmlSigText || null,
                htmlSigFormat: !!id.htmlSigFormat,
                replyOnTop: id.replyOnTop ?? null,
                autoQuote: id.autoQuote ?? null,
                composeHtml: id.composeHtml ?? null,
                sigBottom: id.sigBottom ?? null,
                sigOnReply: id.sigOnReply ?? null,
                sigOnForward: id.sigOnForward ?? null,
            })),
        };
    });
} catch(e) { ret.accounts = []; ret.accounts_error = String(e); }

// ── Outgoing (SMTP) servers ─────────────────────────────────────────────────
try {
    const {MailServices} = ChromeUtils.importESModule("resource:///modules/MailServices.sys.mjs");
    const smtpSvc = MailServices.outgoingServer;
    const smtpServers = [];
    for (const srv of smtpSvc.servers) {
        const k = srv.key;
        // Some properties return null on WrappedNative iterators; fall back to prefs
        let h = srv.hostname;
        let pt = srv.port;
        if (!h) try { h = Services.prefs.getCharPref("mail.smtpserver." + k + ".hostname"); } catch(pe) {}
        if (pt == null) try { pt = Services.prefs.getIntPref("mail.smtpserver." + k + ".port"); } catch(pe) {}
        smtpServers.push({
            key: k,
            hostname: h || null,
            port: pt ?? null,
            username: srv.username || null,
            authMethod: srv.authMethod,
            socketType: srv.socketType,
            description: srv.description || null,
        });
    }
    ret.smtp_servers = smtpServers;
} catch(e) { ret.smtp_servers = []; ret.smtp_servers_error = String(e); }

// ── Folders (recursive depth-3, up to 5 accounts) ───────────────────────────
try {
    const {MailServices} = ChromeUtils.importESModule("resource:///modules/MailServices.sys.mjs");
    function finfo(f, depth) {
        const info = {
            name: f.name,
            URI: f.URI,
            unread: f.getNumUnread(false),
            total: f.getTotalMessages(false),
            type_flags: f.flags,
        };
        if (depth > 0) {
            const children = [];
            try { for (const sf of f.subFolders) children.push(finfo(sf, depth - 1)); } catch(e2) {}
            info.subFolders = children;
        }
        return info;
    }
    ret.folders = Array.from(MailServices.accounts.accounts).slice(0, 5).map(acc => {
        const root = acc.incomingServer?.rootFolder;
        if (!root) return null;
        const topLevel = [];
        try { for (const sf of root.subFolders) topLevel.push(finfo(sf, 4)); } catch(e2) {}
        return { account_key: acc.key, root: { name: root.name, URI: root.URI }, subFolders: topLevel };
    }).filter(Boolean);
} catch(e) { ret.folders = []; ret.folders_error = String(e); }

// ── Tab state ────────────────────────────────────────────────────────────────
try {
    const tabmail = document.getElementById("tabmail");
    if (tabmail) {
        const cur = tabmail.currentTabInfo;
        ret.tabs = {
            count: tabmail.tabInfo.length,
            current_mode: cur?.mode?.name || null,
            current_title: cur?.title || null,
            all_tabs: tabmail.tabInfo.map((t, i) => ({
                index: i,
                mode: t.mode?.name || null,
                title: t.title || null,
                selected: t === cur,
            })),
        };
    } else {
        ret.tabs = {count: 0, current_mode: null, current_title: null, all_tabs: []};
    }
} catch(e) { ret.tabs = {error: String(e)}; }

// ── Active space (TB 115+) ────────────────────────────────────────────────────
// Detect active space from: (1) aria-pressed button, (2) gSpaceName on tabmail,
// (3) infer from current tab mode as fallback.
try {
    let activeSpace = null;
    const spaceButtons = Array.from(document.querySelectorAll(".spaces-toolbar-button[id]"));
    const pressedBtn = spaceButtons.find(b => b.getAttribute("aria-pressed") === "true");
    if (pressedBtn) {
        activeSpace = pressedBtn.id.replace("Button", "");
    }
    // Fallback: check tabmail.gSpaceName or current tab's space
    if (!activeSpace) {
        const tabmail = document.getElementById("tabmail");
        if (tabmail) {
            const curTab = tabmail.currentTabInfo;
            const spaceFromTab = curTab?.spaceButtonId?.replace("Button", "")
                || curTab?.mode?.spaceId
                || null;
            if (spaceFromTab) activeSpace = spaceFromTab;
        }
    }
    // Fallback: infer from tab mode name
    if (!activeSpace) {
        const tabmail = document.getElementById("tabmail");
        const curMode = tabmail?.currentTabInfo?.mode?.name || "";
        const modeToSpace = {
            "mail3PaneTab": "mail",
            "mailMessageTab": "mail",
            "calendar": "calendar",
            "calendarEvent": "calendar",
            "calendarTask": "tasks",
            "tasks": "tasks",
            "chat": "chat",
            "addressBookTab": "addressBook",
            "preferencesTab": null,
            "contentTab": null,
        };
        if (curMode in modeToSpace) {
            activeSpace = modeToSpace[curMode];
        }
    }
    ret.active_space = activeSpace;
} catch(e) { ret.active_space = null; }

// ── 3pane pane layout ────────────────────────────────────────────────────────
try {
    const tabmail = document.getElementById("tabmail");
    const cur = tabmail?.currentTabInfo;
    const innerDoc = cur?.chromeBrowser?.contentDocument;
    if (innerDoc) {
        ret.pane_layout = {
            folder_pane_visible: !innerDoc.getElementById("folderPane")?.hidden,
            message_pane_visible: !innerDoc.getElementById("messagePane")?.hidden,
            thread_pane_visible: !innerDoc.getElementById("threadPane")?.hidden,
        };
        // Selected folder in thread pane (TB 115+)
        const about3paneWin = cur.chromeBrowser?.contentWindow;
        if (about3paneWin?.gFolder) {
            ret.selected_folder = {
                name: about3paneWin.gFolder.name,
                URI: about3paneWin.gFolder.URI,
            };
        } else {
            ret.selected_folder = null;
        }
    } else {
        ret.pane_layout = null;
        ret.selected_folder = null;
    }
} catch(e) { ret.pane_layout = null; ret.selected_folder = null; }

// ── 3pane view state: quick filter / sort / selection / view mode / columns ────
// All read from the about:3pane content window. Each field is independently
// try/caught so an accessor that differs by TB version yields null, never an
// exception that aborts the whole probe.
try {
    const tabmail = document.getElementById("tabmail");
    const cur = tabmail?.currentTabInfo;
    const w = cur?.chromeBrowser?.contentWindow;
    const vs = {};
    const dbView = w ? (w.gDBView || w.gViewWrapper?.dbView || null) : null;
    // sort — the LIVE per-folder view sort (more accurate than the global
    // mailnews.default_sort_* prefs). sort_order: 1=ascending, 2=descending.
    try {
        if (dbView) {
            vs.sort_type = dbView.sortType;
            vs.sort_order = dbView.sortOrder;
            vs.row_count = dbView.rowCount;
        } else { vs.sort_type = null; vs.sort_order = null; }
    } catch(e) { vs.sort_error = String(e); }
    // message selection + first selected message header
    try {
        const sel = dbView?.selection;
        vs.selected_count = sel ? sel.count : 0;
        let hdr = null;
        try { hdr = (vs.selected_count > 0) ? dbView.hdrForFirstSelectedMessage : null; } catch(e2) {}
        vs.selected_message = hdr ? {
            subject: hdr.mime2DecodedSubject,
            messageId: hdr.messageId,
            author: hdr.mime2DecodedAuthor,
        } : null;
    } catch(e) { vs.selection_error = String(e); }
    // quick filter bar — text + toggle states + visibility
    try {
        const qfb = w?.quickFilterBar;
        const fil = qfb?.filterer;
        const fv = fil?.filterValues;
        vs.quick_filter = qfb ? {
            visible: (fil && "visible" in fil) ? !!fil.visible : null,
            text: fv?.text?.text ?? null,
            unread: fv?.unread ?? null,
            starred: fv?.starred ?? null,
            attachment: fv?.attachment ?? null,
        } : null;
    } catch(e) { vs.quick_filter = null; vs.quick_filter_error = String(e); }
    // folder pane view mode(s): e.g. ["all"], ["smart"] (Unified), ["favorite"]
    try { vs.folder_view_modes = w?.folderPane?.activeModes ?? null; }
    catch(e) { vs.folder_view_modes = null; }
    // thread pane column configuration (id / hidden / order)
    try {
        const cols = w?.threadPane?.columns;
        vs.columns = Array.isArray(cols) ? cols.map(c => ({
            id: c.id, hidden: !!c.hidden, ordinal: c.ordinal ?? null,
        })) : null;
    } catch(e) { vs.columns = null; }
    ret.view_state = vs;
} catch(e) { ret.view_state = null; ret.view_state_error = String(e); }

// ── Per-server mail-check settings (check_time / check_new_mail) ───────────────
try {
    const {MailServices} = ChromeUtils.importESModule("resource:///modules/MailServices.sys.mjs");
    const mc = [];
    for (const srv of MailServices.accounts.allServers) {
        try {
            mc.push({
                key: srv.key,
                hostname: srv.hostName,
                check_new_mail: !!srv.doBiff,          // "check for new messages"
                check_time_min: srv.biffMinutes,        // interval in minutes
                login_at_startup: !!srv.loginAtStartUp, // check on startup
                download_on_biff: !!srv.downloadOnBiff,
            });
        } catch(e2) {}
    }
    ret.mail_check = mc;
} catch(e) { ret.mail_check = []; ret.mail_check_error = String(e); }

// ── Preferences ──────────────────────────────────────────────────────────────
try {
    const prefs = Services.prefs;
    function gpref(key, type) {
        try {
            if (type === "str") return prefs.getStringPref(key);
            if (type === "bool") return prefs.getBoolPref(key);
            if (type === "int") return prefs.getIntPref(key);
        } catch(e) { return null; }
    }
    ret.preferences = {
        // display / layout
        ui_density: gpref("mail.uidensity", "int"),
        pane_config: gpref("mail.pane_config.dynamic", "int"),
        // sorting
        default_sort_type: gpref("mailnews.default_sort_type", "int"),
        default_sort_order: gpref("mailnews.default_sort_order", "int"),
        default_view_flags: gpref("mailnews.default_view_flags", "int"),
        // junk / spam
        spam_enabled: gpref("mail.spam.enabled", "bool"),
        junk_threshold: gpref("mail.adaptivefilters.junk_threshold", "int"),
        // privacy
        disable_remote_image: gpref("mailnews.message_display.disable_remote_image", "bool"),
        cookie_behavior: gpref("network.cookie.cookieBehavior", "int"),
        // threading
        thread_without_re: gpref("mail.thread_without_re", "bool"),
        // fonts
        default_font_size: gpref("font.size.serif.x-western", "int"),
        variable_width_font: gpref("font.name.serif.x-western", "str"),
        fixed_width_font: gpref("font.name.monospace.x-western", "str"),
        // compose
        send_format: gpref("mail.default_send_format", "int"),
        plain_text_wrap_column: gpref("mailnews.wraplength", "int"),
        // notifications
        check_new_mail: gpref("mail.startup.enabledMailCheckOnce", "bool"),
        // display of HTML
        display_glyph: gpref("mail.display_glyph", "bool"),
        disable_format_flowed: gpref("mailnews.display.disable_format_flowed_support", "bool"),
        // privacy — do not track
        do_not_track: gpref("privacy.donottrackheader.enabled", "bool"),
        // compose font
        compose_font_face: gpref("msgcompose.font_face", "str"),
        compose_font_size: gpref("msgcompose.font_size", "str"),
        // theme / appearance
        active_theme_id: gpref("extensions.activeThemeID", "str"),
        color_scheme_override: gpref("layout.css.prefers-color-scheme.content-override", "int"),
        document_color_use: gpref("browser.display.document_color_use", "int"),
        content_theme: gpref("browser.theme.content-theme", "int"),
        toolbar_theme: gpref("browser.theme.toolbar-theme", "int"),
        dark_reader_enabled: gpref("mail.dark-reader.enabled", "bool"),
    };
} catch(e) { ret.preferences = {error: String(e)}; }

// ── Address book count ────────────────────────────────────────────────────────
try {
    const {MailServices} = ChromeUtils.importESModule("resource:///modules/MailServices.sys.mjs");
    const books = Array.from(MailServices.ab.directories).map(dir => ({
        name: dir.dirName,
        URI: dir.URI,
        contact_count: dir.childCardCount,
    }));
    ret.addressbook = { books };
} catch(e) { ret.addressbook = {books: [], error: String(e)}; }

// ── Custom tags ───────────────────────────────────────────────────────────────
try {
    const allTagPrefs = Services.prefs.getChildList("mailnews.tags.");
    const tagMap = {};
    for (const pref of allTagPrefs) {
        const m = pref.match(/^mailnews\.tags\.(.+)\.(tag|color|ordinal)$/);
        if (!m) continue;
        const [, tagKey, field] = m;
        if (!tagMap[tagKey]) tagMap[tagKey] = { key: tagKey };
        try { tagMap[tagKey][field] = Services.prefs.getStringPref(pref, ""); } catch(e2) {}
    }
    ret.tags = Object.values(tagMap);
} catch(e) { ret.tags = []; ret.tags_error = String(e); }

// ── Message filters ───────────────────────────────────────────────────────────
try {
    const {MailServices} = ChromeUtils.importESModule("resource:///modules/MailServices.sys.mjs");
    ret.filters = [];
    for (const acc of MailServices.accounts.accounts) {
        const srv = acc.incomingServer;
        if (!srv) continue;
        try {
            const fl = srv.getFilterList(null);
            const count = fl.filterCount;
            const items = [];
            for (let i = 0; i < count; i++) {
                const f = fl.getFilterAt(i);
                const terms = [];
                try {
                    const sa = f.searchTerms;
                    for (let j = 0; j < sa.length; j++) {
                        const t = sa[j];
                        const tv = { attrib: t.attrib, op: t.op, booleanAnd: t.booleanAnd };
                        try { tv.str = t.value?.str ?? null; } catch(ve) {}
                        try { tv.age = t.value?.age ?? null; } catch(ve2) {}
                        try { tv.size = t.value?.size ?? null; } catch(ve3) {}
                        terms.push(tv);
                    }
                } catch(te) {}
                const actions = [];
                try {
                    for (let j = 0; j < f.actionCount; j++) {
                        const a = f.getActionAt(j);
                        actions.push({ type: a.type, strValue: a.strValue || null });
                    }
                } catch(ae) {}
                items.push({
                    name: f.filterName,
                    enabled: f.enabled,
                    type: f.filterType,
                    applyToSubfolders: !!f.applyToSubfolders,
                    terms,
                    actions,
                });
            }
            ret.filters.push({ account_key: acc.key, server: srv.hostName, count, items });
        } catch(fe) {
            ret.filters.push({ account_key: acc.key, error: String(fe) });
        }
    }
} catch(e) { ret.filters = []; ret.filters_error = String(e); }

// ── Compose windows ───────────────────────────────────────────────────────────
try {
    const composeWindows = [];
    for (const win of Services.wm.getEnumerator("msgcompose")) {
        const gMsgCompose = win.gMsgCompose;
        const fields = gMsgCompose?.compFields;
        // Detect HTML mode from editor MIME type (useMultipartAlternative is unreliable)
        let isHtml = fields?.useMultipartAlternative ?? null;
        try {
            const editor = gMsgCompose?.editor;
            if (editor) {
                const mime = editor.contentsMIMEType || "";
                isHtml = mime.includes("html");
            }
        } catch(he) {}
        // Body length: try plainTextBody first, fall back to editor body innerHTML length
        let bodyLen = fields?.plainTextBody?.length ?? null;
        if (bodyLen == null || bodyLen === 0) {
            try {
                const editor = gMsgCompose?.editor;
                if (editor?.rootElement) {
                    const html = editor.rootElement.innerHTML || "";
                    bodyLen = html.length;
                }
            } catch(be) {}
        }
        // Attachments — try multiple sources: UI bucket, compFields, bucket items
        const attachments = [];
        try {
            // Source 1: UI attachment bucket (richlistbox)
            const bucket = win.document.getElementById("attachmentBucket");
            if (bucket && bucket.itemCount > 0) {
                for (let k = 0; k < bucket.itemCount; k++) {
                    const item = bucket.getItemAtIndex(k);
                    attachments.push({
                        name: item.getAttribute("name") || item.getAttribute("label") || item.label || null,
                        size: parseInt(item.getAttribute("size") || "0", 10),
                    });
                }
            }
            // Source 2: compFields.attachments data model (always try)
            if (attachments.length === 0) {
                const cfAtts = gMsgCompose?.compFields?.attachments;
                if (cfAtts) {
                    try {
                        // TB 151: try for..of (JS array or iterable)
                        for (const a of cfAtts) {
                            attachments.push({
                                name: a.name || (a.url ? a.url.split("/").pop() : null),
                                size: a.size || 0,
                            });
                        }
                    } catch(iterErr) {
                        // Fallback: nsISimpleEnumerator / nsIArray
                        try {
                            let enumerator = cfAtts;
                            if (cfAtts.enumerate) enumerator = cfAtts.enumerate();
                            while (enumerator.hasMoreElements()) {
                                const a = enumerator.getNext().QueryInterface(Ci.nsIMsgAttachment);
                                attachments.push({
                                    name: a.name || (a.url ? a.url.split("/").pop() : null),
                                    size: a.size || 0,
                                });
                            }
                        } catch(enumErr) {}
                    }
                }
            }
        } catch(ae) {}
        let fromIdentity = null;
        try {
            const id = gMsgCompose?.identity;
            if (id) {
                fromIdentity = {
                    email: id.email || null,
                    fullName: id.fullName || null,
                    key: id.key || null,
                };
            }
        } catch(ie) {}
        composeWindows.push({
            to: fields?.to || null,
            cc: fields?.cc || null,
            bcc: fields?.bcc || null,
            subject: fields?.subject || null,
            body_length: bodyLen,
            is_html: isHtml,
            priority: fields?.priority ?? null,
            attachments: attachments,
            from_identity: fromIdentity,
        });
    }
    ret.compose = { open_count: composeWindows.length, windows: composeWindows };
} catch(e) { ret.compose = {open_count: 0, windows: [], error: String(e)}; }

return ret;
"""


# ── helpers ────────────────────────────────────────────────────────────────────

def _kill_thunderbird() -> None:
    """Kill any running Thunderbird process (best-effort)."""
    if platform.system() == "Darwin":
        subprocess.run(["pkill", "-x", "thunderbird"], capture_output=True)
    else:
        subprocess.run(["pkill", "-x", "thunderbird"], capture_output=True)
    time.sleep(1)


# ── adapter ────────────────────────────────────────────────────────────────────

class ThunderbirdAdapter(Adapter):
    software: ClassVar[str] = "thunderbird"

    def __init__(
        self,
        host: str = _DEFAULT_HOST,
        marionette_port: int = _DEFAULT_MARIONETTE_PORT,
    ):
        self._host = host
        self._port = marionette_port
        self._client: MarionetteClient | None = None

    # ── lifecycle ──────────────────────────────────────────────────────────────

    def connect(self) -> None:
        try:
            client = MarionetteClient(self._host, self._port)
            client.connect()
            # Ensure we're on the main 3pane window
            wins = client._get_windows()
            if wins:
                client._switch_window(wins[0])
            self._client = client
        except MarionetteError as e:
            raise AdapterError(str(e)) from e

    def is_alive(self) -> bool:
        return self._client is not None and self._client.is_alive()

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def launch_if_needed(self, profile_path: str | None = None) -> None:
        """Launch Thunderbird with Marionette if it's not already running.

        If *profile_path* is given and Thunderbird is not already listening on
        the Marionette port, the running instance (if any) is killed first so
        that a fresh instance with the test profile can be started with
        ``--no-remote``.
        """
        if self._check_port():
            if profile_path:
                # A profile was requested but something is already running —
                # kill it so we can start with our own profile.
                _kill_thunderbird()
            else:
                return
        bin_path = _tb_bin()
        cmd = [bin_path, "--marionette", "-remote-allow-system-access"]
        if profile_path:
            cmd += ["--no-remote", "-profile", profile_path]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(30):
            time.sleep(1)
            if self._check_port():
                time.sleep(2)
                return
        raise AdapterError("Thunderbird did not start Marionette within 30s")

    def _check_port(self) -> bool:
        try:
            s = socket.create_connection((self._host, self._port), timeout=1)
            s.close()
            return True
        except (OSError, ConnectionRefusedError):
            return False

    # ── snapshot ───────────────────────────────────────────────────────────────

    def snapshot(self) -> CanonicalState:
        if self._client is None:
            raise AdapterError("not connected — call connect() first")
        try:
            return self._snapshot_inner()
        except MarionetteError as e:
            msg = str(e)
            if any(kw in msg for kw in ("Broken pipe", "EOF", "closed", "reset", "connection")):
                self._reconnect()
                return self._snapshot_inner()
            raise AdapterError(msg) from e

    def _snapshot_inner(self) -> CanonicalState:
        assert self._client is not None
        raw = self._client.execute_script(_PROBE_JS)
        if not isinstance(raw, dict):
            raise AdapterError(f"Probe returned unexpected type: {type(raw)}")

        probe_errors: list[str] = []
        for key in ("accounts_error", "folders_error", "tabs_error", "tags_error", "filters_error", "smtp_servers_error"):
            if key in raw:
                probe_errors.append(f"{key}: {raw[key]}")

        app = raw.get("app") or {}
        win = raw.get("window") or {}
        accounts = raw.get("accounts") or []
        folders = raw.get("folders") or []
        tabs = raw.get("tabs") or {}
        prefs = raw.get("preferences") or {}
        ab = raw.get("addressbook") or {}
        compose = raw.get("compose") or {}
        pane_layout = raw.get("pane_layout")
        selected_folder = raw.get("selected_folder")
        active_space = raw.get("active_space")
        tags = raw.get("tags") or []
        filters = raw.get("filters") or []
        smtp_servers = raw.get("smtp_servers") or []
        view_state = raw.get("view_state")

        return CanonicalState.new(
            self.software,
            meta=Meta(
                software=self.software,
                app_version=app.get("version"),
                window_title=None,
            ),
            state={
                "app": {
                    "version": app.get("version"),
                    "platform_version": app.get("platformVersion"),
                    "build_id": app.get("appBuildID"),
                    "name": app.get("name"),
                    "window": {
                        "width": win.get("width"),
                        "height": win.get("height"),
                        "x": win.get("x"),
                        "y": win.get("y"),
                        "fullscreen": win.get("fullscreen"),
                        "maximized": win.get("maximized"),
                    },
                },
                "accounts": accounts,
                "folders": folders,
                "ui": {
                    "tab_count": tabs.get("count", 0),
                    "current_tab_mode": tabs.get("current_mode"),
                    "current_tab_title": tabs.get("current_title"),
                    "all_tabs": tabs.get("all_tabs", []),
                    "active_space": active_space,
                    "pane_layout": pane_layout or {
                        "folder_pane_visible": None,
                        "message_pane_visible": None,
                        "thread_pane_visible": None,
                    },
                    "selected_folder": selected_folder,
                },
                "preferences": prefs,
                "addressbook": {
                    "books": ab.get("books", []),
                },
                "compose": {
                    "open_count": compose.get("open_count", 0),
                    "windows": compose.get("windows", []),
                },
                "tags": tags,
                "filters": filters,
                "smtp_servers": smtp_servers,
                "view_state": view_state,
            },
            raw=None,
            extra={"probe_errors": probe_errors},
        )

    def _reconnect(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

        for _ in range(10):
            time.sleep(0.5)
            if not self._check_port():
                continue
            try:
                client = MarionetteClient(self._host, self._port)
                client.connect()
                wins = client._get_windows()
                if wins:
                    client._switch_window(wins[0])
                self._client = client
                return
            except MarionetteError:
                pass
        raise AdapterError("Thunderbird Marionette did not reappear within 5s")

    def execute_script(self, script: str) -> dict:
        """Run arbitrary JS in chrome context and return the result (for pass code)."""
        if self._client is None:
            raise AdapterError("not connected")
        return self._client.execute_script(script)
