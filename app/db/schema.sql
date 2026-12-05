-- Esquema do TáMarcado — Postgres (Item 1 da evolução, 05/12/2026).
--
-- Idempotente: pode ser aplicado quantas vezes for preciso
-- (CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS).
-- A aplicação também aplica este arquivo sozinha na primeira subida
-- com DATABASE_URL configurado (ver app/db/postgres_store.py).
-- Versão do esquema: 1.

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT INTO meta (key, value) VALUES ('schema_version', '1')
ON CONFLICT (key) DO NOTHING;

CREATE TABLE IF NOT EXISTS businesses (
    slug TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    address TEXT NOT NULL DEFAULT '',
    hours TEXT NOT NULL DEFAULT '',
    open_hour INTEGER NOT NULL DEFAULT 9,
    close_hour INTEGER NOT NULL DEFAULT 20,
    slot_minutes INTEGER NOT NULL DEFAULT 60,
    owner_phone TEXT NOT NULL DEFAULT '',
    whatsapp_phone TEXT NOT NULL DEFAULT '',
    whatsapp_provider TEXT NOT NULL DEFAULT 'meta_cloud',
    services JSONB NOT NULL DEFAULT '[]'::jsonb,
    professionals JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS customers (
    id TEXT PRIMARY KEY,
    business_slug TEXT NOT NULL REFERENCES businesses (slug),
    name TEXT,
    phone_e164 TEXT NOT NULL,
    UNIQUE (business_slug, phone_e164)
);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    business_slug TEXT NOT NULL REFERENCES businesses (slug),
    customer_id TEXT NOT NULL REFERENCES customers (id),
    customer_name TEXT,
    customer_phone TEXT NOT NULL DEFAULT '',
    current_state TEXT NOT NULL DEFAULT 'GREETING',
    confirmed_facts JSONB NOT NULL DEFAULT '{}'::jsonb,
    pending_fields JSONB NOT NULL DEFAULT '[]'::jsonb,
    human_handoff_active BOOLEAN NOT NULL DEFAULT FALSE,
    handoff_reason TEXT,
    human_request_count INTEGER NOT NULL DEFAULT 0,
    misunderstood_count INTEGER NOT NULL DEFAULT 0,
    last_message_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    business_slug TEXT NOT NULL REFERENCES businesses (slug),
    conversation_id TEXT NOT NULL REFERENCES conversations (id),
    external_message_id TEXT UNIQUE,
    role TEXT NOT NULL DEFAULT 'user',
    content TEXT NOT NULL DEFAULT '',
    media_type TEXT NOT NULL DEFAULT 'text',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation
    ON messages (conversation_id, created_at);

CREATE TABLE IF NOT EXISTS appointments (
    id TEXT PRIMARY KEY,
    business_slug TEXT NOT NULL REFERENCES businesses (slug),
    customer_id TEXT NOT NULL DEFAULT '',
    customer_phone TEXT NOT NULL DEFAULT '',
    customer_name TEXT,
    service TEXT NOT NULL DEFAULT '',
    professional TEXT,
    date TEXT NOT NULL,
    time TEXT NOT NULL,
    start TIMESTAMPTZ,
    duration_minutes INTEGER NOT NULL DEFAULT 40,
    status TEXT NOT NULL DEFAULT 'CONFIRMED',
    calendar_url TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- A trava anti-conflito de verdade: nenhum segundo agendamento CONFIRMED
-- no mesmo negócio, dia e hora — nem entre dois processos ao mesmo tempo.
-- O lock por slot em memória continua existindo como primeira barreira.
CREATE UNIQUE INDEX IF NOT EXISTS idx_appointments_slot_unique
    ON appointments (business_slug, date, time)
    WHERE status = 'CONFIRMED';
CREATE INDEX IF NOT EXISTS idx_appointments_business_date
    ON appointments (business_slug, date, time);

CREATE TABLE IF NOT EXISTS followups (
    id TEXT PRIMARY KEY,
    appointment_id TEXT NOT NULL REFERENCES appointments (id),
    business_slug TEXT NOT NULL REFERENCES businesses (slug),
    customer_phone TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'D1',
    message_template TEXT NOT NULL DEFAULT '',
    scheduled_for TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_followups_due
    ON followups (status, scheduled_for);

CREATE TABLE IF NOT EXISTS waitlist (
    id TEXT PRIMARY KEY,
    business_slug TEXT NOT NULL REFERENCES businesses (slug),
    customer_phone TEXT NOT NULL DEFAULT '',
    service TEXT NOT NULL DEFAULT '',
    preferred_period TEXT NOT NULL DEFAULT 'qualquer',
    status TEXT NOT NULL DEFAULT 'WAITING',
    offer_expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Deduplicação de mensagens do webhook por external_message_id.
CREATE TABLE IF NOT EXISTS seen_message_ids (
    external_message_id TEXT PRIMARY KEY,
    seen_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
