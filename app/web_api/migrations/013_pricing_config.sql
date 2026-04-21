-- Pricing Configuration Table
-- Author: K101 Team
-- Date: 2026-01-07
-- Allows admins to dynamically change search costs via admin panel

CREATE TABLE IF NOT EXISTS pricing_config (
    id SERIAL PRIMARY KEY,

    -- Search costs (in RUB)
    search_cost_name NUMERIC(10, 2) NOT NULL DEFAULT 15.00,
    search_cost_phone NUMERIC(10, 2) NOT NULL DEFAULT 10.00,
    search_cost_email NUMERIC(10, 2) NOT NULL DEFAULT 10.00,
    search_cost_dossier NUMERIC(10, 2) NOT NULL DEFAULT 15.00,

    -- New user settings
    new_user_free_requests INTEGER NOT NULL DEFAULT 5,
    new_user_initial_balance NUMERIC(10, 2) NOT NULL DEFAULT 0.00,

    -- Timestamps
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_by_admin_id INTEGER REFERENCES web_users(id) ON DELETE SET NULL
);

-- Insert default pricing (only if table is empty)
INSERT INTO pricing_config (
    search_cost_name,
    search_cost_phone,
    search_cost_email,
    search_cost_dossier,
    new_user_free_requests,
    new_user_initial_balance
)
SELECT 15.00, 10.00, 10.00, 15.00, 5, 0.00
WHERE NOT EXISTS (SELECT 1 FROM pricing_config LIMIT 1);

-- Comment
COMMENT ON TABLE pricing_config IS 'Dynamic pricing configuration (admin-configurable via API)';
COMMENT ON COLUMN pricing_config.search_cost_name IS 'Cost for search by full name (RUB)';
COMMENT ON COLUMN pricing_config.search_cost_phone IS 'Cost for search by phone (RUB)';
COMMENT ON COLUMN pricing_config.search_cost_email IS 'Cost for search by email (RUB)';
COMMENT ON COLUMN pricing_config.search_cost_dossier IS 'Cost for AI dossier generation (RUB)';
