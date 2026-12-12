"""Baseline extension setup (vector + pg_trgm)

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-11
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001_baseline"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Ensure pgvector and pg_trgm extensions exist."""
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
                CREATE EXTENSION vector;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm') THEN
                CREATE EXTENSION pg_trgm;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    """Revert baseline migration cleanly without breaking managed extensions."""
    op.execute("SELECT 1;")
