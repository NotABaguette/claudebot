-- Custom models (Settings -> Models): any OpenAI- or Anthropic-compatible endpoint, its key sealed in the vault,
-- and which of them each team uses for its Fast, Build and Deep tiers, its verifier and its embeddings.
CREATE TABLE IF NOT EXISTS custom_models (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  kind TEXT NOT NULL,            -- openai | anthropic
  base_url TEXT NOT NULL,
  model TEXT NOT NULL,           -- the endpoint's own model id
  key_enc TEXT,                  -- sealed (vault.ts); never returned
  created_at TEXT NOT NULL,
  tested_at TEXT,
  test_ok INTEGER,
  test_note TEXT
);
CREATE TABLE IF NOT EXISTS team_models (
  chat_id TEXT NOT NULL,
  role TEXT NOT NULL,            -- fast | build | deep | verifier | embedding
  model_id TEXT NOT NULL REFERENCES custom_models(id) ON DELETE CASCADE,
  PRIMARY KEY (chat_id, role)
);
