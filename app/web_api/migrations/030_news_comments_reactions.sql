-- 030_news_comments_reactions.sql
-- Комментарии и реакции к новостям

CREATE TYPE news_reaction_type AS ENUM ('like', 'heart', 'fire', 'wow', 'sad', 'laugh');

-- Комментарии
CREATE TABLE IF NOT EXISTS news_comments (
    id SERIAL PRIMARY KEY,
    post_id INTEGER NOT NULL REFERENCES news_posts(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES web_users(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_news_comments_post_id ON news_comments(post_id);
CREATE INDEX IF NOT EXISTS idx_news_comments_user_id ON news_comments(user_id);

-- Реакции (одна реакция на пользователя на пост)
CREATE TABLE IF NOT EXISTS news_reactions (
    id SERIAL PRIMARY KEY,
    post_id INTEGER NOT NULL REFERENCES news_posts(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES web_users(id) ON DELETE CASCADE,
    reaction news_reaction_type NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_news_reaction_user_post UNIQUE (post_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_news_reactions_post_id ON news_reactions(post_id);

COMMENT ON TABLE news_comments IS 'Комментарии пользователей к новостям';
COMMENT ON TABLE news_reactions IS 'Реакции пользователей на новости (одна на пользователя на пост)';

DO $$
BEGIN
    RAISE NOTICE 'Миграция 030_news_comments_reactions.sql завершена успешно';
END $$;
