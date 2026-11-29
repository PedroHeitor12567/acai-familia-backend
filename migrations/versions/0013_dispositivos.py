"""dispositivos pareados por QR code (avisos de pedidos no celular)

Revision ID: 0013
Revises: 0012

Aditiva: tabela nova, sem efeito na versão anterior do código.
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dispositivos",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("usuario_id", sa.Integer, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("nome", sa.String(60), nullable=True),
        sa.Column("codigo_hash", sa.String(64), nullable=True),
        sa.Column("codigo_expira_em", sa.DateTime(timezone=True), nullable=True),
        sa.Column("token_hash", sa.String(64), nullable=True),
        sa.Column("criado_em", sa.DateTime(timezone=True), nullable=False),
        sa.Column("pareado_em", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ultimo_uso_em", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revogado_em", sa.DateTime(timezone=True), nullable=True),
        sa.Column("push_endpoint", sa.Text, nullable=True),
        sa.Column("push_p256dh", sa.String(255), nullable=True),
        sa.Column("push_auth", sa.String(64), nullable=True),
        sa.UniqueConstraint("codigo_hash", name="uq_dispositivos_codigo_hash"),
        sa.UniqueConstraint("token_hash", name="uq_dispositivos_token_hash"),
    )
    op.create_index("ix_dispositivos_usuario_id", "dispositivos", ["usuario_id"])
    op.create_index("ix_dispositivos_codigo_expira_em", "dispositivos", ["codigo_expira_em"])


def downgrade() -> None:
    op.drop_index("ix_dispositivos_codigo_expira_em", table_name="dispositivos")
    op.drop_index("ix_dispositivos_usuario_id", table_name="dispositivos")
    op.drop_table("dispositivos")
