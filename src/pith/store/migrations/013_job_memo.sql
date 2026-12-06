-- Paid model replies of a job in flight, so a retry of the same job does not pay twice.
-- Rows are removed when the job finishes; stale ones are pruned on worker start.
CREATE TABLE job_memo (
  job_id TEXT NOT NULL,
  key TEXT NOT NULL,
  value TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (job_id, key)
);
