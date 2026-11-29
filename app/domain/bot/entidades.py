from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum


class EstadoConversa(StrEnum):
    LIVRE = "livre"
    AGUARDANDO_CONFIRMACAO = "aguardando_confirmacao"
    HUMANO = "humano"


class Intencao(StrEnum):
    PEDIDO = "pedido"
    CONFIRMAR = "confirmar"
    CANCELAR = "cancelar"
    CARDAPIO = "cardapio"
    HUMANO = "humano"
    OUTRO = "outro"


class StatusMensagem(StrEnum):
    RECEBIDA = "recebida"
    PROCESSANDO = "processando"
    PROCESSADA = "processada"
    IGNORADA = "ignorada"
    FALHOU = "falhou"


class StatusResposta(StrEnum):
    ENVIADA = "enviada"
    FALHOU = "falhou"
    NAO_ENVIADA = "nao_enviada"


@dataclass(frozen=True)
class MensagemEntrada:
    """Mensagem recebida da Meta, já extraída do payload (texto do cliente = dado não confiável)."""

    message_id: str
    wa_id: str
    tipo: str
    texto: str | None = None
    nome_perfil: str | None = None


@dataclass(frozen=True)
class AdicionalRascunho:
    adicional_id: int
    quantidade: int = 1


@dataclass(frozen=True)
class ItemRascunho:
    produto_id: int
    tamanho_id: int
    quantidade: int = 1
    adicionais: tuple[AdicionalRascunho, ...] = ()
    observacao: str | None = None


@dataclass(frozen=True)
class Rascunho:
    itens: tuple[ItemRascunho, ...]
    total: Decimal  # o que foi mostrado ao cliente; é comparado com o preço na confirmação


@dataclass
class Conversa:
    wa_id: str
    estado: EstadoConversa = EstadoConversa.LIVRE
    nome_perfil: str | None = None
    rascunho: Rascunho | None = None
    expira_em: datetime | None = None
    atualizado_em: datetime | None = None


# --- cardápio ativo (somente leitura, carregado do banco a cada mensagem) ---------------------


@dataclass(frozen=True)
class TamanhoAtivo:
    id: int
    nome: str


@dataclass(frozen=True)
class AdicionalAtivo:
    id: int
    nome: str
    preco: Decimal


@dataclass(frozen=True)
class ProdutoAtivo:
    id: int
    nome: str
    categoria: str
    precos: dict[int, Decimal]  # tamanho_id -> preço (só tamanhos ativos)


@dataclass(frozen=True)
class CardapioAtivo:
    produtos: tuple[ProdutoAtivo, ...] = ()
    tamanhos: tuple[TamanhoAtivo, ...] = ()
    adicionais: tuple[AdicionalAtivo, ...] = ()

    def produto(self, produto_id: int) -> ProdutoAtivo | None:
        return next((p for p in self.produtos if p.id == produto_id), None)

    def tamanho(self, tamanho_id: int) -> TamanhoAtivo | None:
        return next((t for t in self.tamanhos if t.id == tamanho_id), None)

    def adicional(self, adicional_id: int) -> AdicionalAtivo | None:
        return next((a for a in self.adicionais if a.id == adicional_id), None)


@dataclass(frozen=True)
class ResultadoInterpretacao:
    """Saída do modelo já validada contra o cardápio ativo."""

    intencao: Intencao
    itens: tuple[ItemRascunho, ...] = ()
    problemas: tuple[str, ...] = field(default_factory=tuple)  # o que não foi entendido
    duvida: str | None = None
