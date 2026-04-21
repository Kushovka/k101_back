"""
Скрипт для инициализации OpenSearch индексов с правильным mapping.
Запускается при старте Parser сервиса.

Архитектура:
- Index Template: parsed_files_template (применяется к parsed_files_*-*)
- ISM Policy: parsed_files_rollover_policy (rollover при 50M docs / 30GB)
- Per-group indices: parsed_files_{group_slug}-000001
- Read alias: parsed_files → все индексы (для поиска)
- Write aliases: parsed_files_{group_slug}_write → активный индекс группы
"""
import asyncio
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from opensearchpy import AsyncOpenSearch
from opensearchpy.exceptions import RequestError, NotFoundError

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

OPENSEARCH_HOST = os.getenv("OPENSEARCH_HOST", "opensearch")
OPENSEARCH_PORT = int(os.getenv("OPENSEARCH_PORT", 9200))

# Алиас для чтения (покрывает ВСЕ индексы parsed_files)
READ_ALIAS = "parsed_files"

# Маппинг русских названий файловых групп → slug для имён индексов
GROUP_SLUG_MAP = {
    "Личная информация": "personal",
    "Телеграм базы": "telegram",
    "Доставка/Логистика": "delivery",
    "HR/Кадры": "hr",
    "Финансовые данные": "finance",
    "Автомобильные данные": "vehicle",
    "Компании и организации": "company",
    "Неклассифицировано": "unclassified",
    "Пользовательская группа": "custom",
}

# ISM Policy name
ISM_POLICY_NAME = "parsed_files_rollover_policy"

# Index template name
INDEX_TEMPLATE_NAME = "parsed_files_template"


def get_group_slug(file_group: str) -> str:
    """Получить slug для группы файлов. По умолчанию: unclassified."""
    return GROUP_SLUG_MAP.get(file_group, "unclassified")


def get_write_alias(file_group: str) -> str:
    """Получить write alias для группы файлов."""
    slug = get_group_slug(file_group)
    return f"parsed_files_{slug}_write"


def get_index_pattern(slug: str) -> str:
    """Получить паттерн индексов для группы."""
    return f"parsed_files_{slug}-*"


def get_first_index_name(slug: str) -> str:
    """Получить имя первого индекса группы."""
    return f"parsed_files_{slug}-000001"


# ============================================================
# ISM Policy (Index State Management) — автоматический rollover
# ============================================================
ISM_POLICY = {
    "policy": {
        "description": "Rollover policy for parsed_files group indices. "
                       "Hot: active writes with rollover at 50M docs or 30GB. "
                       "Warm: force merge after 7 days for space savings.",
        "default_state": "hot",
        "states": [
            {
                "name": "hot",
                "actions": [
                    {
                        "rollover": {
                            "min_doc_count": 50000000,
                            "min_size": "30gb"
                        }
                    }
                ],
                "transitions": [
                    {
                        "state_name": "warm",
                        "conditions": {
                            "min_index_age": "7d"
                        }
                    }
                ]
            },
            {
                "name": "warm",
                "actions": [
                    {
                        "force_merge": {
                            "max_num_segments": 1
                        }
                    }
                ],
                "transitions": []
            }
        ],
        "ism_template": [
            {
                "index_patterns": ["parsed_files_*-*"],
                "priority": 100
            }
        ]
    }
}


