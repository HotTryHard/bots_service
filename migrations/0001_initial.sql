CREATE SCHEMA IF NOT EXISTS bots;

CREATE TABLE IF NOT EXISTS bots.bots (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL,
    name       VARCHAR NOT NULL,
    model_type VARCHAR NOT NULL,  -- fasttext | bert
    api_key    UUID NOT NULL DEFAULT gen_random_uuid(),
    created_at TIMESTAMP DEFAULT now(),
    updated_at TIMESTAMP DEFAULT now()
);

-- Две строки на каждого бота: target = production | test
-- dataset_path — путь к датасету в YCS
-- job_id       — job_id последнего обучения,
--                по нему находим model_{job_id}.bin в YCS
CREATE TABLE IF NOT EXISTS bots.bot_builds (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    bot_id       UUID NOT NULL REFERENCES bots.bots(id) ON DELETE CASCADE,
    target       VARCHAR NOT NULL,        -- production | test
    dataset_path VARCHAR,
    job_id       UUID,
    status       VARCHAR NOT NULL DEFAULT 'untrained',
    -- untrained | training | ready | failed
    updated_at   TIMESTAMP DEFAULT now(),
    UNIQUE (bot_id, target)
);

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'bots'
          AND table_name   = 'bots'
          AND column_name  = 'user_id'
    ) THEN
        CREATE INDEX IF NOT EXISTS idx_bots_user_id ON bots.bots(user_id);
    END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS idx_bot_builds_bot_id
    ON bots.bot_builds(bot_id);