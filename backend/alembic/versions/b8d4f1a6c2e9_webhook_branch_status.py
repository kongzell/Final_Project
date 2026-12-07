"""webhook branch + target status

เก็บ branch และสถานะปลายทางของแต่ละเหตุการณ์ ให้การยืนยันข้อเสนอ AI
ผูกการ์ดกับ branch ได้ และย้อนดูได้ว่า PR ถูกปิดหรือ merge ไปแล้วหรือยัง

Revision ID: b8d4f1a6c2e9
Revises: e3a5c7e9f1b2
Create Date: 2026-12-07

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b8d4f1a6c2e9'
down_revision: Union[str, Sequence[str], None] = 'e3a5c7e9f1b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # nullable ทั้งคู่ — แถวเก่าไม่มีข้อมูลนี้ ระบบถือว่าเป็นการส่งตรวจตามพฤติกรรมเดิม
    op.add_column('webhook_events', sa.Column('branch', sa.String(length=255), nullable=True))
    op.add_column('webhook_events', sa.Column('target_status', sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column('webhook_events', 'target_status')
    op.drop_column('webhook_events', 'branch')
