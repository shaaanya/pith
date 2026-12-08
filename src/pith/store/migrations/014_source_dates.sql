-- Dates a source states about itself (published, modified), each with a precision and where it was
-- read from. NULL when the source gave none. Saved and retrieved dates already exist (inbox
-- submitted_at, sources.fetched_at) and are not duplicated here.
ALTER TABLE sources ADD COLUMN dates_json TEXT;
