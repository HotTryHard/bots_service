ALTER TABLE bots.bots RENAME COLUMN user_id TO owner_id;

DROP INDEX IF EXISTS bots.idx_bots_user_id;
CREATE INDEX IF NOT EXISTS idx_bots_owner_id ON bots.bots(owner_id);
