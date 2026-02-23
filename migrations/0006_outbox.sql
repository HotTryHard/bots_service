CREATE TABLE IF NOT EXISTS bots.outbox (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    queue VARCHAR NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMP DEFAULT now()
);
