"""학년도 생성 시각 및 단일 활성 연도 제약."""

from alembic import op

revision = "0002_years"
down_revision = "0002_cert_policy_default_b"


def upgrade():
    op.execute("""ALTER TABLE academic_years
        ADD COLUMN created_at DATETIME NULL,
        ADD UNIQUE INDEX uq_single_active ((CASE WHEN status='ACTIVE' THEN 1 ELSE NULL END))""")
    op.execute("ALTER TABLE academic_years MODIFY COLUMN created_at DATETIME NULL DEFAULT CURRENT_TIMESTAMP")


def downgrade():
    op.execute("ALTER TABLE academic_years DROP INDEX uq_single_active, DROP COLUMN created_at")
