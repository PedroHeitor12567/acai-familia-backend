from dataclasses import dataclass


@dataclass(frozen=True)
class ConfigBot:
    ativo: bool = False
    rascunho_ttl_min: int = 30
    handoff_ttl_min: int = 60
    max_itens: int = 20
    max_comandas_abertas: int = 3
    # Worker: uma falha inesperada devolve a mensagem à fila (até `max_tentativas`) em vez de
    # marcá-la como falhou de imediato.
    repetir_falhas: bool = False
    max_tentativas: int = 3


@dataclass(frozen=True)
class StatusBot:
    ativo: bool
    mensagens_24h: int
    falhas_24h: int
    chamadas_gemini_hoje: int
    teto_gemini_dia: int
    fila_pendente: int = 0
    mais_antiga_s: int | None = None
    worker_ativo: bool | None = None
