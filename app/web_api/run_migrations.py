"""
Run SQL migrations from migrations/ directory

This script automatically applies all SQL migration files in order.
It tracks which migrations have been applied using a migrations_history table.
"""
import asyncio
import logging
import sys
from pathlib import Path
import asyncpg
from config import settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def create_migrations_table(conn):
    """Create migrations_history table if it doesn't exist"""
    await conn.execute("""
        CREATE TABLE IF NOT EXISTS migrations_history (
            id SERIAL PRIMARY KEY,
            migration_name VARCHAR(255) UNIQUE NOT NULL,
            applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    logger.info("✅ migrations_history table ready")


async def get_applied_migrations(conn):
    """Get list of already applied migrations"""
    rows = await conn.fetch("SELECT migration_name FROM migrations_history ORDER BY id")
    return {row['migration_name'] for row in rows}


async def apply_migration(conn, migration_file: Path):
    """Apply a single migration file inside a transaction (atomic)."""
    migration_name = migration_file.name
    logger.info(f"📄 Applying migration: {migration_name}")

    sql = migration_file.read_text(encoding='utf-8')

    try:
        async with conn.transaction():
            await conn.execute(sql)
            await conn.execute(
                "INSERT INTO migrations_history (migration_name) VALUES ($1)",
                migration_name,
            )
        logger.info(f"✅ Migration applied: {migration_name}")
        return True

    except Exception as e:
        logger.error(f"❌ Failed to apply migration {migration_name}: {e}")
        raise


async def run_migrations():
    """Run all pending migrations"""
    logger.info("=" * 60)
    logger.info("Running Database Migrations")
    logger.info("=" * 60)

    # Get migrations directory
    migrations_dir = Path(__file__).parent / "migrations"
    if not migrations_dir.exists():
        logger.warning("⚠️  No migrations directory found")
        return

    # Get all .sql files sorted by name
    migration_files = sorted(migrations_dir.glob("*.sql"))
    if not migration_files:
        logger.info("ℹ️  No migration files found")
        return

    logger.info(f"Found {len(migration_files)} migration file(s)")

    # Parse DB URL (remove +asyncpg for asyncpg.connect)
    db_url = settings.db_url_async.replace("postgresql+asyncpg://", "postgresql://")

    try:
        # Connect to database
        conn = await asyncpg.connect(db_url)
        logger.info("✅ Connected to database")

        try:
            # Create migrations tracking table
            await create_migrations_table(conn)

            # Get applied migrations
            applied = await get_applied_migrations(conn)
            logger.info(f"Already applied: {len(applied)} migration(s)")

            # Apply pending migrations
            pending = [f for f in migration_files if f.name not in applied]

            if not pending:
                logger.info("✅ All migrations already applied")
                return

            logger.info(f"Pending migrations: {len(pending)}")

            for migration_file in pending:
                await apply_migration(conn, migration_file)

            logger.info("")
            logger.info("=" * 60)
            logger.info(f"✅ Successfully applied {len(pending)} migration(s)")
            logger.info("=" * 60)

        finally:
            await conn.close()

    except Exception as e:
        logger.error(f"❌ Migration failed: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(run_migrations())