# ============================================================
# Index Template — оптимизированный маппинг для новых индексов
# ============================================================
INDEX_TEMPLATE = {
    "index_patterns": ["parsed_files_*-*"],
    "template": {
        "settings": {
            "number_of_shards": 3,
            "number_of_replicas": 0,
            "refresh_interval": "120s",
            "index.mapping.total_fields.limit": 500,
            "index.translog.durability": "async",
            "index.translog.sync_interval": "30s",
            "index.translog.flush_threshold_size": "1gb",
            "index.codec": "best_compression",
            "analysis": {
                "analyzer": {
                    "name_analyzer": {
                        "type": "custom",
                        "tokenizer": "standard",
                        "filter": ["lowercase", "asciifolding"]
                    }
                }
            }
        },
        "mappings": {
            "dynamic": False,
            "properties": {
                # ФИО — keyword (все поиски используют term query)
                "first_name": {
                    "type": "keyword",
                    "ignore_above": 128
                },
                "last_name": {
                    "type": "keyword",
                    "ignore_above": 128
                },
                "middle_name": {
                    "type": "keyword",
                    "ignore_above": 128
                },
                # Email — keyword для точного поиска
                "email": {
                    "type": "keyword",
                    "ignore_above": 256
                },
                # Телефон — keyword
                "phone": {
                    "type": "keyword",
                    "ignore_above": 50
                },
                # Возраст — short (2 байта вместо 4)
                "age": {
                    "type": "short"
                },
                # Пол
                "gender": {
                    "type": "keyword"
                },
                # Дата рождения — keyword (нет range queries в коде)
                "birthday": {
                    "type": "keyword",
                    "ignore_above": 20
                },
                # Адрес — text для match/match_phrase поиска (без keyword sub-field)
                "address": {
                    "type": "text",
                    "index_options": "positions",
                    "norms": False
                },
                # Город — keyword
                "city": {
                    "type": "keyword",
                    "ignore_above": 128
                },
                # СНИЛС
                "snils": {
                    "type": "keyword",
                    "ignore_above": 14
                },
                # ИНН/ИПН
                "ipn": {
                    "type": "keyword",
                    "ignore_above": 12
                },
                # Водительское удостоверение
                "driver_license": {
                    "type": "keyword",
                    "ignore_above": 20
                },
                # Паспорт РФ (серия + номер, формат: '4510 123456')
                "passport": {
                    "type": "keyword",
                    "ignore_above": 11
                },
                # Связь с файлом-источником
                "raw_file_id": {
                    "type": "keyword"
                },
                # Группа файла (для фильтрации)
                "file_group": {
                    "type": "keyword"
                },
                # Linking ID для связывания файлов в датасете (первый найденный)
                "linking_id": {
                    "type": "keyword",
                    "ignore_above": 128
                },
                # Все linking IDs в формате "column_name:value" (для связывания нескольких таблиц)
                "linking_ids": {
                    "type": "keyword",
                    "ignore_above": 256
                },
                # ID датасета (для фильтрации записей датасета)
                "dataset_id": {
                    "type": "keyword"
                },
                # === Vehicle fields ===
                "license_plate": {"type": "keyword", "ignore_above": 15},
                "vin":           {"type": "keyword", "ignore_above": 17},
                "brand":         {"type": "keyword", "ignore_above": 64},
                "model":         {"type": "keyword", "ignore_above": 64},
                "year":          {"type": "short"},
                "color":         {"type": "keyword", "ignore_above": 64},
                # === Company fields ===
                "company_name":      {"type": "keyword", "ignore_above": 512},
                "ogrn":              {"type": "keyword", "ignore_above": 15},
                "kpp":               {"type": "keyword", "ignore_above": 9},
                "okved":             {"type": "keyword", "ignore_above": 16},
                "legal_address":     {"type": "text", "index_options": "positions", "norms": False},
                "actual_address":    {"type": "text", "index_options": "positions", "norms": False},
                "director":          {"type": "keyword", "ignore_above": 256},
                "website":           {"type": "keyword", "ignore_above": 256},
                "registration_date": {"type": "keyword", "ignore_above": 20},
                "telegram_username": {"type": "keyword", "ignore_above": 64},
                # Дополнительные данные — хранятся в _source, НЕ индексируются
                # Это самая большая экономия: -25-30% размера индекса
                "additional_data": {
                    "type": "object",
                    "enabled": False
                }
            }
        }
    },
    "priority": 200
}


