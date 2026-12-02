# Zotero State Catalog

Zotero is a Mozilla/Gecko XUL app with no CDP endpoint and no IPC server
suitable for state introspection. Every piece of persistent library state,
however, is in a SQLite database — Zotero ships the canonical schema as
`resource/schema/userdata.sql` in the source tree, and uses WAL journaling
so external readers can open the database in read-only mode while Zotero is
running.

The adapter reads `~/Zotero/zotero.sqlite` (auto-discovered, override with
`db_path=`) plus does one cheap HTTP ping to Zotero's built-in HTTP server
on port 23119 (default per `defaults/preferences/zotero.js:159`) to pick up
the only volatile state we care about — which collection is currently
selected in the Zotero pane.

If the HTTP server is unreachable, the snapshot is still produced; the
volatile fields just come back as `None`.

---

## Snapshot shape

```
CanonicalState
├── meta
│   ├── software : "zotero"
│   ├── app_version : "userdata-schema-N"      schema version from `version`
│   ├── filename : "zotero.sqlite"             basename of the db path
│   └── modified : null                        not applicable to a multi-row store
├── state
│   ├── library      : { counts ... }
│   ├── items        : [ { ... } ]
│   ├── collections  : [ { ... } ]
│   ├── tags         : [ { name, use_count, ... } ]
│   ├── attachments  : [ { ... } ]
│   ├── annotations  : [ { ... } ]
│   ├── selection    : { collection_key, collection_name }   from HTTP probe
│   └── app          : { db_path, alive_via_http }
├── raw  : null                                Zotero has no single-blob save form
└── extra
    ├── db_path : str                         absolute path actually opened
    └── http_error : str?                     present if HTTP probe failed
```

`raw` is intentionally `None`: there is no single serializable blob in
Zotero's storage. Anyone needing byte-level access has the DB path in
`extra.db_path`.

## `state.library`

| Field             | Source                              | Notes |
|-------------------|--------------------------------------|-------|
| `item_count`      | `len(state.items)`                  | excludes child notes/attachments/annotations |
| `collection_count`| `len(state.collections)`            | |
| `tag_count`       | `len(state.tags)`                   | |
| `attachment_count`| `len(state.attachments)`            | |
| `annotation_count`| `len(state.annotations)`            | |

## `state.items`

Top-level items only — child attachments / annotations / child notes are in
their own arrays. Up to 5000 most-recent items.

| Field           | Source SQL                                       | Type         | Notes |
|-----------------|---------------------------------------------------|--------------|-------|
| `id`            | `items.itemID`                                    | int          | local DB id |
| `key`           | `items.key`                                       | str          | sync key (8-char) |
| `type`          | `itemTypesCombined.typeName`                      | str          | e.g. `journalArticle`, `book`, `note` |
| `library_id`    | `items.libraryID`                                 | int          | 1 = personal, >1 = group |
| `date_added`    | `items.dateAdded`                                 | iso str      | |
| `date_modified` | `items.dateModified`                              | iso str      | |
| `deleted`       | `deletedItems` membership                         | bool         | true ⇔ item is in trash |
| `fields`        | `itemData × fields × itemDataValues`              | dict[str,str]| keyed by Zotero field name (`title`, `extra`, `DOI`, ...) |
| `tags`          | `itemTags × tags`                                 | list[str]    | tag names attached to this item |
| `collections`   | `collectionItems × collections`                   | list[{key,name}] | every collection this item is in |

## `state.collections`

| Field           | Source SQL                  | Notes |
|-----------------|-----------------------------|-------|
| `id`            | `collections.collectionID`  | |
| `key`           | `collections.key`           | |
| `name`          | `collections.collectionName`| |
| `parent_id`     | `collections.parentCollectionID` | null = top-level |
| `library_id`    | `collections.libraryID`     | |
| `date_modified` | `collections.clientDateModified` | |

## `state.tags`

