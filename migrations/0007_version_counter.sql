-- Добавляем счётчик версий на бота (атомарный инкремент при старте обучения)
ALTER TABLE bots.bots ADD COLUMN IF NOT EXISTS version_counter BIGINT NOT NULL DEFAULT 0;

-- Меняем тип version_id с UUID на BIGINT.
-- USING NULL: текущие данные (UUID) не конвертируемы в int → сбрасываем в NULL.
-- На продакшн с данными: сначала перенести данные вручную, затем выполнить миграцию.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'bots'
          AND table_name   = 'bot_builds'
          AND column_name  = 'version_id'
          AND data_type    = 'uuid'
    ) THEN
        ALTER TABLE bots.bot_builds ALTER COLUMN version_id TYPE BIGINT USING NULL;
    END IF;
END;
$$;