# ============================================================
# Legacy index mapping (для обратной совместимости, если нет старого индекса)
# ============================================================
LEGACY_INDEX_MAPPING = {
    "settings": {
        "number_of_shards": 1,
        "number_of_replicas": 0,
        "index.refresh_interval": "30s",
        "index.mapping.total_fields.limit": 100000,
        "analysis": {
            "analyzer": {
                "name_analyzer": {
                    "type": "custom",
                    "tokenizer": "standard",
                    "filter": ["lowercase", "asciifolding"]
                }
            }
        }
    },
    "mappings": {
        "properties": {
            "first_name": {
                "type": "text",
                "analyzer": "name_analyzer",
                "fields": {
                    "keyword": {"type": "keyword", "ignore_above": 256}
                }
            },
            "last_name": {
                "type": "text",
                "analyzer": "name_analyzer",
                "fields": {
                    "keyword": {"type": "keyword", "ignore_above": 256}
                }
            },
            "middle_name": {
                "type": "text",
                "analyzer": "name_analyzer",
                "fields": {
                    "keyword": {"type": "keyword", "ignore_above": 256}
                }
            },
            "email": {"type": "keyword", "ignore_above": 256},
            "phone": {"type": "keyword", "ignore_above": 50},
            "age": {"type": "integer"},
            "gender": {"type": "keyword"},
            "birthday": {
                "type": "date",
                "format": "strict_date_optional_time||yyyy-MM-dd||dd.MM.yyyy||dd/MM/yyyy||epoch_millis",
                "ignore_malformed": True
            },
            "address": {
                "type": "text",
                "fields": {
                    "keyword": {"type": "keyword", "ignore_above": 512}
                }
            },
            "city": {"type": "keyword", "ignore_above": 128},
            "snils": {"type": "keyword", "ignore_above": 14},
            "ipn": {"type": "keyword", "ignore_above": 12},
            "driver_license": {"type": "keyword", "ignore_above": 20},
            "passport": {"type": "keyword", "ignore_above": 11},
            "raw_file_id": {"type": "keyword"},
            "linking_id": {"type": "keyword", "ignore_above": 128},
            "linking_ids": {"type": "keyword", "ignore_above": 256},
            "dataset_id": {"type": "keyword"},
            "additional_data": {
                "type": "object",
                "enabled": True,
                "dynamic": True
            }
        }
    }
}


def _get_client(timeout: int = 30) -> AsyncOpenSearch:
    """Создать клиент OpenSearch."""
    from opensearch_client_factory import create_opensearch_client
    return create_opensearch_client(timeout=timeout, max_retries=3, retry_on_timeout=False)


# ============================================================
# ISM Policy Management
# ============================================================
async def create_ism_policy(client: AsyncOpenSearch):
    """Создать или обновить ISM policy для rollover."""
    try:
        # Проверяем существование policy
        try:
            existing = await client.transport.perform_request(
                "GET", f"/_plugins/_ism/policies/{ISM_POLICY_NAME}"
            )
            logger.info(f"[OK] ISM policy '{ISM_POLICY_NAME}' already exists")
            return
        except Exception:
            pass  # Policy не существует — создаём

        response = await client.transport.perform_request(
            "PUT", f"/_plugins/_ism/policies/{ISM_POLICY_NAME}",
            body=ISM_POLICY
        )
        logger.info(f"[OK] ISM policy '{ISM_POLICY_NAME}' created: {response}")

    except Exception as e:
        logger.warning(f"[WARN] Failed to create ISM policy: {e}")
        logger.warning("ISM rollover will not work automatically. Manual rollover required.")


# ============================================================
# Index Template Management
# ============================================================
async def create_index_template(client: AsyncOpenSearch):
    """Создать или обновить index template."""
    try:
        response = await client.indices.put_index_template(
            name=INDEX_TEMPLATE_NAME,
            body=INDEX_TEMPLATE
        )
        if response.get("acknowledged"):
            logger.info(f"[OK] Index template '{INDEX_TEMPLATE_NAME}' created/updated")
        else:
            logger.warning(f"[WARN] Template response: {response}")

    except Exception as e:
        logger.error(f"[ERROR] Failed to create index template: {e}", exc_info=True)
        raise


