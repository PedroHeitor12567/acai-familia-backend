from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

from app.domain.bot.entidades import (
    CardapioAtivo,
    Conversa,
    MensagemEntrada,
    StatusMensagem,
    StatusResposta,
)


@dataclass(frozen=True)
class MensagemRegistrada:
    id: int
    message_id: str
    wa_id: str
    direcao: str
    tipo: str
    texto: str | None
    status: StatusMensagem
    erro: str | None
    comanda_id: int | None
    resposta_status: StatusResposta
    recebida_em: datetime
    processada_em: datetime | None
    tentativas: int = 0
    reservada_em: datetime | None = None


@dataclass(frozen=True)
class FiltrosMensagem:
    status: StatusMensagem | None = None
    wa_id: str | None = None
    de: datetime | None = None
    ate: datetime | None = None


@dataclass(frozen=True)
class EventoAtendente:
    """Aviso ao painel do atendente. É só um aviso: a fonte da verdade é o banco."""

    tipo: Literal[
        "pedido_whatsapp",
        "humano",
        "falha_gemini",
        "falha_envio",
        "teto_gemini",
        "falha_processamento",
    ]
    dados: dict[str, Any]


@dataclass(frozen=True)
class EstadoConexao:
    """Situação do WhatsApp ligado por QR code. `qrcode` é um data URI PNG pronto para `<img>`."""

    status: Literal["desconectado", "aguardando_qr", "conectado"]
    qrcode: str | None = None
    numero_mascarado: str | None = None


class ConexaoWhatsapp(Protocol):
    async def iniciar(self) -> EstadoConexao:
        """Cria a sessão se preciso e devolve o QR atual. Levanta `GatewayIndisponivel`."""
        ...

    async def estado(self) -> EstadoConexao: ...
    async def desconectar(self) -> None: ...


class SegurancaWebhook(Protocol):
    def verificar_assinatura(self, corpo: bytes, cabecalho: str | None) -> bool: ...
    def verificar_token(self, modo: str | None, token: str | None) -> bool: ...


class Mensageiro(Protocol):
    async def enviar_texto(self, wa_id: str, texto: str) -> None:
        """Envia uma mensagem de texto. Levanta `EnvioFalhou` se a API recusar."""
        ...


class Interpretador(Protocol):
    async def interpretar(self, texto: str, cardapio: CardapioAtivo) -> Any:
        """JSON (já parseado) devolvido pelo modelo, **não validado**. Levanta
        `InterpretadorIndisponivel` em erro de rede/5xx/timeout ou resposta que não é JSON."""
        ...


class Notificador(Protocol):
    async def publicar(self, evento: EventoAtendente) -> None: ...


class LimitadorMensagens(Protocol):
    async def registrar(self, chave: str) -> Literal["ok", "aviso", "silencio"]:
        """Conta a mensagem. `aviso` só na primeira vez acima do limite na janela."""
        ...


class ContadorGemini(Protocol):
    async def consumir(self) -> bool:
        """Conta uma chamada do dia; False se o teto diário já foi atingido."""
        ...

    async def usados_hoje(self) -> int: ...
    def teto(self) -> int: ...
    async def marcar_aviso_teto(self) -> bool:
        """True só na primeira vez no dia (para avisar o gestor uma única vez)."""
        ...


@dataclass(frozen=True)
class EstatisticasFila:
    pendentes: int  # mensagens `recebida` esperando o worker
    mais_antiga_s: int | None  # idade da `recebida` mais antiga


@dataclass(frozen=True)
class RelatorioRecuperacao:
    reenfileiradas: int
    esgotadas: list[MensagemRegistrada]


class MonitorWorker(Protocol):
    async def pulsar(self) -> None:
        """Heartbeat do worker (TTL curto)."""
        ...

    async def ativo(self) -> bool | None:
        """None quando não há como saber (sem Redis)."""
        ...


class LockManutencao(Protocol):
    async def adquirir(self, ttl_s: int) -> bool:
        """True se este worker pode rodar a manutenção agora (exclusão entre workers)."""
        ...


class BotRepository(Protocol):
    """Escritas na transação corrente; quem decide o commit é o caso de uso."""

    async def registrar_entrada(self, mensagem: MensagemEntrada, recebida_em: datetime) -> bool:
        """Grava a mensagem. False se o `message_id` já existia (idempotência)."""
        ...

    async def atualizar_perfil(self, wa_id: str, nome_perfil: str | None, agora: datetime) -> None:
        """Cria a conversa (livre) se não existir e guarda o nome do perfil do WhatsApp."""
        ...

    async def reservar(self, message_id: str) -> MensagemRegistrada | None:
        """Passa de `recebida` para `processando` de forma atômica; None se outro
        processamento já a pegou."""
        ...

    async def finalizar(
        self,
        message_id: str,
        status: StatusMensagem,
        processada_em: datetime,
        *,
        erro: str | None = None,
        resposta_status: StatusResposta | None = None,
        comanda_id: int | None = None,
    ) -> None: ...

    async def reivindicar_proxima(self, agora: datetime) -> MensagemRegistrada | None:
        """Pega a próxima `recebida` (`FOR UPDATE SKIP LOCKED`) e a passa para `processando`.
        Só reivindica se não houver mensagem anterior do mesmo `wa_id` em `recebida` ou
        `processando`: o estado da conversa não aguenta corrida nem mensagens fora de ordem."""
        ...

    async def obter_por_message_id(self, message_id: str) -> MensagemRegistrada | None: ...

    async def devolver_a_fila(self, message_id: str) -> None:
        """`processando` volta para `recebida` (nova tentativa)."""
        ...

    async def recuperar_travadas(
        self, agora: datetime, timeout_s: int, max_tentativas: int
    ) -> RelatorioRecuperacao:
        """`processando` há mais de `timeout_s`: volta para `recebida`; sem tentativas, vira
        `falhou` (`tentativas_esgotadas`); com comanda já criada, vira `processada`."""
        ...

    async def estatisticas_fila(self, agora: datetime) -> EstatisticasFila: ...

    async def registrar_resposta(
        self, message_id: str, resposta_status: StatusResposta
    ) -> None: ...

    async def listar_mensagens(
        self, filtros: FiltrosMensagem, limit: int, offset: int
    ) -> tuple[list[MensagemRegistrada], int]: ...

    async def contar_ultimas_24h(self, agora: datetime) -> tuple[int, int]:
        """(mensagens recebidas, mensagens que falharam) desde 24 h atrás."""
        ...

    async def anular_textos_antes(self, limite: datetime) -> int:
        """Apaga só o texto das mensagens recebidas antes de `limite`; devolve quantas."""
        ...

    async def obter_conversa(self, wa_id: str) -> Conversa | None: ...
    async def salvar_conversa(self, conversa: Conversa) -> None: ...
    async def contar_comandas_abertas(self, wa_id: str) -> int: ...
