"""perfis e local do item

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table("rule_result")
    op.add_column("item", sa.Column("city", sa.Text(), nullable=True))
    op.add_column("item", sa.Column("state", sa.Text(), nullable=True))
    op.add_column("item", sa.Column("modality", sa.Text(), nullable=True))
    op.add_column("item", sa.Column("profiles", postgresql.ARRAY(sa.Text()), nullable=False))
    op.alter_column("item_version", "text", existing_type=sa.TEXT(), nullable=False)
    op.drop_column("item_version", "raw")
    op.add_column("job_state", sa.Column("profiles_hash", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("job_state", "profiles_hash")
    op.add_column(
        "item_version",
        sa.Column(
            "raw", postgresql.JSONB(astext_type=sa.Text()), autoincrement=False, nullable=True
        ),
    )
    op.alter_column("item_version", "text", existing_type=sa.TEXT(), nullable=True)
    op.drop_column("item", "profiles")
    op.drop_column("item", "modality")
    op.drop_column("item", "state")
    op.drop_column("item", "city")
    op.create_table(
        "rule_result",
        sa.Column("item_version_id", sa.BIGINT(), autoincrement=False, nullable=False),
        sa.Column("rules_hash", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("accepted", sa.BOOLEAN(), autoincrement=False, nullable=False),
        sa.Column("reasons", postgresql.ARRAY(sa.TEXT()), autoincrement=False, nullable=False),
        sa.ForeignKeyConstraint(
            ["item_version_id"],
            ["item_version.id"],
            name=op.f("fk_rule_result_item_version_id_item_version"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("item_version_id", "rules_hash", name=op.f("pk_rule_result")),
    )