# ============================================================
# Per-Group Index Bootstrap
# ============================================================
async def bootstrap_group_indices(client: AsyncOpenSearch):
    """
    Создать начальные индексы для каждой группы файлов.
    Для каждой группы:
    1. Создать parsed_files_{slug}-000001
    2. Создать write alias: parsed_files_{slug}_write
    3. Добавить в read alias: parsed_files (только если parsed_files — уже alias, не индекс)
    """
    # Проверяем: parsed_files — это индекс или alias?
    # Если индекс — нельзя создавать alias с тем же именем до миграции
    legacy_index_exists = False
    try:
        is_index = await client.indices.exists(index=READ_ALIAS)
        if is_index:
            # Проверяем что это именно индекс, а не alias
            is_alias = await client.indices.exists_alias(name=READ_ALIAS)
            if not is_alias:
                legacy_index_exists = True
                logger.warning(
                    f"[WARN] '{READ_ALIAS}' exists as INDEX (not alias). "
                    f"Group indices will be created WITHOUT read alias. "
                    f"Run 'python init_opensearch.py migrate' to convert to alias."
                )
    except Exception:
        pass

    alias_actions = []

    for group_name, slug in GROUP_SLUG_MAP.items():
        first_index = get_first_index_name(slug)
        write_alias = f"parsed_files_{slug}_write"

        try:
            # Проверяем существование индекса
            exists = await client.indices.exists(index=first_index)

            if exists:
                logger.info(f"[OK] Index '{first_index}' already exists (group: {group_name})")
            else:
                # Создаём первый индекс группы
                # Settings будут применены из template автоматически
                index_body = {
                    "settings": {
                        # ВАЖНО: rollover_alias нужен для ISM policy rollover
                        "index.plugins.index_state_management.rollover_alias": write_alias
                    },
                    "aliases": {
                        write_alias: {"is_write_index": True}
                    }
                }
                # Добавляем read alias только если parsed_files уже alias (после миграции)
                if not legacy_index_exists:
                    index_body["aliases"][READ_ALIAS] = {}

                response = await client.indices.create(
                    index=first_index,
                    body=index_body
                )
                logger.info(f"[OK] Created index '{first_index}' (group: {group_name})")

        except RequestError as e:
            if "resource_already_exists_exception" in str(e):
                logger.info(f"[OK] Index '{first_index}' already exists")
            else:
                logger.error(f"[ERROR] Failed to create index '{first_index}': {e}")
                continue
        except Exception as e:
            logger.error(f"[ERROR] Failed to create index '{first_index}': {e}")
            continue

        # Проверяем что write alias существует
        try:
            alias_exists = await client.indices.exists_alias(name=write_alias)
            if not alias_exists:
                alias_actions.append(
                    {"add": {"index": first_index, "alias": write_alias, "is_write_index": True}}
                )
                if not legacy_index_exists:
                    alias_actions.append(
                        {"add": {"index": first_index, "alias": READ_ALIAS}}
                    )
        except Exception:
            pass

    # Применяем отсутствующие aliases одним запросом
    if alias_actions:
        try:
            await client.indices.update_aliases(body={"actions": alias_actions})
            logger.info(f"[OK] Added {len(alias_actions)} alias actions")
        except Exception as e:
            logger.warning(f"[WARN] Failed to update aliases: {e}")

    # Исправляем существующие индексы без rollover_alias (для ISM rollover)
    await fix_rollover_alias_settings(client)

    # Применяем mapping для vehicle-полей ко всем существующим индексам
    await ensure_vehicle_fields_mapping(client)


