"""row level security

Revision ID: 3dba5e711b4f
Revises: 6bb685201042
Create Date: 2026-12-14 16:39:28.871562

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3dba5e711b4f'
down_revision: Union[str, Sequence[str], None] = '6bb685201042'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Postgres row-level security (RLS): the database itself refuses rows from another company, or rows
# this role may not change, even if the API has a bug. The API tells Postgres who is asking by setting
# app.company_id / app.user_id / app.role (and app.system for trusted server paths) at the start of
# every transaction: see app/db.py.

FUNCTIONS = """
CREATE FUNCTION app_company() RETURNS bigint LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.company_id', true), '')::bigint $$;
CREATE FUNCTION app_user() RETURNS bigint LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.user_id', true), '')::bigint $$;
CREATE FUNCTION app_role() RETURNS text LANGUAGE sql STABLE
    AS $$ SELECT coalesce(current_setting('app.role', true), '') $$;
CREATE FUNCTION app_system() RETURNS boolean LANGUAGE sql STABLE
    AS $$ SELECT coalesce(current_setting('app.system', true), '') = 'on' $$;
CREATE FUNCTION app_in_workspace(ws bigint) RETURNS boolean LANGUAGE sql STABLE
    AS $$ SELECT EXISTS (SELECT 1 FROM workspace_members m WHERE m.workspace_id = ws AND m.user_id = app_user()) $$;
"""

TABLES = ("workspaces", "workspace_members", "links", "link_shares", "clicks")

POLICIES = """
-- Same company may read workspace rows (names show on shared links); only Coordinators change them.
CREATE POLICY ws_read   ON workspaces FOR SELECT USING (company_id = app_company());
CREATE POLICY ws_insert ON workspaces FOR INSERT WITH CHECK (company_id = app_company() AND app_role() = 'coordinator');
CREATE POLICY ws_update ON workspaces FOR UPDATE
    USING (company_id = app_company() AND app_role() = 'coordinator')
    WITH CHECK (company_id = app_company() AND app_role() = 'coordinator');

CREATE POLICY wm_read   ON workspace_members FOR SELECT USING (company_id = app_company());
CREATE POLICY wm_insert ON workspace_members FOR INSERT WITH CHECK (company_id = app_company() AND app_role() = 'coordinator');
CREATE POLICY wm_delete ON workspace_members FOR DELETE USING (company_id = app_company() AND app_role() = 'coordinator');

-- See a link: member of its workspace, or an unexpired share with you.
CREATE POLICY links_read ON links FOR SELECT USING (
    company_id = app_company() AND (
        app_in_workspace(workspace_id)
        OR EXISTS (SELECT 1 FROM link_shares s
                   WHERE s.link_id = links.id AND s.user_id = app_user() AND s.expires_at > now())));
CREATE POLICY links_insert ON links FOR INSERT WITH CHECK (
    company_id = app_company() AND app_role() IN ('coordinator', 'member')
    AND owner_id = app_user() AND app_in_workspace(workspace_id));
-- Change a link: Coordinator in its workspace, or the Member who owns it.
CREATE POLICY links_update ON links FOR UPDATE
    USING (company_id = app_company() AND app_in_workspace(workspace_id)
           AND (app_role() = 'coordinator' OR (app_role() = 'member' AND owner_id = app_user())))
    WITH CHECK (company_id = app_company() AND app_in_workspace(workspace_id)
           AND (app_role() = 'coordinator' OR (app_role() = 'member' AND owner_id = app_user())));

CREATE POLICY ls_read   ON link_shares FOR SELECT USING (company_id = app_company());
CREATE POLICY ls_insert ON link_shares FOR INSERT WITH CHECK (company_id = app_company() AND app_role() IN ('coordinator', 'member'));
CREATE POLICY ls_update ON link_shares FOR UPDATE
    USING (company_id = app_company() AND app_role() IN ('coordinator', 'member'))
    WITH CHECK (company_id = app_company() AND app_role() IN ('coordinator', 'member'));
CREATE POLICY ls_delete ON link_shares FOR DELETE USING (company_id = app_company() AND app_role() IN ('coordinator', 'member'));

-- Clicks are written only by the redirect (system); the company can read its own.
CREATE POLICY clicks_read ON clicks FOR SELECT USING (company_id = app_company());
"""


def run_each(sql: str) -> None:
    """asyncpg runs one statement per call, so split on the ';' that ends each one."""
    without_comments = "\n".join(line for line in sql.splitlines() if not line.strip().startswith("--"))
    for statement in without_comments.split(";\n"):
        if statement.strip():
            op.execute(statement.strip().rstrip(";"))


def upgrade() -> None:
    run_each(FUNCTIONS)
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # FORCE: the rules apply to the table owner too. Our app connects as the owner (snip_app),
        # so without FORCE every policy would be skipped.
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        # Trusted server paths (public redirect, test clean-up) set app.system = 'on'.
        op.execute(f"CREATE POLICY {table}_system ON {table} USING (app_system()) WITH CHECK (app_system())")
    run_each(POLICIES)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
        policies = op.get_bind().exec_driver_sql(
            f"SELECT policyname FROM pg_policies WHERE tablename = '{table}'").scalars().all()
        for name in policies:
            op.execute(f"DROP POLICY {name} ON {table}")
    op.execute("DROP FUNCTION app_in_workspace(bigint), app_system(), app_role(), app_user(), app_company()")
