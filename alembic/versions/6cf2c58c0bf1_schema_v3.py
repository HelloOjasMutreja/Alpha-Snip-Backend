"""schema v3

Revision ID: 6cf2c58c0bf1
Revises: 704b52a14fad
Create Date: 2026-12-14 11:42:38.147572

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '6cf2c58c0bf1'
down_revision: Union[str, Sequence[str], None] = '704b52a14fad'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass

from alembic import op
import sqlalchemy as sa

ID_TABLES = ("companies", "users", "login_otps", "sessions", "audit_logs")
FK_COLUMNS = [
    ("users", "company_id"), ("users", "disabled_by_id"),
    ("login_otps", "user_id"), ("sessions", "user_id"),
    ("audit_logs", "company_id"), ("audit_logs", "actor_id"), ("audit_logs", "target_user_id"),
]


def upgrade() -> None:
    # 1. password_reset_tokens is replaced by magic_links (created at the end)
    op.drop_table("password_reset_tokens")

    # 2. bigint ids. Alter the sequences too, or they still stop at ~2.1 billion
    for table in ID_TABLES:
        op.alter_column(table, "id", type_=sa.BigInteger(), existing_type=sa.Integer())
        op.execute(f"ALTER SEQUENCE {table}_id_seq AS bigint")
    for table, col in FK_COLUMNS:
        op.alter_column(table, col, type_=sa.BigInteger(), existing_type=sa.Integer())

    # 3. companies.tenant_id: the server default fills existing rows automatically
    op.add_column(
        "companies",
        sa.Column("tenant_id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
    )
    op.create_unique_constraint(op.f("uq_companies_tenant_id"), "companies", ["tenant_id"])

    # 4. roles renamed. Rows keep their ids, so users keep their role
    op.execute("UPDATE roles SET name = 'maintainer' WHERE name = 'coordinator'")
    op.execute("UPDATE roles SET name = 'user' WHERE name = 'member'")

    # 5. RENAME email -> company_email. Autogenerate would have dropped it (data lost!)
    op.alter_column("users", "email", new_column_name="company_email",
                    nullable=True, existing_type=sa.String(254))
    op.execute("ALTER TABLE users RENAME CONSTRAINT uq_users_email TO uq_users_company_email")
    op.alter_column("users", "password_hash", nullable=True, existing_type=sa.String(255))

    # 6. New required columns: add nullable -> backfill -> NOT NULL
    op.add_column("users", sa.Column("username", sa.String(50), nullable=True))
    op.add_column("users", sa.Column("personal_email", sa.String(254), nullable=True))
    op.execute("""
        UPDATE users
        SET username = split_part(company_email, '@', 1) || '_' || id,
            personal_email = company_email
    """)
    op.alter_column("users", "username", nullable=False, existing_type=sa.String(50))
    op.alter_column("users", "personal_email", nullable=False, existing_type=sa.String(254))
    op.create_unique_constraint(op.f("uq_users_username"), "users", ["username"])
    op.create_unique_constraint(op.f("uq_users_personal_email"), "users", ["personal_email"])

    # 7. Activation replaces email verification and temporary passwords
    op.add_column("users", sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE users SET activated_at = created_at")  # existing users count as active
    op.add_column("users", sa.Column("invited_by_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(op.f("fk_users_invited_by_id_users"), "users", "users",
                          ["invited_by_id"], ["id"], ondelete="SET NULL")
    for col in ("email_verified_at", "must_change_password", "temp_password_expires_at", "totp_secret"):
        op.drop_column("users", col)

    # 8. login_otps are only for login now
    op.drop_column("login_otps", "purpose")

    # 9. magic_links (invite + reset). Constraint names written out to match NAMING
    op.create_table(
        "magic_links",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("purpose", sa.String(10), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_magic_links_user_id_users"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_magic_links")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_magic_links_token_hash")),
        sa.UniqueConstraint("user_id", "purpose", name=op.f("uq_magic_links_user_id")),
    )


def downgrade() -> None:
    # The reverse. It's lossy: invited users who never activated have no
    # company_email, so they can't fit the old NOT NULL email column and are deleted.
    op.drop_table("magic_links")
    op.add_column("login_otps", sa.Column("purpose", sa.String(20), server_default="login", nullable=False))

    op.add_column("users", sa.Column("totp_secret", sa.String(64), nullable=True))
    op.add_column("users", sa.Column("temp_password_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("must_change_password", sa.Boolean(),
                                     server_default=sa.text("false"), nullable=False))
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint(op.f("fk_users_invited_by_id_users"), "users", type_="foreignkey")
    op.drop_column("users", "invited_by_id")
    op.drop_column("users", "activated_at")
    op.drop_constraint(op.f("uq_users_personal_email"), "users", type_="unique")
    op.drop_constraint(op.f("uq_users_username"), "users", type_="unique")
    op.drop_column("users", "personal_email")
    op.drop_column("users", "username")

    op.execute("DELETE FROM users WHERE company_email IS NULL OR password_hash IS NULL")
    op.alter_column("users", "password_hash", nullable=False, existing_type=sa.String(255))
    op.execute("ALTER TABLE users RENAME CONSTRAINT uq_users_company_email TO uq_users_email")
    op.alter_column("users", "company_email", new_column_name="email",
                    nullable=False, existing_type=sa.String(254))

    op.execute("UPDATE roles SET name = 'coordinator' WHERE name = 'maintainer'")
    op.execute("UPDATE roles SET name = 'member' WHERE name = 'user'")
    op.drop_constraint(op.f("uq_companies_tenant_id"), "companies", type_="unique")
    op.drop_column("companies", "tenant_id")

    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_password_reset_tokens_user_id_users"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_password_reset_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_password_reset_tokens_token_hash")),
        sa.UniqueConstraint("user_id", name=op.f("uq_password_reset_tokens_user_id")),
    )

    for table, col in FK_COLUMNS + [("password_reset_tokens", "user_id")]:
        op.alter_column(table, col, type_=sa.Integer(), existing_type=sa.BigInteger())
    for table in ID_TABLES:
        op.execute(f"ALTER SEQUENCE {table}_id_seq AS integer")
        op.alter_column(table, "id", type_=sa.Integer(), existing_type=sa.BigInteger())