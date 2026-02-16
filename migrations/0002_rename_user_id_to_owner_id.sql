DO
$$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'bots'
          AND table_name   = 'bots'
          AND column_name  = 'user_id'
    ) THEN
        ALTER TABLE bots.bots RENAME COLUMN user_id TO owner_id;
    END IF;
END;
$$;

DROP INDEX IF EXISTS bots.idx_bots_user_id;
CREATE INDEX IF NOT EXISTS idx_bots_owner_id ON bots.bots(owner_id);
