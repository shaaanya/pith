-- "Remind me on a date": when the user asked to see a note or an entry again, and when Pith last
-- brought it back (so a reminder is sent once; cleared whenever the date changes or it is un-done).
ALTER TABLE note_state ADD COLUMN remind_at TEXT;
ALTER TABLE note_state ADD COLUMN reminded_at TEXT;
ALTER TABLE entries ADD COLUMN remind_at TEXT;
ALTER TABLE entries ADD COLUMN reminded_at TEXT;
CREATE INDEX ix_note_state_remind_at ON note_state(remind_at) WHERE remind_at IS NOT NULL;
CREATE INDEX ix_entries_remind_at ON entries(remind_at) WHERE remind_at IS NOT NULL;
