from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.persistence.base import Base


class RefreshTokenModel(Base):
    __tablename__ = "refresh_tokens"
    __table_args__ = (
        CheckConstraint(
            "motivo_revogacao IS NULL OR motivo_revogacao IN ('reuso','usuario_inativo',"
            "'senha_alterada','senha_redefinida','desativado','papel_alterado','logout',"
            "'logout_todos')",
            name="ck_refresh_tokens_motivo",
        ),
    )

    jti: Mapped[str] = mapped_column(String(32), primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), index=True)
    familia_id: Mapped[str] = mapped_column(String(32), index=True)
    emitido_em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    usado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revogado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    motivo_revogacao: Mapped[str | None] = mapped_column(String(30), nullable=True)
