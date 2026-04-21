-- 028_user_appeals.sql
-- Таблица обращений пользователей (общая поддержка, не привязана к документам)

CREATE TYPE appeal_category AS ENUM ('general', 'billing', 'technical', 'data_error', 'other');
CREATE TYPE appeal_status AS ENUM ('new', 'in_progress', 'closed');
CREATE TYPE appeal_source AS ENUM ('web', 'telegram');

CREATE TABLE IF NOT EXISTS user_appeals (
    id SERIAL PRIMARY KEY,

    -- Источник: веб-пользователь или телеграм-пользователь
    web_user_id INTEGER REFERENCES web_users(id) ON DELETE SET NULL,
    telegram_user_id BIGINT,
    telegram_username VARCHAR(255),

    -- Классификация
    category appeal_category NOT NULL DEFAULT 'general',
    subject VARCHAR(200) NOT NULL,
    message TEXT NOT NULL,
    source appeal_source NOT NULL DEFAULT 'web',

    -- Статус
    status appeal_status NOT NULL DEFAULT 'new',

    -- Ответ администратора
    admin_reply TEXT,
    reviewed_by_admin_id INTEGER REFERENCES web_users(id) ON DELETE SET NULL,
    reviewed_at TIMESTAMP WITH TIME ZONE,

    -- Временные метки
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),

    CONSTRAINT user_appeals_has_user CHECK (
        web_user_id IS NOT NULL OR telegram_user_id IS NOT NULL
    )
);

CREATE INDEX IF NOT EXISTS idx_user_appeals_web_user_id ON user_appeals(web_user_id) WHERE web_user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_user_appeals_telegram_user_id ON user_appeals(telegram_user_id) WHERE telegram_user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_user_appeals_status ON user_appeals(status);
CREATE INDEX IF NOT EXISTS idx_user_appeals_category ON user_appeals(category);
CREATE INDEX IF NOT EXISTS idx_user_appeals_created_at ON user_appeals(created_at DESC);

COMMENT ON TABLE user_appeals IS 'Обращения пользователей в поддержку';
COMMENT ON COLUMN user_appeals.category IS 'Категория: general, billing, technical, data_error, other';
COMMENT ON COLUMN user_appeals.source IS 'Откуда пришло обращение: web или telegram';
COMMENT ON COLUMN user_appeals.status IS 'Статус: new, in_progress, closed';

DO $$
BEGIN
    RAISE NOTICE 'Миграция 028_user_appeals.sql завершена успешно';
END $$;
