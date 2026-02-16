DO
$$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'bots'
          AND table_name   = 'bot_builds'
          AND column_name  = 'job_id'
    ) THEN
        ALTER TABLE bots.bot_builds RENAME COLUMN job_id TO version_id;
    END IF;
END;
$$;

ALTER TABLE bots.bot_builds ADD COLUMN IF NOT EXISTS settings JSONB;