async def ensure_vehicle_fields_mapping(client: AsyncOpenSearch):
    """
    Добавить поля license_plate и vin в маппинг всех существующих parsed_files_*-* индексов.

    Нужно, потому что индексы, созданные ДО добавления этих полей в шаблон,
    имеют dynamic:False и не индексируют неизвестные поля — данные есть в _source,
    но поиск по ним не работает.

    Безопасно вызывать повторно — OpenSearch игнорирует уже существующие поля.
    """
    VEHICLE_MAPPING = {
        "properties": {
            "license_plate": {"type": "keyword", "ignore_above": 15},
            "vin":           {"type": "keyword", "ignore_above": 17},
        }
    }

    # Получаем все индексы по паттерну
    try:
        all_indices = await client.indices.get(index="parsed_files_*-*")
    except NotFoundError:
        logger.info("[OK] No parsed_files_*-* indices found, skipping vehicle mapping migration")
        return
    except Exception as e:
        logger.warning(f"[WARN] Could not list parsed_files indices for vehicle mapping: {e}")
        return

    updated = 0
    skipped = 0
    for index_name in all_indices.keys():
        try:
            # Проверяем, есть ли уже license_plate в маппинге
            current = await client.indices.get_mapping(index=index_name)
            props = (
                current.get(index_name, {})
                       .get("mappings", {})
                       .get("properties", {})
            )
            if "license_plate" in props and "vin" in props:
                skipped += 1
                continue

            # Добавляем поля
            await client.indices.put_mapping(index=index_name, body=VEHICLE_MAPPING)
            logger.info(f"[FIX] Added license_plate/vin mapping to '{index_name}'")
            updated += 1

        except Exception as e:
            logger.warning(f"[WARN] Could not update mapping for '{index_name}': {e}")

    if updated:
        logger.info(f"[OK] Vehicle mapping migration: {updated} updated, {skipped} already up-to-date")
    else:
        logger.info(f"[OK] Vehicle mapping: all {skipped} indices already have license_plate/vin")


async def fix_rollover_alias_settings(client: AsyncOpenSearch):
    """
    Исправить настройку rollover_alias для существующих индексов.
    Без этой настройки ISM policy не может выполнить rollover.
    """
    for group_name, slug in GROUP_SLUG_MAP.items():
        write_alias = f"parsed_files_{slug}_write"
        index_pattern = f"parsed_files_{slug}-*"

        try:
            # Получаем все индексы группы
            indices = await client.indices.get(index=index_pattern)

            for index_name in indices.keys():
                # Проверяем текущие settings
                settings = await client.indices.get_settings(index=index_name)
                current_settings = settings.get(index_name, {}).get("settings", {}).get("index", {})

                # Проверяем наличие rollover_alias
                has_rollover_alias = (
                    current_settings.get("plugins", {}).get("index_state_management", {}).get("rollover_alias")
                    or current_settings.get("opendistro", {}).get("index_state_management", {}).get("rollover_alias")
                )

                if not has_rollover_alias:
                    # Добавляем rollover_alias
                    await client.indices.put_settings(
                        index=index_name,
                        body={
                            "index.plugins.index_state_management.rollover_alias": write_alias
                        }
                    )
                    logger.info(f"[FIX] Added rollover_alias to '{index_name}' -> '{write_alias}'")

                    # Повторно запускаем ISM retry для этого индекса
                    try:
                        await client.transport.perform_request(
                            "POST", f"/_plugins/_ism/retry/{index_name}"
                        )
                        logger.info(f"[FIX] Triggered ISM retry for '{index_name}'")
                    except Exception as retry_err:
                        logger.warning(f"[WARN] Could not trigger ISM retry for '{index_name}': {retry_err}")

        except Exception as e:
            # Индексы группы могут не существовать
            if "index_not_found_exception" not in str(e):
                logger.warning(f"[WARN] Error checking rollover_alias for {index_pattern}: {e}")


