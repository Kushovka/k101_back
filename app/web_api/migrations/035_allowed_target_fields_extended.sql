-- 035_allowed_target_fields_extended.sql
-- Добавляем недостающие поля в allowed_target_fields:
-- Vehicle (транспорт), Company (компании), прочие поля из OS-маппинга.
--
-- Поля уже есть в OS-индексе (init_opensearch.py) но отсутствовали в таблице,
-- поэтому фронтенд не мог предложить их в дропдауне field-settings.

INSERT INTO allowed_target_fields (name, label, sort_order) VALUES
    -- === Vehicle ===
    ('license_plate',    'Госномер автомобиля',          20),
    ('vin',              'VIN',                          21),
    ('brand',            'Марка автомобиля',             22),
    ('model',            'Модель автомобиля',            23),
    ('year',             'Год выпуска',                  24),
    ('color',            'Цвет',                         25),
    -- === Company ===
    ('company_name',     'Название компании',            30),
    ('ogrn',             'ОГРН',                         31),
    ('kpp',              'КПП',                          32),
    ('okved',            'ОКВЭД',                        33),
    ('legal_address',    'Юридический адрес',            34),
    ('actual_address',   'Фактический адрес',            35),
    ('director',         'Директор',                     36),
    ('website',          'Сайт',                         37),
    ('registration_date','Дата регистрации',             38),
    -- === Прочие ===
    ('telegram_username','Telegram',                     40)
ON CONFLICT (name) DO NOTHING;

DO $$
BEGIN
    RAISE NOTICE 'Миграция 035_allowed_target_fields_extended.sql завершена';
    RAISE NOTICE 'Добавлены поля: транспорт (6), компании (9), прочие (1)';
END $$;
