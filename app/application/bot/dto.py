from dataclasses import dataclass


@dataclass(frozen=True)
class ConfigBot:
    ativo: bool = False
    rascunho_ttl_min: int = 30
    handoff_ttl_min: int = 60
    max_itens: int = 20
    max_comandas_abertas: int = 3


@dataclass(frozen=True)
class StatusBot:
    ativo: bool
    mensagens_24h: int
    falhas_24h: int
    chamadas_gemini_hoje: int
    teto_gemini_dia: int
