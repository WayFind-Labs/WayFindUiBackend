"""Apply the versioned found-child intake schema to the configured database."""

from pathlib import Path

import psycopg

from app.config import get_settings


def main() -> None:
    database_url = get_settings().database_url
    if not database_url:
        raise RuntimeError("DATABASE_URL is required")
    migration = Path(__file__).parent / "migrations" / "001_found_child_reports.sql"
    with psycopg.connect(database_url, connect_timeout=5) as connection:
        with connection.transaction():
            connection.execute(migration.read_text(encoding="utf-8"))
    print("Found-child schema migration applied")


if __name__ == "__main__":
    main()
