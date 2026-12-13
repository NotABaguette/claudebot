-- The team's task board, on top of the list of open work (todos): a stage of its own, a markdown body any bot
-- can resume the task from (line 1 is the status people see), what will wake a queued task, and the question
-- a task in review waits on. status stays the coarse open | waiting | done | dropped the rest of the server uses.
ALTER TABLE todos ADD COLUMN stage TEXT;      -- queued | in_progress | for_review | done | canceled
ALTER TABLE todos ADD COLUMN body TEXT;       -- markdown; line 1 is a one-line status
ALTER TABLE todos ADD COLUMN wake TEXT;       -- queued: the outside event that will wake it
ALTER TABLE todos ADD COLUMN question TEXT;   -- for_review: JSON {question, options, recommended}
UPDATE todos SET stage = CASE status
  WHEN 'waiting' THEN 'for_review'
  WHEN 'done' THEN 'done'
  WHEN 'dropped' THEN 'canceled'
  ELSE CASE WHEN run_id IS NULL THEN 'queued' ELSE 'in_progress' END
END WHERE stage IS NULL;
CREATE INDEX IF NOT EXISTS todos_stage ON todos(chat_id, stage);
