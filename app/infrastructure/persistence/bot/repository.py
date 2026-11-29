from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.bot.ports import FiltrosMensagem, MensagemRegistrada
from app.domain.bot.entidades import (
    Conversa,
    EstadoConversa,
    MensagemEntrada,
    StatusMensagem,
    StatusResposta,
)
from app.domain.bot.regras import limpar_texto, rascunho_de_dict, rascunho_para_dict
from app.domain.comandas.entities import OrigemComanda, StatusComanda
from app.infrastructure.persistence.bot.models import (
    ConversaWhatsappModel,
    WhatsappMensagemModel,
)
from app.infrastructure.persistence.comandas.models import ComandaModel


def _utc(valor: datetime | None) -> datetime | None:
    """SQLite devolve datas sem fuso; o domínio sempre trabalha em UTC."""
    if valor is not None and valor.tzinfo is None:
        return valor.replace(tzinfo=UTC)
    return valor


def _registrada(m: WhatsappMensagemModel) -> MensagemRegistrada:
    return MensagemRegistrada(
        id=m.id,
        message_id=m.message_id,
        wa_id=m.wa_id,
        direcao=m.direcao,
        tipo=m.tipo,
        texto=m.texto,
        status=StatusMensagem(m.status),
        erro=m.erro,
        comanda_id=m.comanda_id,
        resposta_status=StatusResposta(m.resposta_status),
        recebida_em=_utc(m.recebida_em) or m.recebida_em,
        processada_em=_utc(m.processada_em),
    )


class SqlAlchemyBotRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def registrar_entrada(self, mensagem: MensagemEntrada, recebida_em: datetime) -> bool:
        try:
            # SAVEPOINT: o conflito de `message_id` desfaz só este INSERT, não a transação.
            async with self._s.begin_nested():
                self._s.add(
                    WhatsappMensagemModel(
                        message_id=mensagem.message_id[:128],
                        wa_id=mensagem.wa_id[:32],
                        direcao="entrada",
                        tipo=mensagem.tipo[:20],
                        texto=mensagem.texto,
                        status=str(StatusMensagem.RECEBIDA),
                        resposta_status=str(StatusResposta.NAO_ENVIADA),
                        recebida_em=recebida_em,
                    )
                )
        except IntegrityError:
            return False
        return True

    async def atualizar_perfil(self, wa_id: str, nome_perfil: str | None, agora: datetime) -> None:
        nome = limpar_texto(nome_perfil)[:120] if nome_perfil else None
        conversa = await self._s.get(ConversaWhatsappModel, wa_id[:32])
        if conversa is None:
            try:
                async with self._s.begin_nested():
                    self._s.add(
                        ConversaWhatsappModel(
                            wa_id=wa_id[:32],
                            nome_perfil=nome or None,
                            estado=str(EstadoConversa.LIVRE),
                            atualizado_em=agora,
                        )
                    )
            except IntegrityError:  # outra entrega criou ao mesmo tempo
                return
        elif nome:
            conversa.nome_perfil = nome
            await self._s.flush()

    async def reservar(self, message_id: str) -> MensagemRegistrada | None:
        resultado = await self._s.execute(
            update(WhatsappMensagemModel)
            .where(
                WhatsappMensagemModel.message_id == message_id,
                WhatsappMensagemModel.status == str(StatusMensagem.RECEBIDA),
            )
            .values(status=str(StatusMensagem.PROCESSANDO))
        )
        if resultado.rowcount != 1:  # type: ignore[attr-defined]
            return None
        return _registrada(await self._modelo(message_id))

    async def _modelo(self, message_id: str) -> WhatsappMensagemModel:
        m = await self._s.scalar(
            select(WhatsappMensagemModel)
            .where(WhatsappMensagemModel.message_id == message_id)
            .execution_options(populate_existing=True)
        )
        if m is None:
            raise LookupError("mensagem não encontrada")
        return m

    async def finalizar(
        self,
        message_id: str,
        status: StatusMensagem,
        processada_em: datetime,
        *,
        erro: str | None = None,
        resposta_status: StatusResposta | None = None,
        comanda_id: int | None = None,
    ) -> None:
        m = await self._modelo(message_id)
        m.status = str(status)
        m.processada_em = processada_em
        m.erro = erro[:255] if erro else None
        if resposta_status is not None:
            m.resposta_status = str(resposta_status)
        if comanda_id is not None:
            m.comanda_id = comanda_id
        await self._s.flush()

    async def registrar_resposta(self, message_id: str, resposta_status: StatusResposta) -> None:
        m = await self._modelo(message_id)
        m.resposta_status = str(resposta_status)
        await self._s.flush()

    async def listar_mensagens(
        self, filtros: FiltrosMensagem, limit: int, offset: int
    ) -> tuple[list[MensagemRegistrada], int]:
        condicoes: list[ColumnElement[bool]] = []
        if filtros.status is not None:
            condicoes.append(WhatsappMensagemModel.status == str(filtros.status))
        if filtros.wa_id:
            condicoes.append(WhatsappMensagemModel.wa_id == filtros.wa_id)
        if filtros.de is not None:
            condicoes.append(WhatsappMensagemModel.recebida_em >= filtros.de)
        if filtros.ate is not None:
            condicoes.append(WhatsappMensagemModel.recebida_em <= filtros.ate)
        total = await self._s.scalar(
            select(func.count()).select_from(WhatsappMensagemModel).where(*condicoes)
        )
        linhas = await self._s.scalars(
            select(WhatsappMensagemModel)
            .where(*condicoes)
            .order_by(WhatsappMensagemModel.recebida_em.desc(), WhatsappMensagemModel.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return [_registrada(m) for m in linhas.all()], total or 0

    async def contar_ultimas_24h(self, agora: datetime) -> tuple[int, int]:
        desde = agora - timedelta(hours=24)
        base = WhatsappMensagemModel.recebida_em >= desde
        total = await self._s.scalar(
            select(func.count()).select_from(WhatsappMensagemModel).where(base)
        )
        falhas = await self._s.scalar(
            select(func.count())
            .select_from(WhatsappMensagemModel)
            .where(base, WhatsappMensagemModel.status == str(StatusMensagem.FALHOU))
        )
        return total or 0, falhas or 0

    async def anular_textos_antes(self, limite: datetime) -> int:
        resultado = await self._s.execute(
            update(WhatsappMensagemModel)
            .where(
                WhatsappMensagemModel.recebida_em < limite,
                WhatsappMensagemModel.texto.is_not(None),
            )
            .values(texto=None)
        )
        return int(resultado.rowcount or 0)  # type: ignore[attr-defined]

    async def obter_conversa(self, wa_id: str) -> Conversa | None:
        m = await self._s.scalar(
            select(ConversaWhatsappModel)
            .where(ConversaWhatsappModel.wa_id == wa_id)
            .execution_options(populate_existing=True)
        )
        if m is None:
            return None
        return Conversa(
            wa_id=m.wa_id,
            estado=EstadoConversa(m.estado),
            nome_perfil=m.nome_perfil,
            rascunho=rascunho_de_dict(m.rascunho) if m.rascunho else None,
            expira_em=_utc(m.expira_em),
            atualizado_em=_utc(m.atualizado_em),
        )

    async def salvar_conversa(self, conversa: Conversa) -> None:
        m = await self._s.get(ConversaWhatsappModel, conversa.wa_id)
        if m is None:
            m = ConversaWhatsappModel(wa_id=conversa.wa_id)
            self._s.add(m)
        m.nome_perfil = conversa.nome_perfil
        m.estado = str(conversa.estado)
        m.rascunho = rascunho_para_dict(conversa.rascunho) if conversa.rascunho else None
        m.expira_em = conversa.expira_em
        m.atualizado_em = conversa.atualizado_em or datetime.now(UTC)
        await self._s.flush()

    async def contar_comandas_abertas(self, wa_id: str) -> int:
        total = await self._s.scalar(
            select(func.count())
            .select_from(ComandaModel)
            .where(
                ComandaModel.origem == str(OrigemComanda.WHATSAPP),
                ComandaModel.status == str(StatusComanda.ABERTA),
                ComandaModel.cliente_contato == wa_id,
            )
        )
        return total or 0
