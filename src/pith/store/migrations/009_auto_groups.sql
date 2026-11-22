-- Who made a Home group: the user, or Pith (model-named / rule-named). Auto-grouping only ever adds to
-- groups it made itself. A user edit flips a group to 'user'.
ALTER TABLE desk_groups ADD COLUMN created_by TEXT NOT NULL DEFAULT 'user'
  CHECK (created_by IN ('user','model','rule'));
-- auto_loose: loose-note count after the last auto run (rate limit). last_auto: JSON snapshot taken before
-- the last auto run {revision (after it), groups (before it)}, so one click can undo it.
ALTER TABLE desk_state ADD COLUMN auto_loose INTEGER NOT NULL DEFAULT 0;
ALTER TABLE desk_state ADD COLUMN last_auto TEXT;
