from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.application.bot.dto import StatusBot
from app.application.bot.ports import EstadoConexao, MensagemRegistrada
from app.domain.bot.entidades import StatusMensagem, StatusResposta
from app.domain.bot.regras import mascarar_wa_id


class MensagemBotOut(BaseModel):
    """Log do que o bot fez. O número sai **sempre mascarado** e o texto da mensagem não é
    exposto (dado pessoal): o que importa para o gestor é status, falha e comanda gerada."""

    id: int
    wa_id: str
    direcao: str
    tipo: str
    status: StatusMensagem
    erro: str | None
    comanda_id: int | None
    resposta_status: StatusResposta
    recebida_em: datetime
    processada_em: datetime | None

    @classmethod
    def de_entidade(cls, m: MensagemRegistrada) -> "MensagemBotOut":
        return cls(
            id=m.id,
            wa_id=mascarar_wa_id(m.wa_id),
            direcao=m.direcao,
            tipo=m.tipo,
            status=m.status,
            erro=m.erro,
            comanda_id=m.comanda_id,
            resposta_status=m.resposta_status,
            recebida_em=m.recebida_em,
            processada_em=m.processada_em,
        )


class PaginaMensagensBotOut(BaseModel):
    itens: list[MensagemBotOut]
    total: int
    limit: int
    offset: int


class StatusBotOut(BaseModel):
    ativo: bool
    mensagens_24h: int
    falhas_24h: int
    chamadas_gemini_hoje: int
    teto_gemini_dia: int
    fila_pendente: int
    mais_antiga_s: int | None
    worker_ativo: bool | None

    @classmethod
    def de_entidade(cls, s: StatusBot) -> "StatusBotOut":
        return cls(
            ativo=s.ativo,
            mensagens_24h=s.mensagens_24h,
            falhas_24h=s.falhas_24h,
            chamadas_gemini_hoje=s.chamadas_gemini_hoje,
            teto_gemini_dia=s.teto_gemini_dia,
            fila_pendente=s.fila_pendente,
            mais_antiga_s=s.mais_antiga_s,
            worker_ativo=s.worker_ativo,
        )


class ConexaoOut(BaseModel):
    """Situação da conexão por QR code. `qrcode` é um data URI PNG para usar em `<img src>`;
    ele expira em segundos, então chame `POST /bot/conexao` de novo para renovar."""

    status: Literal["desconectado", "aguardando_qr", "conectado"]
    qrcode: str | None
    numero: str | None

    @classmethod
    def de_entidade(cls, e: EstadoConexao) -> "ConexaoOut":
        return cls(status=e.status, qrcode=e.qrcode, numero=e.numero_mascarado)
