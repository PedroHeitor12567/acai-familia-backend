from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.persistence.base import Base


class DispositivoModel(Base):
    """Uma linha por pareamento: primeiro só com o código (hash), depois com o token (hash)."""

    __tablename__ = "dispositivos"

    id: Mapped[int] = mapped_column(primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), index=True)
    nome: Mapped[str | None] = mapped_column(String(60), nullable=True)
    codigo_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    codigo_expira_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    pareado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ultimo_uso_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revogado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    push_endpoint: Mapped[str | None] = mapped_column(Text, nullable=True)
    push_p256dh: Mapped[str | None] = mapped_column(String(255), nullable=True)
    push_auth: Mapped[str | None] = mapped_column(String(64), nullable=True)