# ============================================================
# Legacy Index Migration
# ============================================================
async def migrate_legacy_index(client: AsyncOpenSearch):
    """
    Миграция старого монолитного индекса parsed_files → parsed_files_legacy.

    Если parsed_files существует как индекс (не alias):
    1. Clone → parsed_files_legacy (hard links, быстро)
    2. Удалить оригинальный индекс
    3. Создать alias parsed_files → parsed_files_legacy + все групповые индексы

    Даунтайм: ~1 секунда между удалением и созданием alias.
    """
    try:
        # Проверяем: parsed_files — это индекс или alias?
        is_alias = await client.indices.exists_alias(name=READ_ALIAS)
        if is_alias:
            logger.info("[OK] 'parsed_files' is already an alias — migration not needed")
            return

        # Проверяем существование как индекса
        is_index = await client.indices.exists(index="parsed_files")
        if not is_index:
            logger.info("[OK] No legacy 'parsed_files' index found — fresh installation")
            return

        logger.info("[MIGRATE] Found legacy 'parsed_files' index, starting migration...")

        # Проверяем что parsed_files_legacy ещё не существует
        legacy_exists = await client.indices.exists(index="parsed_files_legacy")
        if legacy_exists:
            logger.info("[MIGRATE] 'parsed_files_legacy' already exists — migration partially done")
            # Пробуем удалить старый индекс и создать alias
            try:
                await client.indices.delete(index="parsed_files")
                logger.info("[MIGRATE] Deleted original 'parsed_files' index")
            except NotFoundError:
                pass
            except Exception as e:
                logger.warning(f"[MIGRATE] Could not delete original index: {e}")
                return

            await _create_read_alias_for_all(client)
            return

        # Шаг 1: Ставим write block (обязательно для clone)
        logger.info("[MIGRATE] Setting write block on 'parsed_files'...")
        await client.indices.put_settings(
            index="parsed_files",
            body={"settings": {"index.blocks.write": True}}
        )

        # Шаг 2: Clone (использует hard links — почти мгновенно)
        logger.info("[MIGRATE] Cloning 'parsed_files' → 'parsed_files_legacy'...")
        await client.indices.clone(
            index="parsed_files",
            target="parsed_files_legacy",
            body={
                "settings": {
                    "index.blocks.write": False,
                    "index.number_of_replicas": 0
                }
            }
        )

        # Шаг 3: Ждём зелёного статуса
        logger.info("[MIGRATE] Waiting for 'parsed_files_legacy' to be ready...")
        for attempt in range(60):
            health = await client.cluster.health(
                index="parsed_files_legacy",
                wait_for_status="green",
                timeout="5s"
            )
            if health.get("status") in ("green", "yellow"):
                logger.info(f"[MIGRATE] 'parsed_files_legacy' is {health['status']}")
                break
            await asyncio.sleep(2)

        # Шаг 4: Удаляем оригинальный индекс
        logger.info("[MIGRATE] Deleting original 'parsed_files' index...")
        await client.indices.delete(index="parsed_files")

        # Шаг 5: Создаём read alias для всех индексов
        await _create_read_alias_for_all(client)

        logger.info("[MIGRATE] Migration completed successfully!")

    except Exception as e:
        logger.error(f"[MIGRATE] Migration failed: {e}", exc_info=True)
        # Пытаемся снять write block если он остался
        try:
            await client.indices.put_settings(
                index="parsed_files",
                body={"settings": {"index.blocks.write": False}}
            )
        except Exception:
            pass
        raise


async def _create_read_alias_for_all(client: AsyncOpenSearch):
    """Создать read alias parsed_files, покрывающий все индексы."""
    alias_actions = []

    # Legacy index
    legacy_exists = await client.indices.exists(index="parsed_files_legacy")
    if legacy_exists:
        alias_actions.append(
            {"add": {"index": "parsed_files_legacy", "alias": READ_ALIAS}}
        )

    # Group indices
    for slug in GROUP_SLUG_MAP.values():
        pattern = get_index_pattern(slug)
        try:
            indices = await client.indices.get(index=pattern)
            for index_name in indices:
                alias_actions.append(
                    {"add": {"index": index_name, "alias": READ_ALIAS}}
                )
        except NotFoundError:
            continue
        except Exception:
            continue

    if alias_actions:
        await client.indices.update_aliases(body={"actions": alias_actions})
        logger.info(f"[OK] Read alias '{READ_ALIAS}' created with {len(alias_actions)} indices")
    else:
        logger.warning(f"[WARN] No indices found for read alias '{READ_ALIAS}'")


# ============================================================
# Init (legacy compatibility for fresh installations without groups)
# ============================================================
async def init_opensearch_index():
    """
    Инициализация OpenSearch: template, ISM policy, per-group indices, legacy migration.
    """
    client = _get_client(timeout=60)

    try:
        # 1. Создаём ISM policy для автоматического rollover
        await create_ism_policy(client)

        # 2. Создаём index template с оптимизированным маппингом
        await create_index_template(client)

        # 3. Миграция legacy индекса (ОТКЛЮЧЕНА — запускать вручную когда будет готово)
        # Для запуска: python init_opensearch.py migrate
        # await migrate_legacy_index(client)

        # 4. Создаём начальные индексы для каждой группы
        await bootstrap_group_indices(client)

        # 5. Проверяем здоровье
        health = await client.cluster.health()
        logger.info(f"Cluster health: {health['status']}")
        logger.info(f"Nodes: {health['number_of_nodes']}, Data nodes: {health['number_of_data_nodes']}")

    except RequestError as e:
        logger.error(f"[ERROR] Request error during initialization: {e.info}")
        raise
    except Exception as e:
        logger.error(f"[ERROR] Error during OpenSearch initialization: {e}", exc_info=True)
        raise
    finally:
        await client.close()


