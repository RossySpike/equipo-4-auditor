"""Apply the AG-AUD PostgreSQL migrations idempotently.

Usage:
    AUDITOR_DATABASE_URL=postgresql://... python3 scripts/init_db.py
    python3 scripts/init_db.py --url postgresql://...
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS = PROJECT_ROOT / "migrations"
DEFAULT_MIGRATION = MIGRATIONS / "001_audit_trace.sql"


def apply_migration(database_url: str, migration: Path = DEFAULT_MIGRATION) -> None:
    import psycopg

    sql = migration.read_text(encoding="utf-8")
    with psycopg.connect(database_url, autocommit=True) as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url",
        default=os.environ.get("AUDITOR_DATABASE_URL"),
        help="PostgreSQL DSN (defaults to AUDITOR_DATABASE_URL)",
    )
    parser.add_argument(
        "--migration",
        type=Path,
        default=DEFAULT_MIGRATION,
        help="Migration file inside migrations/",
    )
    args = parser.parse_args(argv)

    if not args.url:
        print("AUDITOR_DATABASE_URL is required", file=sys.stderr)
        return 2
    if not args.migration.is_file():
        print(f"migration not found: {args.migration}", file=sys.stderr)
        return 2

    apply_migration(args.url, args.migration)
    print(f"applied {args.migration.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
