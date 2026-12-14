-- Typed durable memory (facts.ts, docs/MEMORY.md): what bots and the owner remember, by kind and scope.
CREATE TABLE IF NOT EXISTS memory_facts (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,            -- profile | behavior | workstream | world
  scope TEXT NOT NULL,           -- user | team | bot
  owner TEXT NOT NULL,           -- user: a person key ("owner", "nc:<id>"); team: chat id; bot: bot id
  subject TEXT,                  -- workstream: the project; world: the entity's name
  entity_type TEXT,              -- world: person | org | place | other
  text TEXT NOT NULL,
  happened_on TEXT,              -- a workstream decision's date (YYYY-MM-DD)
  source TEXT NOT NULL,          -- who wrote it: user | bot:<id>
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  vec TEXT,                      -- embedding (JSON), from the team's "embedding" model when one is set
  vec_model TEXT
);
CREATE INDEX IF NOT EXISTS memory_facts_scope ON memory_facts(scope, owner);
