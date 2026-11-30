-- Was the notes model really used for this item? NULL = yes (or none was configured).
-- 'pending' = a model is configured but did not run (down, model missing); heal re-runs it when it is back.
-- 'failed'  = the model was up but gave nothing usable; heal retries a few times (model_tries), then it stays
--             flagged for the user to retry by hand.
ALTER TABLE inbox_items ADD COLUMN model_state TEXT CHECK (model_state IN ('pending','failed'));
ALTER TABLE inbox_items ADD COLUMN model_note TEXT;
ALTER TABLE inbox_items ADD COLUMN model_tries INTEGER NOT NULL DEFAULT 0;
CREATE INDEX ix_inbox_model_state ON inbox_items(model_state) WHERE model_state IS NOT NULL;
-- items saved before this was tracked whose note came from a fallback (sentence picker, links only)
UPDATE inbox_items SET model_state='pending', model_note='saved before the model step was tracked; the note was made without the model'
  WHERE status='processed' AND duplicate_of IS NULL AND source_id IN (
    SELECT source_id FROM knowledge_items
    WHERE deleted_at IS NULL AND (extracted_by LIKE 'heuristic%' OR extracted_by LIKE 'links:%'));
