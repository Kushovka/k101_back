"""
Initialize OpenSearch 'entities' index for Phase 2 Mini-ELT

This script creates the 'entities' index with proper mapping for deduplicated entities.
Unlike 'parsed_files' which contains all records from all files, 'entities' contains
unique entities with aggregated data from all sources.
"""

import asyncio
import os
from opensearchpy import AsyncOpenSearch
from dotenv import load_dotenv

load_dotenv()

OPENSEARCH_HOST = os.getenv("OPENSEARCH_HOST", "localhost")
OPENSEARCH_PORT = int(os.getenv("OPENSEARCH_PORT", "9200"))
OPENSEARCH_INDEX = "entities"


async def create_entities_index():
    """Create entities index with proper mapping"""

    from opensearch_client_factory import create_opensearch_client
    client = create_opensearch_client(timeout=30)

    try:
        # Check if index already exists
        exists = await client.indices.exists(index=OPENSEARCH_INDEX)
        if exists:
            print(f"✅ Index '{OPENSEARCH_INDEX}' already exists, skipping creation")
            return

        # Define index mapping
        mapping = {
            "settings": {
                "number_of_shards": 1,  # 1 шард для single-node кластера
                "number_of_replicas": 0,  # 0 для single-node кластера (было 1)
                "analysis": {
                    "analyzer": {
                        "name_analyzer": {
                            "type": "custom",
                            "tokenizer": "standard",
                            "filter": ["lowercase", "russian_stop", "russian_stemmer"],
                        }
                    },
                    "filter": {
                        "russian_stop": {"type": "stop", "stopwords": "_russian_"},
                        "russian_stemmer": {"type": "stemmer", "language": "russian"},
                    },
                },
            },
            "mappings": {
                "properties": {
                    # Entity identification
                    "entity_id": {"type": "keyword"},  # SHA1(email/phone/name)
                    "entity_type": {"type": "keyword"},  # person, organization, etc.

                    # Personal data (same as parsed_files)
                    "first_name": {
                        "type": "text",
                        "analyzer": "name_analyzer",
                        "fields": {"keyword": {"type": "keyword"}},
                    },
                    "last_name": {
                        "type": "text",
                        "analyzer": "name_analyzer",
                        "fields": {"keyword": {"type": "keyword"}},
                    },
                    "middle_name": {
                        "type": "text",
                        "analyzer": "name_analyzer",
                        "fields": {"keyword": {"type": "keyword"}},
                    },

                    # Contact information (arrays to store multiple values)
                    "emails": {"type": "keyword"},  # Array of emails
                    "phones": {"type": "keyword"},  # Array of phones in E.164 format

                    # Document identifiers (arrays)
                    "snils": {"type": "keyword"},  # Array of SNILS
                    "ipn": {"type": "keyword"},    # Array of IPN/INN
                    "driver_licenses": {"type": "keyword"},  # Array of driver licenses
                    "passports": {"type": "keyword"},  # Array of passports (серия+номер)

                    # Personal details (arrays for multiple values)
                    "birthdays": {"type": "keyword"},  # Array of birthdays
                    "addresses": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},  # Array of addresses
                    "cities": {"type": "keyword"},  # Array of cities

                    # Simple fields (usually unique)
                    "age": {"type": "integer"},  # 1-120
                    "gender": {"type": "keyword"},  # male, female

                    # Additional data (merged from all sources)
                    "additional_data": {"type": "object", "enabled": True},

                    # Source tracking (NEW in Phase 2)
                    "source_files": {
                        "type": "nested",
                        "properties": {
                            "raw_file_id": {"type": "keyword"},
                            "file_name": {"type": "keyword"},
                            "upload_date": {
                                "type": "date",
                                "format": "strict_date_optional_time||epoch_millis"
                            },
                            "row_number": {"type": "integer"},
                        },
                    },

                    # Metadata
                    "first_seen": {"type": "date"},  # First time this entity was seen
                    "last_updated": {"type": "date"},  # Last time data was updated
                    "total_sources": {"type": "integer"},  # Number of source files
                }
            },
        }

        # Create index
        response = await client.indices.create(index=OPENSEARCH_INDEX, body=mapping)
        print(f"✅ Created index '{OPENSEARCH_INDEX}' successfully")
        print(f"   Response: {response}")

        # Verify index was created
        info = await client.indices.get(index=OPENSEARCH_INDEX)
        print(f"✅ Index info: {info[OPENSEARCH_INDEX]['settings']}")

    except Exception as e:
        print(f"❌ Error creating index: {e}")
        raise

    finally:
        await client.close()


async def delete_entities_index():
    """Delete entities index (use with caution!)"""

    from opensearch_client_factory import create_opensearch_client
    client = create_opensearch_client(timeout=30)

    try:
        exists = await client.indices.exists(index=OPENSEARCH_INDEX)
        if not exists:
            print(f"⚠️  Index '{OPENSEARCH_INDEX}' does not exist, nothing to delete")
            return

        response = await client.indices.delete(index=OPENSEARCH_INDEX)
        print(f"✅ Deleted index '{OPENSEARCH_INDEX}'")
        print(f"   Response: {response}")

    except Exception as e:
        print(f"❌ Error deleting index: {e}")
        raise

    finally:
        await client.close()


async def check_entities_index():
    """Check if entities index exists and get stats"""

    from opensearch_client_factory import create_opensearch_client
    client = create_opensearch_client(timeout=30)

    try:
        exists = await client.indices.exists(index=OPENSEARCH_INDEX)
        if not exists:
            print(f"❌ Index '{OPENSEARCH_INDEX}' does not exist")
            return

        # Get count
        count_response = await client.count(index=OPENSEARCH_INDEX)
        count = count_response["count"]
        print(f"✅ Index '{OPENSEARCH_INDEX}' exists")
        print(f"   Documents: {count}")

        # Get index stats
        stats = await client.indices.stats(index=OPENSEARCH_INDEX)
        size_bytes = stats["indices"][OPENSEARCH_INDEX]["primaries"]["store"]["size_in_bytes"]
        size_mb = size_bytes / (1024 * 1024)
        print(f"   Size: {size_mb:.2f} MB")

    except Exception as e:
        print(f"❌ Error checking index: {e}")
        raise

    finally:
        await client.close()


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        command = sys.argv[1]
        if command == "delete":
            print("⚠️  Deleting entities index...")
            asyncio.run(delete_entities_index())
        elif command == "check":
            asyncio.run(check_entities_index())
        elif command == "recreate":
            print("⚠️  Recreating entities index...")
            asyncio.run(delete_entities_index())
            asyncio.run(create_entities_index())
        else:
            print(f"❌ Unknown command: {command}")
            print("Usage: python init_entities_index.py [create|delete|check|recreate]")
            sys.exit(1)
    else:
        # Default: create index
        asyncio.run(create_entities_index())
