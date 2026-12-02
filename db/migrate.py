"""Apply the versioned found-child intake schema to the configured database."""

from pathlib import Path

import psycopg

from app.config import get_settings


def main() -> None:
    database_url = get_settings().database_url
    if not database_url:
        raise RuntimeError("DATABASE_URL is required")
    migrations = sorted((Path(__file__).parent / "migrations").glob("[0-9][0-9][0-9]_*.sql"))
    with psycopg.connect(database_url, connect_timeout=5) as connection:
        with connection.transaction():
            for migration in migrations:
                connection.execute(migration.read_text(encoding="utf-8"))
    print(f"Applied {len(migrations)} Wayfind schema migrations")


if __name__ == "__main__":
    main()
