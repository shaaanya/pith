-- Connectors: inbox_items.status gains 'routed' (a CHECK cannot be altered, so the table is rebuilt
-- through a stash copy; deferred FKs let jobs/events/external_ids keep pointing at it), plus the
-- deliveries table and the per-job attempt limit and delivery link on jobs.
PRAGMA defer_foreign_keys=ON;
CREATE TABLE inbox_stash AS SELECT * FROM inbox_items;
DROP TABLE inbox_items;
CREATE TABLE inbox_items (
  id TEXT PRIMARY KEY,
  adapter TEXT NOT NULL,
  platform TEXT,
  submitted_at TEXT NOT NULL,
  kind_hint TEXT,
  content_type TEXT,
  payload_text TEXT,
  blob_sha256 TEXT,
  original_filename TEXT,
  mime TEXT,
  canonical_url TEXT,
  user_context TEXT,
  status TEXT NOT NULL CHECK (status IN ('new','pending','processing','processed','failed','needs_clarification','routed')),
  error TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  duplicate_of TEXT REFERENCES inbox_items(id),
  source_id TEXT,
  updated_at TEXT NOT NULL,
  external_id TEXT,
  user_note TEXT
);
INSERT INTO inbox_items (id, adapter, platform, submitted_at, kind_hint, content_type, payload_text,
  blob_sha256, original_filename, mime, canonical_url, user_context, status, error, attempts,
  duplicate_of, source_id, updated_at, external_id, user_note)
SELECT id, adapter, platform, submitted_at, kind_hint, content_type, payload_text,
  blob_sha256, original_filename, mime, canonical_url, user_context, status, error, attempts,
  duplicate_of, source_id, updated_at, external_id, user_note FROM inbox_stash;
DROP TABLE inbox_stash;
CREATE UNIQUE INDEX ux_inbox_canonical_url ON inbox_items(canonical_url)
  WHERE canonical_url IS NOT NULL AND duplicate_of IS NULL;
CREATE INDEX ix_inbox_status ON inbox_items(status);
CREATE INDEX ix_inbox_blob ON inbox_items(blob_sha256);
CREATE UNIQUE INDEX ux_inbox_external ON inbox_items(adapter, external_id)
  WHERE external_id IS NOT NULL;
CREATE TABLE deliveries (
  id TEXT PRIMARY KEY,
  inbox_id TEXT NOT NULL REFERENCES inbox_items(id),
  connector TEXT NOT NULL,
  event TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','running','done','failed')),
  attempts INTEGER NOT NULL DEFAULT 0,
  detail TEXT,
  data TEXT,
  dedupe_key TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (connector, dedupe_key)
);
CREATE INDEX ix_deliveries_inbox ON deliveries(inbox_id);
ALTER TABLE jobs ADD COLUMN delivery_id TEXT REFERENCES deliveries(id);
ALTER TABLE jobs ADD COLUMN max_attempts INTEGER
