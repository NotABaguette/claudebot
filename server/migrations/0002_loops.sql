-- Loop mode: a Master drives worker bots in loops until a goal is met (or a cap is hit).
-- The run itself is a row in runs (kind = 'loop'); this row holds the loop's state.
CREATE TABLE IF NOT EXISTS loops (
  run_id TEXT PRIMARY KEY,
  goal TEXT NOT NULL,
  max_loops INTEGER NOT NULL,
  budget_usd REAL NOT NULL,
  loop_no INTEGER NOT NULL DEFAULT 0,      -- loops started so far
  spent_usd REAL NOT NULL DEFAULT 0,       -- workers + Master
  checklist TEXT NOT NULL DEFAULT '[]',    -- [{item, done, evidence}], written by the Master up front
  next TEXT,                               -- the Master's plan for the next loop: {assign, directions, note}
  history TEXT NOT NULL DEFAULT '[]',      -- [{n, assessment, results:[{bot, status, report}]}]
  sessions TEXT NOT NULL DEFAULT '{}',     -- worker key -> agent session id, so workers keep context across loops
  steers TEXT NOT NULL DEFAULT '[]',       -- the user's steers not yet seen by the Master
  paused INTEGER NOT NULL DEFAULT 0
);