async def wait_for_opensearch(max_retries: int = 30, delay: int = 2):
    """
    Ожидает готовности OpenSearch перед инициализацией.
    """
    client = _get_client(timeout=5)

    for attempt in range(1, max_retries + 1):
        try:
            health = await client.cluster.health()
            logger.info(f"[OK] OpenSearch is ready! Status: {health['status']}")
            await client.close()
            return True
        except Exception as e:
            logger.warning(f"[WAIT] Attempt {attempt}/{max_retries}: OpenSearch not ready yet ({e})")
            if attempt < max_retries:
                await asyncio.sleep(delay)
            else:
                logger.error(f"[ERROR] OpenSearch not available after {max_retries} attempts")
                await client.close()
                return False

    return False


async def apply_cluster_optimizations():
    """
    Применяет оптимизации кластера для ускорения работы.
    Вызывается после каждого старта OpenSearch.

    ВАЖНО: Оптимизации применяются только если APPLY_OPENSEARCH_OPTIMIZATIONS=true
    """
    apply_optimizations = os.getenv("APPLY_OPENSEARCH_OPTIMIZATIONS", "false").lower() == "true"

    if not apply_optimizations:
        logger.info("[SKIP] Cluster optimizations disabled (APPLY_OPENSEARCH_OPTIMIZATIONS=false)")
        return

    client = _get_client(timeout=30)

    try:
        logger.info("Applying cluster optimizations...")

        optimization_settings = {
            "persistent": {
                "indices.recovery.max_bytes_per_sec": "500mb",
                "cluster.max_shards_per_node": 3000,
                "action.destructive_requires_name": True
            }
        }

        response = await client.cluster.put_settings(body=optimization_settings)

        if response.get("acknowledged"):
            logger.info("[OK] Cluster optimizations applied successfully!")
        else:
            logger.warning(f"[WARN] Cluster optimization response: {response}")

    except Exception as e:
        logger.warning(f"[WARN] Failed to apply cluster optimizations: {e}")
        logger.warning("This is not critical, continuing...")
    finally:
        await client.close()


async def main():
    """Main execution function"""
    logger.info("=" * 60)
    logger.info("OpenSearch Index Initialization (v3.0 — Multi-Index + Rollover)")
    logger.info(f"Host: {OPENSEARCH_HOST}:{OPENSEARCH_PORT}")
    logger.info(f"Groups: {len(GROUP_SLUG_MAP)}")
    logger.info("=" * 60)

    # Ожидаем готовности OpenSearch
    logger.info("Waiting for OpenSearch to be ready...")
    ready = await wait_for_opensearch(max_retries=30, delay=2)

    if not ready:
        logger.error("Failed to connect to OpenSearch")
        sys.exit(1)

    # Применяем оптимизации кластера
    await apply_cluster_optimizations()

    # Инициализируем всё: template, ISM, indices, migration
    await init_opensearch_index()

    logger.info("=" * 60)
    logger.info("[OK] Initialization completed successfully!")
    logger.info("=" * 60)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "migrate":
        # Ручной запуск миграции legacy индекса
        # ВАЖНО: Перед запуском сделайте snapshot!
        # PUT _snapshot/backup_repo/pre_migration_snapshot
        async def _migrate():
            logger.info("=" * 60)
            logger.info("Manual Legacy Index Migration")
            logger.info("=" * 60)
            ready = await wait_for_opensearch()
            if not ready:
                sys.exit(1)
            client = _get_client(timeout=120)
            try:
                await migrate_legacy_index(client)
            finally:
                await client.close()
        asyncio.run(_migrate())
    else:
        asyncio.run(main())