| Field       | Source SQL                       | Notes |
|-------------|----------------------------------|-------|
| `id`        | `tags.tagID`                     | |
| `name`      | `tags.name`                      | |
| `use_count` | `COUNT(itemTags.itemID)`         | how many items carry this tag |

## `state.attachments`

| Field          | Source SQL                          | Notes |
|----------------|-------------------------------------|-------|
| `id`           | `itemAttachments.itemID`            | |
| `parent_id`    | `itemAttachments.parentItemID`      | the item this attachment is a child of |
| `link_mode`    | `itemAttachments.linkMode`          | 0=imported_file, 1=imported_url, 2=linked_file, 3=linked_url |
| `content_type` | `itemAttachments.contentType`      | e.g. `application/pdf`, `text/html` |
| `path`         | `itemAttachments.path`              | relative storage path or absolute |
| `key`          | `items.key`                         | |
| `date_modified`| `items.dateModified`                | |

## `state.annotations`

| Field          | Source SQL                       | Notes |
|----------------|----------------------------------|-------|
| `id`           | `itemAnnotations.itemID`         | |
| `parent_id`    | `itemAnnotations.parentItemID`   | the PDF/EPUB attachment |
| `type_code`    | `itemAnnotations.type`           | raw integer |
| `type`         | derived                          | `highlight`/`note`/`image`/`ink`/`underline`/`text` |
| `text`         | `itemAnnotations.text`           | the highlighted/annotated text |
| `comment`      | `itemAnnotations.comment`        | user's added comment |
| `color`        | `itemAnnotations.color`          | hex like `#ffd400` |
| `page_label`   | `itemAnnotations.pageLabel`      | |

## `state.selection`

Filled from Zotero's HTTP server `/connector/getSelectedCollection`. If the
server is off or doesn't return JSON, both fields are `None`.

---

## Task patterns → fields

| Task type                                          | Fields |
|----------------------------------------------------|--------|
| "add a new item with title X"                      | `items[].fields.title`, `items[].type`, `items[].deleted` |
| "set the Extra field of item X"                    | `items[].fields.extra` |
| "set the DOI / URL / publisher of item X"          | `items[].fields.DOI`, `.url`, `.publisher` |
| "tag item X with Y"                                | `items[].tags` |
| "create a collection named Y"                      | `collections[].name` |
| "move item X to collection Y"                      | `items[].collections[].key`, cross-ref `collections` |
| "delete item X"                                    | `items[].deleted` |
| "add a yellow highlight to a PDF"                  | `annotations[].type`, `.color`, `.parent_id` ⇄ `attachments[].id` |
| "verify a PDF attachment exists for item X"        | `attachments[].parent_id`, `.content_type` |
| "count how many notes are under item X"            | not currently exposed — see "NOT captured" |

---

## What is NOT captured

- **Child notes** (`itemNotes` table). The adapter filters them out of the
  top-level `state.items` list and does not emit a separate `notes` array.
  Add `_query_notes()` if a task needs them.
- **Open reader windows / current PDF page / scroll position.** Zotero's
  built-in PDF reader holds these in JS memory only; there is no DB row.
- **Open tabs in the main pane / selected item.** `/connector/...` exposes
  selected collection but not selected item; would need a custom plugin
  surface (the OSGym monitor plugin path).
- **Sync / cloud state.** Local DB only — `syncState` integer is omitted
  from the adapter view.
- **Word/LibreOffice integration cite state.** That uses a separate IPC
  channel (`server_integration.js`) — not the library DB.

## How to extend

To pull additional fields, edit:
- a new `_query_*` method on `ZoteroAdapter` for any other table (notes,
  groups, saved searches), and
- the namespace it goes under in `snapshot()`.

For more reader/UI state, write a small Zotero plugin that exposes the
state over the existing HTTP server (the bootstrap plugin under
`scripts/zotero_monitor_plugin/` is the existing pattern); the adapter
already does one HTTP probe and can be extended with more.
