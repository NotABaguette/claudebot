-- Who answered an approval: the user, or the reviewer (reviewer.ts) when Auto review is on.
ALTER TABLE approvals ADD COLUMN decided_by TEXT;
