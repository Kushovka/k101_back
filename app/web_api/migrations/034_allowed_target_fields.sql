-- 034_allowed_target_fields.sql
-- Настраиваемый список допустимых значений для target_field
-- (дропдаун при настройке колонок additional_data → стандартное поле OS)

CREATE TABLE IF NOT EXISTS allowed_target_fields (
    id         SERIAL PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,   -- OS field name (phone, email, first_name ...)
    label      TEXT NOT NULL,          -- Читаемое название (Телефон, Email, Имя ...)
    sort_order INT  NOT NULL DEFAULT 0,
    is_active  BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Начальный набор — только осмысленные поля для поиска людей
INSERT INTO allowed_target_fields (name, label, sort_order) VALUES
    ('first_name',     'Имя',                        1),
    ('last_name',      'Фамилия',                    2),
    ('middle_name',    'Отчество',                   3),
    ('phone',          'Телефон',                    4),
    ('email',          'Email',                      5),
    ('age',            'Возраст',                    6),
    ('birthday',       'Дата рождения',              7),
    ('address',        'Адрес',                      8),
    ('city',           'Город',                      9),
    ('gender',         'Пол',                        10),
    ('snils',          'СНИЛС',                      11),
    ('ipn',            'ИПН',                        12),
    ('passport',       'Паспорт',                    13),
    ('driver_license', 'Водительское удостоверение', 14)
ON CONFLICT (name) DO NOTHING;

DO $$
BEGIN
    RAISE NOTICE 'Миграция 034_allowed_target_fields.sql завершена успешно';
    RAISE NOTICE 'Создана таблица allowed_target_fields с начальным набором полей';
END $$;
