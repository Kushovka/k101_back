-- 029_news.sql
-- Новости и объявления платформы

CREATE TYPE news_category AS ENUM (
    'planned_update',
    'release',
    'hotfix',
    'maintenance',
    'news'
);

CREATE TYPE news_status AS ENUM ('draft', 'published', 'archived');

CREATE TABLE IF NOT EXISTS news_posts (
    id SERIAL PRIMARY KEY,
    title VARCHAR(300) NOT NULL,
    content TEXT NOT NULL,
    category news_category NOT NULL DEFAULT 'news',
    status news_status NOT NULL DEFAULT 'draft',
    pinned BOOLEAN NOT NULL DEFAULT FALSE,
    scheduled_at TIMESTAMP WITH TIME ZONE,
    created_by_admin_id INTEGER REFERENCES web_users(id) ON DELETE SET NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    published_at TIMESTAMP WITH TIME ZONE
);

CREATE INDEX IF NOT EXISTS idx_news_posts_status ON news_posts(status);
CREATE INDEX IF NOT EXISTS idx_news_posts_category ON news_posts(category);
CREATE INDEX IF NOT EXISTS idx_news_posts_published_at ON news_posts(published_at DESC);
CREATE INDEX IF NOT EXISTS idx_news_posts_pinned ON news_posts(pinned) WHERE pinned = TRUE;

COMMENT ON TABLE news_posts IS 'Новости и объявления платформы';
COMMENT ON COLUMN news_posts.scheduled_at IS 'Дата/время планируемого события (например, окно обновления)';
COMMENT ON COLUMN news_posts.pinned IS 'Закреплённые посты отображаются вверху списка';

DO $$
BEGIN
    RAISE NOTICE 'Миграция 029_news.sql завершена успешно';
END $$;
