-- Retry and edit in chat: entries after the point a thread is rewound to are hidden, not deleted, so feedback,
-- Telegram links and attachments that point at them still resolve, and sequence numbers are never reused.
ALTER TABLE lane_entries ADD COLUMN cut_at TEXT;
