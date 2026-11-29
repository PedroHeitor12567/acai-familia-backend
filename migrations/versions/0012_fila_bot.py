"""fila do bot: a tabela whatsapp_mensagens vira a fila do worker

Revision ID: 0012
Revises: 0011

Aditiva (colunas com default/nullable e um índice): a versão anterior do código continua
funcionando durante o deploy.
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "whatsapp_mensagens",
        sa.Column("tentativas", sa.Integer, nullable=False, server_default="0"),
    )
    op.add_column(
        "whatsapp_mensagens", sa.Column("reservada_em", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        "ix_whatsapp_mensagens_fila",
        "whatsapp_mensagens",
        ["recebida_em"],
        postgresql_where=sa.text("status = 'recebida'"),
        sqlite_where=sa.text("status = 'recebida'"),
    )


def downgrade() -> None:
    op.drop_index("ix_whatsapp_mensagens_fila", table_name="whatsapp_mensagens")
    op.drop_column("whatsapp_mensagens", "reservada_em")
    op.drop_column("whatsapp_mensagens", "tentativas")
