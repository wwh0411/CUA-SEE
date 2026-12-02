"""
Zotero adapter.

Zotero is a Mozilla/Gecko XUL application. It does not expose a CDP-style
debug endpoint, but every piece of persistent state — every library item,
collection, tag, attachment, annotation, and the type/field metadata — is
written to a SQLite database at:

    ~/Zotero/zotero.sqlite                 (default profile data dir)

Zotero uses WAL journaling (resource/schema/userdata.sql is the canonical
schema source), so we open this file in read-only mode and read alongside
the live process without taking a write lock. Schema reference points used:

  - items / itemData / itemDataValues  → items + their typed fields
  - itemTypes / itemTypesCombined      → typeName per item
  - itemAttachments                    → child attachments (PDFs, snapshots)
  - itemAnnotations                    → highlights / notes on PDFs
  - tags / itemTags                    → tagging
  - collections / collectionItems      → library hierarchy

In addition the adapter optionally probes Zotero's built-in HTTP server
(defaults/preferences/zotero.js:159 → `extensions.zotero.httpServer.port =
23119`) for two pieces of volatile UI state that aren't in the DB:

  - `/connector/ping`            → is Zotero alive?
  - `/connector/getSelectedCollection` → which collection the user is on

If the HTTP server is unreachable we still produce a valid snapshot — the
volatile fields just come back as None.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta
from ..core.transports.sqlite_ro import SqliteRoClient, SqliteRoError


DEFAULT_DB_PATHS = [
    "~/Zotero/zotero.sqlite",
    "~/Library/Application Support/Zotero/Profiles",  # macOS profile dir scan handled below
    "~/.zotero/zotero.sqlite",
]
DEFAULT_HTTP_PORT = 23119


def _find_default_db() -> str | None:
    for p in DEFAULT_DB_PATHS:
        full = os.path.expanduser(p)
        if os.path.isfile(full):
            return full
        if os.path.isdir(full):
            # Mozilla profile dir layout: <prof>/<profile.xxx>/zotero.sqlite
            for root, _dirs, files in os.walk(full):
                if "zotero.sqlite" in files:
                    return os.path.join(root, "zotero.sqlite")
    return None


class ZoteroAdapter(Adapter):
    software: ClassVar[str] = "zotero"

    def __init__(self, db_path: str | None = None, *,
                 http_port: int | None = DEFAULT_HTTP_PORT,
                 snapshot_db: bool = False):
        """
        Args:
          db_path:   path to zotero.sqlite. If None, auto-discover.
          http_port: Zotero's HTTP server port for volatile probes; pass None
                     to skip the HTTP probe entirely.
          snapshot_db: copy the sqlite file to a temp location at connect
                     time before reading (use only if WAL mode is disabled).
        """
        self.db_path = db_path
        self.http_port = http_port
        self.snapshot_db = snapshot_db
        self._client: SqliteRoClient | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> None:
        path = self.db_path or _find_default_db()
        if not path:
            raise AdapterError(
                "could not locate zotero.sqlite — pass db_path= explicitly "
                "or ensure Zotero has been launched at least once")
        self.db_path = path
        try:
            self._client = SqliteRoClient(path, snapshot=self.snapshot_db).connect()
        except SqliteRoError as e:
            raise AdapterError(str(e)) from e

    def is_alive(self) -> bool:
        return self._client is not None and self._client.is_alive()

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    # ── snapshot ──────────────────────────────────────────────────────────

    def snapshot(self) -> CanonicalState:
        if self._client is None:
            raise AdapterError("not connected — call connect() first")
        c = self._client

        version = c.query_scalar(
            "SELECT value FROM settings WHERE setting='lastViewedFolder' LIMIT 1") \
            if "settings" in c.tables() else None
        schema_ver = c.query_scalar(
            "SELECT version FROM version WHERE schema='userdata' LIMIT 1")

        items = self._query_items(c)
        collections = self._query_collections(c)
        tags = self._query_tags(c)
        attachments = self._query_attachments(c)
        annotations = self._query_annotations(c)

        volatile, http_error = self._probe_http()

        # Resolve a "current item" hint from the HTTP probe if available
        sel_collection_key = (volatile or {}).get("selected_collection_key")
        sel_collection = next(
            (col for col in collections if col["key"] == sel_collection_key),
            None) if sel_collection_key else None

        meta = Meta(
            software=self.software,
            app_version=f"userdata-schema-{schema_ver}" if schema_ver else None,
            window_title=None,
            filename=os.path.basename(self.db_path or ""),
            modified=None,
        )

        state = {
            "library": {
                "item_count":       len(items),
                "collection_count": len(collections),
                "tag_count":        len(tags),
                "attachment_count": len(attachments),
                "annotation_count": len(annotations),
            },
            "items":       items,
            "collections": collections,
            "tags":        tags,
            "attachments": attachments,
            "annotations": annotations,
            "selection": {
                "collection_key":  sel_collection_key,
                "collection_name": sel_collection["name"] if sel_collection else None,
            },
            "app": {
                "db_path":          self.db_path,
                "alive_via_http":   bool(volatile and volatile.get("alive")),
                "user_settings":    version,
            },
        }

        extra = {"db_path": self.db_path}
        if http_error:
            extra["http_error"] = http_error

        return CanonicalState.new(self.software, meta=meta, state=state,
                                  raw=None, extra=extra)

    # ── queries ───────────────────────────────────────────────────────────

    def _query_items(self, c: SqliteRoClient) -> list[dict]:
        # itemTypesCombined is a view over itemTypes that includes custom types.
        # We left-join in case an installation hasn't populated it.
        rows = c.query("""
            SELECT  i.itemID            AS id,
                    i.key               AS key,
                    it.typeName         AS type,
                    i.libraryID         AS library_id,
                    i.dateAdded         AS date_added,
                    i.dateModified      AS date_modified,
                    EXISTS (SELECT 1 FROM deletedItems d WHERE d.itemID = i.itemID) AS deleted
            FROM items i
            JOIN itemTypesCombined it ON it.itemTypeID = i.itemTypeID
            WHERE i.itemID NOT IN (SELECT itemID FROM itemAttachments WHERE parentItemID IS NOT NULL)
              AND i.itemID NOT IN (SELECT itemID FROM itemAnnotations)
              AND i.itemID NOT IN (SELECT itemID FROM itemNotes WHERE parentItemID IS NOT NULL)
            ORDER BY i.dateModified DESC
            LIMIT 5000
        """)
        if not rows:
            return []

        # Pull all (itemID, fieldName, value) for our item set in one query.
        # We avoid an IN(...) over 5000 rows by using a temporary CTE.
        ids = [r["id"] for r in rows]
        placeholders = ",".join("?" * len(ids))
        fields = c.query(f"""
            SELECT id.itemID AS id, f.fieldName AS field, v.value AS value
            FROM itemData id
            JOIN fields f ON f.fieldID = id.fieldID
            JOIN itemDataValues v ON v.valueID = id.valueID
            WHERE id.itemID IN ({placeholders})
        """, tuple(ids))
        tag_links = c.query(f"""
            SELECT it.itemID AS id, t.name AS name
            FROM itemTags it JOIN tags t ON t.tagID = it.tagID
            WHERE it.itemID IN ({placeholders})
        """, tuple(ids))
        coll_links = c.query(f"""
            SELECT ci.itemID AS id, c.key AS coll_key, c.collectionName AS coll_name
            FROM collectionItems ci JOIN collections c ON c.collectionID = ci.collectionID
            WHERE ci.itemID IN ({placeholders})
        """, tuple(ids))

        by_id: dict[int, dict] = {}
        for r in rows:
            by_id[r["id"]] = {
                "id":   r["id"],
                "key":  r["key"],
                "type": r["type"],
                "library_id":    r["library_id"],
                "date_added":    r["date_added"],
                "date_modified": r["date_modified"],
                "deleted":       bool(r["deleted"]),
                "fields": {},
                "tags":   [],
                "collections": [],
            }
        for f in fields:
            d = by_id.get(f["id"])
            if d is not None:
                d["fields"][f["field"]] = f["value"]
        for t in tag_links:
            d = by_id.get(t["id"])
            if d is not None:
                d["tags"].append(t["name"])
        for cl in coll_links:
            d = by_id.get(cl["id"])
            if d is not None:
                d["collections"].append(
                    {"key": cl["coll_key"], "name": cl["coll_name"]})
        return list(by_id.values())

    def _query_collections(self, c: SqliteRoClient) -> list[dict]:
        return c.query("""
            SELECT  collectionID            AS id,
                    key                     AS key,
                    collectionName          AS name,
                    parentCollectionID      AS parent_id,
                    libraryID               AS library_id,
                    clientDateModified      AS date_modified
            FROM collections
            ORDER BY parent_id IS NULL DESC, name
        """)

    def _query_tags(self, c: SqliteRoClient) -> list[dict]:
        return c.query("""
            SELECT  t.tagID AS id,
                    t.name  AS name,
                    COUNT(it.itemID) AS use_count
            FROM tags t
            LEFT JOIN itemTags it ON it.tagID = t.tagID
            GROUP BY t.tagID, t.name
            ORDER BY t.name
        """)

    def _query_attachments(self, c: SqliteRoClient) -> list[dict]:
        return c.query("""
            SELECT  a.itemID         AS id,
                    a.parentItemID   AS parent_id,
                    a.linkMode       AS link_mode,
                    a.contentType    AS content_type,
                    a.path           AS path,
                    i.key            AS key,
                    i.dateModified   AS date_modified
            FROM itemAttachments a
            JOIN items i ON i.itemID = a.itemID
            ORDER BY a.parentItemID, a.itemID
        """)

    def _query_annotations(self, c: SqliteRoClient) -> list[dict]:
        return c.query("""
            SELECT  an.itemID       AS id,
                    an.parentItemID AS parent_id,
                    an.type         AS type_code,
                    CASE an.type
                        WHEN 1 THEN 'highlight'
                        WHEN 2 THEN 'note'
                        WHEN 3 THEN 'image'
                        WHEN 4 THEN 'ink'
                        WHEN 5 THEN 'underline'
                        WHEN 6 THEN 'text'
                        ELSE 'unknown'
                    END AS type,
                    an.text         AS text,
                    an.comment      AS comment,
                    an.color        AS color,
                    an.pageLabel    AS page_label,
                    i.key           AS key,
                    i.dateModified  AS date_modified
            FROM itemAnnotations an
            JOIN items i ON i.itemID = an.itemID
            ORDER BY an.parentItemID, an.itemID
        """)

    # ── HTTP probe ────────────────────────────────────────────────────────

    def _probe_http(self) -> tuple[dict | None, str | None]:
        if not self.http_port:
            return None, None
        base = f"http://127.0.0.1:{self.http_port}"
        out: dict = {"alive": False, "selected_collection_key": None,
                     "selected_collection_name": None}
        try:
            # /connector/ping is the cheapest "are you alive" endpoint;
            # returns HTML 200 when up.
            with urllib.request.urlopen(base + "/connector/ping", timeout=1.5) as r:
                out["alive"] = (r.status == 200)
        except (urllib.error.URLError, OSError) as e:
            return None, f"ping: {e}"

        try:
            req = urllib.request.Request(
                base + "/connector/getSelectedCollection",
                headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=1.5) as r:
                body = json.loads(r.read().decode("utf-8"))
                out["selected_collection_key"]  = body.get("id")
                out["selected_collection_name"] = body.get("name")
        except (urllib.error.URLError, json.JSONDecodeError, OSError, UnicodeDecodeError):
            pass  # endpoint is optional — Zotero only returns JSON for connector clients
        return out, None
