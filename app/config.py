"""Application configuration, read once from environment variables.

Secrets (database URLs, bearer tokens) only ever come from the environment.
Nothing secret is hardcoded here.
"""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    migration_database_url: str
    db_pool_max_size: int
    log_level: str


def load_settings() -> Settings:
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set")
    # Migrations should use a direct (non-pooled) connection; fall back to the app URL.
    migration_url = os.environ.get("MIGRATION_DATABASE_URL", "").strip() or database_url
    return Settings(
        database_url=database_url,
        migration_database_url=migration_url,
        db_pool_max_size=int(os.environ.get("DB_POOL_MAX_SIZE", "5")),
        log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    )
