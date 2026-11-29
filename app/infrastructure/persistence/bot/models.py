from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.persistence.base import Base, agora


class WhatsappMensagemModel(Base):
    __tablename__ = "whatsapp_mensagens"
    __table_args__ = (
        CheckConstraint("direcao IN ('entrada','saida')", name="ck_whatsapp_mensagens_direcao"),
        CheckConstraint(
            "status IN ('recebida','processando','processada','ignorada','falhou')",
            name="ck_whatsapp_mensagens_status",
        ),
        CheckConstraint(
            "resposta_status IN ('enviada','falhou','nao_enviada')",
            name="ck_whatsapp_mensagens_resposta_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[str] = mapped_column(String(128), unique=True)  # idempotência
    wa_id: Mapped[str] = mapped_column(String(32), index=True)
    direcao: Mapped[str] = mapped_column(String(10), default="entrada")
    tipo: Mapped[str] = mapped_column(String(20))
    texto: Mapped[str | None] = mapped_column(Text, nullable=True)  # anulado pela retenção
    status: Mapped[str] = mapped_column(String(12), default="recebida")
    erro: Mapped[str | None] = mapped_column(String(255), nullable=True)
    comanda_id: Mapped[int | None] = mapped_column(ForeignKey("comandas.id"), nullable=True)
    resposta_status: Mapped[str] = mapped_column(String(12), default="nao_enviada")
    recebida_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)
    processada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tentativas: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    reservada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


Index(
    "ix_whatsapp_mensagens_status_recebida_em",
    WhatsappMensagemModel.status,
    WhatsappMensagemModel.recebida_em,
)
Index(
    "ix_whatsapp_mensagens_fila",
    WhatsappMensagemModel.recebida_em,
    postgresql_where=text("status = 'recebida'"),
    sqlite_where=text("status = 'recebida'"),
)
Index(
    "ix_whatsapp_mensagens_wa_id_recebida_em",
    WhatsappMensagemModel.wa_id,
    WhatsappMensagemModel.recebida_em.desc(),
)


class ConversaWhatsappModel(Base):
    __tablename__ = "conversas_whatsapp"
    __table_args__ = (
        CheckConstraint(
            "estado IN ('livre','aguardando_confirmacao','humano')",
            name="ck_conversas_whatsapp_estado",
        ),
    )

    wa_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    nome_perfil: Mapped[str | None] = mapped_column(String(120), nullable=True)
    estado: Mapped[str] = mapped_column(String(24), default="livre")
    rascunho: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    expira_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    atualizado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)
