"""Fluxo completo de uma mensagem (seção 4.1): interpreta, valida contra o cardápio, guarda o
rascunho, confirma e cria a comanda. Roda **depois** do 200 do webhook, com sessão própria.

Regra de ouro: o modelo só devolve JSON com ids; preço, nome e total vêm sempre do banco, e a
comanda só nasce depois que o cliente confirma um rascunho vigente.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.application.bot.cardapio_ativo import carregar_cardapio_ativo
from app.application.bot.dto import ConfigBot
from app.application.bot.ports import (
    ContadorGemini,
    EventoAtendente,
    Interpretador,
    LimitadorMensagens,
    Mensageiro,
    MensagemRegistrada,
    Notificador,
)
from app.application.comandas.montagem import AdicionalPedido, montar_item
from app.application.shared import telemetria
from app.application.unit_of_work import UnitOfWork
from app.domain.bot import textos
from app.domain.bot.entidades import (
    CardapioAtivo,
    Conversa,
    EstadoConversa,
    Intencao,
    Rascunho,
    ResultadoInterpretacao,
    StatusMensagem,
    StatusResposta,
)
from app.domain.bot.erros import EnvioFalhou, InterpretacaoInvalida, InterpretadorIndisponivel
from app.domain.bot.regras import (
    MAX_TEXTO_MENSAGEM,
    formatar_dinheiro,
    humano_vigente,
    mascarar_wa_id,
    montar_resumo,
    normalizar_nome_cliente,
    rascunho_expirado,
    texto_cardapio,
    validar_interpretacao,
)
from app.domain.comandas.entities import Comanda, ItemComanda, OrigemComanda
from app.domain.comandas.regras import total_comanda
from app.domain.exceptions import DomainError

_log = logging.getLogger("app.bot")


class ProcessarMensagem:
    def __init__(
        self,
        uow: UnitOfWork,
        mensageiro: Mensageiro,
        interpretador: Interpretador,
        notificador: Notificador,
        limitador: LimitadorMensagens,
        contador: ContadorGemini,
        config: ConfigBot,
        agora: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow = uow
        self._mensageiro = mensageiro
        self._interpretador = interpretador
        self._notificador = notificador
        self._limitador = limitador
        self._contador = contador
        self._cfg = config
        self._agora = agora

    async def executar(self, message_id: str, reservada: MensagemRegistrada | None = None) -> None:
        """Nunca levanta: qualquer erro inesperado vira mensagem `falhou` sem dado do cliente.

        `reservada` é a mensagem que o worker já reivindicou (`processando`); sem ela, o caso
        de uso reserva a mensagem por conta própria.
        """
        try:
            await self._processar(message_id, reservada)
        except Exception as erro:
            _log.error("bot: erro inesperado no processamento (%s)", type(erro).__name__)
            await self._tratar_falha_inesperada(message_id)

    # --- núcleo --------------------------------------------------------------------------

    async def _processar(self, message_id: str, reservada: MensagemRegistrada | None) -> None:
        bot = self._uow.bot
        msg = reservada
        if msg is None:
            msg = await bot.reservar(message_id)
            await self._uow.commit()
        if msg is None:
            return  # outro processamento já pegou (ou já foi tratada)

        agora = self._agora()
        wa_id = msg.wa_id

        if msg.comanda_id is not None:
            # Já virou comanda numa tentativa anterior: nunca criar de novo. Só fecha a
            # mensagem e reenvia a confirmação (a resposta pode ser repetida; a comanda, não).
            await self._concluir_ja_criada(msg)
            return

        limite = await self._limitador.registrar(wa_id)
        if limite == "silencio":
            await self._encerrar(msg, StatusMensagem.IGNORADA)
            return
        if limite == "aviso":
            await self._encerrar(msg, StatusMensagem.PROCESSADA, [textos.RATE_LIMIT])
            return

        if msg.tipo != "text":
            await self._encerrar(msg, StatusMensagem.PROCESSADA, [textos.NAO_TEXTO])
            return
        texto = (msg.texto or "").strip()
        if len(texto) > MAX_TEXTO_MENSAGEM:
            await self._encerrar(msg, StatusMensagem.PROCESSADA, [textos.MENSAGEM_LONGA])
            return
        if not texto:
            await self._encerrar(msg, StatusMensagem.PROCESSADA, [textos.NAO_TEXTO])
            return

        conversa = await bot.obter_conversa(wa_id) or Conversa(wa_id=wa_id)
        if humano_vigente(conversa, agora):
            await self._encerrar(msg, StatusMensagem.IGNORADA)  # o atendente está na conversa
            return
        expirou = False
        if conversa.estado is EstadoConversa.HUMANO:
            conversa.estado = EstadoConversa.LIVRE
            conversa.expira_em = None
        if rascunho_expirado(conversa, agora):
            expirou = True
            self._limpar_rascunho(conversa)

        if not await self._contador.consumir():
            eventos = [EventoAtendente("humano", self._dados_handoff(wa_id, "teto_gemini"))]
            if await self._contador.marcar_aviso_teto():
                eventos.append(EventoAtendente("teto_gemini", {"teto": self._contador.teto()}))
            await self._passar_para_humano(conversa, agora)
            await self._encerrar(msg, StatusMensagem.PROCESSADA, [textos.INSTABILIDADE], eventos)
            return

        cardapio = await carregar_cardapio_ativo(self._uow)
        if not cardapio.produtos:
            await self._passar_para_humano(conversa, agora)
            await self._encerrar(
                msg,
                StatusMensagem.PROCESSADA,
                [textos.CARDAPIO_VAZIO],
                [EventoAtendente("humano", self._dados_handoff(wa_id, "cardapio_vazio"))],
            )
            return

        try:
            try:
                bruto = await self._interpretador.interpretar(texto, cardapio)
            except InterpretadorIndisponivel:
                telemetria.contar("gemini_chamada", resultado="indisponivel")
                raise
            resultado = validar_interpretacao(bruto, cardapio, self._cfg.max_itens)
            telemetria.contar("gemini_chamada", resultado="ok")
        except (InterpretadorIndisponivel, InterpretacaoInvalida) as erro:
            if isinstance(erro, InterpretacaoInvalida):
                telemetria.contar("gemini_chamada", resultado="invalida")
            await self._passar_para_humano(conversa, agora)
            await self._encerrar(
                msg,
                StatusMensagem.FALHOU,
                [textos.INSTABILIDADE],
                [EventoAtendente("falha_gemini", self._dados_handoff(wa_id, "falha_gemini"))],
                erro=f"interpretador_{type(erro).__name__}",
            )
            return

        await self._tratar_intencao(msg, conversa, resultado, cardapio, agora, expirou)

    async def _tratar_intencao(
        self,
        msg: MensagemRegistrada,
        conversa: Conversa,
        resultado: ResultadoInterpretacao,
        cardapio: CardapioAtivo,
        agora: datetime,
        expirou: bool,
    ) -> None:
        intencao = resultado.intencao
        if intencao is Intencao.PEDIDO:
            await self._tratar_pedido(msg, conversa, resultado, cardapio, agora)
        elif intencao is Intencao.CONFIRMAR:
            if conversa.rascunho is None:
                resposta = textos.RASCUNHO_EXPIRADO if expirou else textos.CONFIRMAR_SEM_RASCUNHO
                await self._salvar_e_encerrar(msg, conversa, agora, [resposta])
            else:
                await self._confirmar(msg, conversa, cardapio, agora)
        elif intencao is Intencao.CANCELAR:
            self._limpar_rascunho(conversa)
            await self._salvar_e_encerrar(msg, conversa, agora, [textos.PEDIDO_CANCELADO])
        elif intencao is Intencao.CARDAPIO:
            partes = texto_cardapio(cardapio) or [textos.CARDAPIO_VAZIO]
            await self._salvar_e_encerrar(msg, conversa, agora, partes)
        elif intencao is Intencao.HUMANO:
            await self._passar_para_humano(conversa, agora)
            await self._encerrar(
                msg,
                StatusMensagem.PROCESSADA,
                [textos.HUMANO],
                [EventoAtendente("humano", self._dados_handoff(msg.wa_id, "cliente_pediu"))],
            )
        else:
            await self._salvar_e_encerrar(msg, conversa, agora, [textos.SAUDACAO_PADRAO])

    async def _tratar_pedido(
        self,
        msg: MensagemRegistrada,
        conversa: Conversa,
        resultado: ResultadoInterpretacao,
        cardapio: CardapioAtivo,
        agora: datetime,
    ) -> None:
        if resultado.problemas:
            resposta = textos.nao_entendi_com_problemas(resultado.problemas, resultado.duvida)
            await self._salvar_e_encerrar(msg, conversa, agora, [resposta])
            return
        if resultado.duvida or not resultado.itens:
            # Pedido ambíguo/incompleto: uma pergunta por vez, sem rascunho.
            resposta = resultado.duvida or textos.NAO_ENTENDI
            await self._salvar_e_encerrar(msg, conversa, agora, [resposta])
            return
        resumo, total = montar_resumo(resultado.itens, cardapio)
        conversa.rascunho = Rascunho(resultado.itens, total)
        conversa.estado = EstadoConversa.AGUARDANDO_CONFIRMACAO
        conversa.expira_em = agora + timedelta(minutes=self._cfg.rascunho_ttl_min)
        await self._salvar_e_encerrar(msg, conversa, agora, [textos.pergunta_confirmacao(resumo)])

    async def _confirmar(
        self, msg: MensagemRegistrada, conversa: Conversa, cardapio: CardapioAtivo, agora: datetime
    ) -> None:
        rascunho = conversa.rascunho
        if rascunho is None:  # pragma: no cover - checado por quem chama
            return
        wa_id = msg.wa_id

        if await self._uow.bot.contar_comandas_abertas(wa_id) >= self._cfg.max_comandas_abertas:
            self._limpar_rascunho(conversa)
            await self._salvar_e_encerrar(msg, conversa, agora, [textos.LIMITE_COMANDAS])
            return

        try:
            itens = await self._montar_itens(rascunho)
            novo_total = total_comanda(itens)
            if novo_total != rascunho.total:
                # O preço mudou entre o resumo e a confirmação: avisa e pede nova confirmação.
                resumo, total = montar_resumo(rascunho.itens, cardapio)
                conversa.rascunho = Rascunho(rascunho.itens, total)
                conversa.expira_em = agora + timedelta(minutes=self._cfg.rascunho_ttl_min)
                await self._salvar_e_encerrar(msg, conversa, agora, [textos.preco_mudou(resumo)])
                return
        except (DomainError, ValueError):
            await self._uow.rollback()
            self._limpar_rascunho(conversa)
            await self._salvar_e_encerrar(msg, conversa, agora, [textos.PEDIDO_INVALIDO_AGORA])
            return

        try:
            comanda = await self._uow.comandas.adicionar(
                Comanda(
                    cliente_nome=normalizar_nome_cliente(conversa.nome_perfil, wa_id),
                    aberta_em=agora,
                    origem=OrigemComanda.WHATSAPP,
                    cliente_contato=wa_id,
                    observacao="Pedido via WhatsApp",
                    aberta_por_id=None,
                )
            )
            for item in itens:
                await self._uow.comandas.adicionar_item(comanda.id_persistido, item)
            await self._uow.auditoria.registrar(
                None,
                "abrir_via_whatsapp",
                "comanda",
                str(comanda.id),
                {"message_id": msg.message_id, "qtd_itens": len(itens)},
            )
            self._limpar_rascunho(conversa)
            conversa.atualizado_em = agora
            await self._uow.bot.salvar_conversa(conversa)
            await self._uow.bot.finalizar(
                msg.message_id, StatusMensagem.PROCESSADA, agora, comanda_id=comanda.id
            )
            await self._uow.commit()
            telemetria.contar("bot_mensagem", status=str(StatusMensagem.PROCESSADA))
        except Exception as erro:
            await self._uow.rollback()  # nenhuma comanda parcial
            _log.error("bot: falha ao criar a comanda (%s)", type(erro).__name__)
            if self._cfg.repetir_falhas:
                raise  # o worker devolve a mensagem à fila (nova tentativa)
            await self._encerrar(
                msg, StatusMensagem.FALHOU, [textos.ERRO_TENTAR_DE_NOVO], erro="erro_criar_comanda"
            )
            return

        evento = EventoAtendente(
            "pedido_whatsapp",
            {
                "comanda_id": comanda.id,
                "cliente_nome": comanda.cliente_nome,
                "qtd_itens": len(itens),
                "total": str(novo_total),
            },
        )
        await self._publicar([evento])
        await self._responder(
            msg, [textos.pedido_confirmado(comanda.id_persistido, formatar_dinheiro(novo_total))]
        )

    async def _montar_itens(self, rascunho: Rascunho) -> list[ItemComanda]:
        """Mesma montagem do balcão: preço e nome congelados do banco, agora."""
        return [
            await montar_item(
                self._uow.cardapio,
                i.produto_id,
                i.tamanho_id,
                i.quantidade,
                [AdicionalPedido(a.adicional_id, a.quantidade) for a in i.adicionais],
                i.observacao,
            )
            for i in rascunho.itens
        ]

    # --- conversa ------------------------------------------------------------------------

    @staticmethod
    def _limpar_rascunho(conversa: Conversa) -> None:
        conversa.rascunho = None
        conversa.estado = EstadoConversa.LIVRE
        conversa.expira_em = None

    async def _passar_para_humano(self, conversa: Conversa, agora: datetime) -> None:
        conversa.rascunho = None
        conversa.estado = EstadoConversa.HUMANO
        conversa.expira_em = agora + timedelta(minutes=self._cfg.handoff_ttl_min)
        conversa.atualizado_em = agora
        await self._uow.bot.salvar_conversa(conversa)

    @staticmethod
    def _dados_handoff(wa_id: str, motivo: str) -> dict[str, object]:
        return {"wa_id": mascarar_wa_id(wa_id), "motivo": motivo}

    # --- saída ---------------------------------------------------------------------------

    async def _salvar_e_encerrar(
        self, msg: MensagemRegistrada, conversa: Conversa, agora: datetime, respostas: list[str]
    ) -> None:
        conversa.atualizado_em = agora
        await self._uow.bot.salvar_conversa(conversa)
        await self._encerrar(msg, StatusMensagem.PROCESSADA, respostas)

    async def _encerrar(
        self,
        msg: MensagemRegistrada,
        status: StatusMensagem,
        respostas: list[str] | None = None,
        eventos: list[EventoAtendente] | None = None,
        erro: str | None = None,
    ) -> None:
        """Grava tudo o que foi alterado num único commit e **só depois** avisa e responde."""
        await self._uow.bot.finalizar(msg.message_id, status, self._agora(), erro=erro)
        await self._uow.commit()
        telemetria.contar("bot_mensagem", status=str(status))
        await self._publicar(eventos or [])
        await self._responder(msg, respostas or [])

    async def _responder(self, msg: MensagemRegistrada, respostas: list[str]) -> None:
        if not respostas:
            return
        resultado = await self._enviar(msg.wa_id, respostas)
        await self._uow.bot.registrar_resposta(msg.message_id, resultado)
        await self._uow.commit()
        if resultado is StatusResposta.FALHOU:
            # A comanda (se houve) não é desfeita; o atendente fica sabendo.
            await self._publicar(
                [EventoAtendente("falha_envio", self._dados_handoff(msg.wa_id, "falha_envio"))]
            )

    async def _enviar(self, wa_id: str, respostas: list[str]) -> StatusResposta:
        for texto in respostas:
            for tentativa in (1, 2):
                try:
                    await self._mensageiro.enviar_texto(wa_id, texto)
                    telemetria.contar("whatsapp_envio", resultado="ok")
                    break
                except EnvioFalhou as erro:
                    telemetria.contar("whatsapp_envio", resultado="falha")
                    # `erro` é só o código (ex.: http_400) ou o tipo da exceção: sem dado do cliente.
                    _log.warning("bot: falha ao enviar a resposta (%s, tentativa %d)", erro, tentativa)
                    if tentativa == 2:
                        return StatusResposta.FALHOU
        return StatusResposta.ENVIADA

    async def _publicar(self, eventos: list[EventoAtendente]) -> None:
        for evento in eventos:
            try:
                await self._notificador.publicar(evento)
            except Exception as erro:  # o aviso nunca derruba o fluxo: o banco é a verdade
                _log.warning("bot: falha ao avisar o atendente (%s)", type(erro).__name__)

    async def _concluir_ja_criada(self, msg: MensagemRegistrada) -> None:
        comanda_id = msg.comanda_id
        comanda = await self._uow.comandas.obter(comanda_id) if comanda_id is not None else None
        await self._uow.bot.finalizar(msg.message_id, StatusMensagem.PROCESSADA, self._agora())
        await self._uow.commit()
        if comanda is not None and msg.resposta_status is not StatusResposta.ENVIADA:
            total = formatar_dinheiro(total_comanda(comanda.itens))
            await self._responder(msg, [textos.pedido_confirmado(comanda.id_persistido, total)])

    async def _tratar_falha_inesperada(self, message_id: str) -> None:
        try:
            await self._uow.rollback()
            if not self._cfg.repetir_falhas:
                await self._falhou_de_vez(message_id, "erro_interno")
                return
            msg = await self._uow.bot.obter_por_message_id(message_id)
            if msg is not None and msg.tentativas < self._cfg.max_tentativas:
                await self._uow.bot.devolver_a_fila(message_id)
                await self._uow.commit()
                return
            await self._falhou_de_vez(message_id, "tentativas_esgotadas")
            if msg is not None:
                await self._publicar(
                    [
                        EventoAtendente(
                            "falha_processamento", self._dados_handoff(msg.wa_id, "falha")
                        )
                    ]
                )
        except Exception as erro:
            await self._uow.rollback()
            _log.error("bot: não foi possível registrar a falha (%s)", type(erro).__name__)

    async def _falhou_de_vez(self, message_id: str, erro: str) -> None:
        await self._uow.bot.finalizar(message_id, StatusMensagem.FALHOU, self._agora(), erro=erro)
        await self._uow.commit()
        telemetria.contar("bot_mensagem", status=str(StatusMensagem.FALHOU))
