-- Which chat bot started a background run. NULL for the user's own runs, schedules, triggers, loop mode and
-- practice sessions. A run a bot started is one the bot is told about, and woken for, when it ends.
ALTER TABLE runs ADD COLUMN started_by TEXT;
