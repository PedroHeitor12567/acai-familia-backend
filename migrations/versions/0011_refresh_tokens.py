"""refresh tokens com rotação e revogação

Revision ID: 0011
Revises: 0010

Aditiva: tabela nova. Refresh emitidos antes desta versão não existem na tabela e são
rejeitados (todos relogam uma vez).
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "refresh_tokens",
        sa.Column("jti", sa.String(32), primary_key=True),
        sa.Column("usuario_id", sa.Integer, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("familia_id", sa.String(32), nullable=False),
        sa.Column("emitido_em", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expira_em", sa.DateTime(timezone=True), nullable=False),
        sa.Column("usado_em", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revogado_em", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motivo_revogacao", sa.String(30), nullable=True),
        sa.CheckConstraint(
            "motivo_revogacao IS NULL OR motivo_revogacao IN ('reuso','usuario_inativo',"
            "'senha_alterada','senha_redefinida','desativado','papel_alterado','logout',"
            "'logout_todos')",
            name="ck_refresh_tokens_motivo",
        ),
    )
    op.create_index("ix_refresh_tokens_usuario_id", "refresh_tokens", ["usuario_id"])
    op.create_index("ix_refresh_tokens_familia_id", "refresh_tokens", ["familia_id"])
    op.create_index("ix_refresh_tokens_expira_em", "refresh_tokens", ["expira_em"])


def downgrade() -> None:
    op.drop_index("ix_refresh_tokens_expira_em", table_name="refresh_tokens")
    op.drop_index("ix_refresh_tokens_familia_id", table_name="refresh_tokens")
    op.drop_index("ix_refresh_tokens_usuario_id", table_name="refresh_tokens")
    op.drop_table("refresh_tokens")
