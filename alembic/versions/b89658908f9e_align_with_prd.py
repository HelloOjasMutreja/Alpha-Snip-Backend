"""align with PRD

Revision ID: b89658908f9e
Revises: 6cf2c58c0bf1
Create Date: 2026-12-14 16:06:28.304274

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b89658908f9e'
down_revision: Union[str, Sequence[str], None] = '6cf2c58c0bf1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE roles SET name = 'coordinator' WHERE name = 'maintainer'")
    op.execute("UPDATE roles SET name = 'member' WHERE name = 'user'")

    op.drop_column("users", "username")        # its unique constraint goes with it
    op.drop_column("users", "personal_email")
    op.alter_column("users", "company_email", new_column_name="email",
                    nullable=False, existing_type=sa.String(254))
    op.execute("ALTER TABLE users RENAME CONSTRAINT uq_users_company_email TO uq_users_email")

    op.drop_table("magic_links")
    op.create_table(
        "invites",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_by_id", sa.BigInteger(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_invites_user_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sent_by_id"], ["users.id"], name=op.f("fk_invites_sent_by_id_users"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invites")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_invites_token_hash")),
    )
    op.create_index(op.f("ix_invites_user_id"), "invites", ["user_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_invites_user_id"), table_name="invites")
    op.drop_table("invites")
    op.create_table(
        "magic_links",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("purpose", sa.String(10), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_magic_links_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_magic_links")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_magic_links_token_hash")),
        sa.UniqueConstraint("user_id", "purpose", name=op.f("uq_magic_links_user_id")),
    )
    op.execute("ALTER TABLE users RENAME CONSTRAINT uq_users_email TO uq_users_company_email")
    op.alter_column("users", "email", new_column_name="company_email",
                    nullable=True, existing_type=sa.String(254))
    op.add_column("users", sa.Column("username", sa.String(50), nullable=True))
    op.add_column("users", sa.Column("personal_email", sa.String(254), nullable=True))
    op.execute("UPDATE users SET username = split_part(company_email, '@', 1) || '_' || id, "
               "personal_email = company_email")
    op.alter_column("users", "username", nullable=False, existing_type=sa.String(50))
    op.alter_column("users", "personal_email", nullable=False, existing_type=sa.String(254))
    op.create_unique_constraint(op.f("uq_users_username"), "users", ["username"])
    op.create_unique_constraint(op.f("uq_users_personal_email"), "users", ["personal_email"])
    op.execute("UPDATE roles SET name = 'maintainer' WHERE name = 'coordinator'")
    op.execute("UPDATE roles SET name = 'user' WHERE name = 'member'")