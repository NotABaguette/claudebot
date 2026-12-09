-- Persistent-agent runtime: a run queue that survives restarts, a spend ledger for caps, and an audit log.
ALTER TABLE runs ADD COLUMN priority INTEGER NOT NULL DEFAULT 0;  -- 0 interactive, 1 event, 2 scheduled
ALTER TABLE runs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;  -- restarts survived (resumed from its session)
ALTER TABLE runs ADD COLUMN input TEXT;                           -- {prompt, deliverable, budget, restarted}
ALTER TABLE runs ADD COLUMN trigger_id TEXT;
ALTER TABLE runs ADD COLUMN score REAL;
ALTER TABLE runs ADD COLUMN flags TEXT;
ALTER TABLE runs ADD COLUMN outcome TEXT;
CREATE INDEX IF NOT EXISTS runs_status ON runs(status);

-- Every model call the server makes or forwards, priced. notional = 1 for subscription runs (not real money).
CREATE TABLE IF NOT EXISTS spend (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  source TEXT NOT NULL,          -- chat | run | loop | coach | rubric | server ...
  run_id TEXT,
  chat_id TEXT,
  model TEXT,
  usd REAL NOT NULL,
  notional INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS spend_at ON spend(at);

-- What happened and who did it. Never secret values.
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  actor TEXT NOT NULL,           -- app | bot:<name> | routine:<id> | trigger:<id> | system
  action TEXT NOT NULL,
  target TEXT,
  detail TEXT,
  run_id TEXT
);
CREATE INDEX IF NOT EXISTS audit_at ON audit(at);
