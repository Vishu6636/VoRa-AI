#!/usr/bin/env python3
"""Create a compressed logical SQL snapshot of the VoRa Postgres schema outside the repo."""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_database_url() -> str:
    """Resolve DATABASE_URL from process env or repo .env without printing secrets."""
    raw = os.environ.get("DATABASE_URL", "").strip()
    if not raw:
        env_path = REPO_ROOT / ".env"
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("DATABASE_URL="):
                    raw = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    if not raw:
        raise RuntimeError("DATABASE_URL is not configured in environment or .env")
    return raw.replace("postgresql+psycopg://", "postgresql://", 1)


def _sql_literal(val: Any) -> str:
    """Format a Python column value into a safe PostgreSQL SQL literal."""
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, (int, float)):
        return repr(val)
    if isinstance(val, bytes):
        return "'\\x" + val.hex() + "'::bytea"
    if isinstance(val, uuid.UUID):
        return "'" + str(val) + "'::uuid"
    if isinstance(val, datetime):
        return "'" + val.isoformat().replace("'", "''") + "'::timestamptz"
    if isinstance(val, (dict, list)):
        text_val = json.dumps(val, ensure_ascii=False)
        return "'" + text_val.replace("'", "''") + "'"
    return "'" + str(val).replace("'", "''") + "'"


def export_logical_backup(out_path: Path) -> tuple[int, int]:
    """Export public schema tables, indexes, and row INSERT statements to gzipped SQL."""
    resolved = out_path.resolve()
    try:
        resolved.relative_to(REPO_ROOT.resolve())
        raise RuntimeError(f"Refusing to write backup inside repository: {resolved}")
    except ValueError:
        pass

    resolved.parent.mkdir(parents=True, exist_ok=True)
    db_url = _load_database_url()
    table_count = 0
    row_count = 0

    with psycopg.connect(db_url, connect_timeout=15) as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT tablename
                FROM pg_tables
                WHERE schemaname = 'public'
                ORDER BY tablename ASC
                """
            )
            tables = [r[0] for r in cur.fetchall()]
            table_count = len(tables)

            with gzip.open(resolved, "wt", encoding="utf-8") as gz:
                gz.write("-- VoRa AI Logical Postgres Snapshot (gzipped SQL)\n")
                gz.write(f"-- Tables exported: {table_count}\n\n")

                cur.execute(
                    """
                    SELECT indexdef
                    FROM pg_indexes
                    WHERE schemaname = 'public'
                    ORDER BY tablename, indexname
                    """
                )
                for (idx_def,) in cur.fetchall():
                    gz.write(f"-- INDEX: {idx_def};\n")
                gz.write("\n")

                for table in tables:
                    cur.execute(f'SELECT * FROM "public"."{table}"')
                    cols = [desc.name for desc in cur.description or []]
                    rows = cur.fetchall()
                    gz.write(f"-- Table: {table} ({len(rows)} rows)\n")
                    col_list = ", ".join(f'"{c}"' for c in cols)
                    for row in rows:
                        row_count += 1
                        vals = ", ".join(_sql_literal(v) for v in row)
                        gz.write(f'INSERT INTO "public"."{table}" ({col_list}) VALUES ({vals});\n')
                    gz.write("\n")

    return table_count, row_count


def main() -> int:
    """CLI entrypoint for writing off-repo compressed database backup."""
    default_dir = Path.home() / "vora-backups"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    parser = argparse.ArgumentParser(description="Export compressed logical Postgres backup outside repo")
    parser.add_argument(
        "--out",
        default=str(default_dir / f"vora_backup_{stamp}.sql.gz"),
        help="Destination .sql.gz path strictly outside the git repository.",
    )
    args = parser.parse_args()
    tables, rows = export_logical_backup(Path(args.out))
    out_file = Path(args.out).resolve()
    size_kb = round(out_file.stat().st_size / 1024.0, 2)
    print(f"BACKUP_OK path={out_file} tables={tables} rows={rows} size_kb={size_kb}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
