-- Pictures kept from a video source: step stills (several, in time order) or one cover still. The image
-- itself is a blob; `t` is seconds into the video; `origin` is where the caption came from ('ocr',
-- 'speech' or ''). A still the user removes stays as a row with removed=1 so a reprocess does not bring
-- it back. All rows and blobs of a source go when its notes are deleted.
CREATE TABLE source_stills (
  id INTEGER PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES sources(id),
  t REAL NOT NULL,
  blob_sha256 TEXT NOT NULL,
  caption TEXT NOT NULL DEFAULT '',
  origin TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'step',
  pos INTEGER NOT NULL,
  removed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX ix_source_stills_source ON source_stills(source_id, pos);
CREATE INDEX ix_source_stills_blob ON source_stills(blob_sha256);
