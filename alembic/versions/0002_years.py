"""학년도 생성 시각 및 단일 활성 연도 제약."""

from sqlalchemy import inspect

from alembic import context, op

revision = "0002_years"
down_revision = "0002_cert_policy_default_b"


def upgrade():
    offline = context.is_offline_mode()
    inspector = None if offline else inspect(op.get_bind())
    if offline or "created_at" not in {c["name"] for c in inspector.get_columns("academic_years")}:
        op.execute("ALTER TABLE academic_years ADD COLUMN created_at DATETIME NULL")
    if offline or "uq_single_active" not in {i["name"] for i in inspector.get_indexes("academic_years")}:
        op.execute("""ALTER TABLE academic_years
            ADD UNIQUE INDEX uq_single_active ((CASE WHEN status='ACTIVE' THEN 1 ELSE NULL END))""")
    op.execute("ALTER TABLE academic_years MODIFY COLUMN created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP")


def downgrade():
    op.execute("ALTER TABLE academic_years DROP INDEX uq_single_active, DROP COLUMN created_at")
