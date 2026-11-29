from functools import lru_cache
from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PREFIXO_SEGREDO_EXEMPLO = "troque-por"  # valor placeholder do .env.example


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    database_url: str
    secret_key: str = Field(min_length=32)
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7
    cors_origins: list[str] = []
    login_max_attempts: int = 5
    login_lockout_seconds: int = 300
    max_body_bytes: int = 1_000_000
    # POST /auth/refresh e /auth/logout: cada chamada toca o banco, então tem teto por IP.
    refresh_rate_limit_max: int = Field(default=30, ge=1)
    refresh_rate_limit_janela_s: int = Field(default=60, ge=1)
    timezone: str = "America/Sao_Paulo"

    # --- observabilidade e borda (Fase 6) ---
    log_level: str = "INFO"
    log_format: Literal["json", "texto"] = "json"
    metrics_ativo: bool = True
    metrics_token: SecretStr | None = None  # Bearer de GET /metrics (o proxy não o expõe)
    trusted_proxies: list[str] = []  # IPs/CIDRs cujo X-Forwarded-For é confiável
    allowed_hosts: list[str] = []  # TrustedHostMiddleware (obrigatório em produção)
    git_sha: str = "dev"
    app_version: str = "0.1.0"

    # --- pool e timeouts do banco (só PostgreSQL) ---
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=5, ge=0)
    db_pool_timeout_s: float = Field(default=10.0, gt=0)
    db_pool_recycle_s: int = Field(default=1800, ge=1)
    db_statement_timeout_ms: int = Field(default=30_000, ge=1)
    db_application_name: str = "acai-api"

    # --- Redis (estado compartilhado entre réplicas; obrigatório em produção) ---
    redis_url: SecretStr | None = None
    redis_prefixo: str = "acai"

    # --- bot do WhatsApp (Fase 5) ---
    bot_ativo: bool = False
    # "cloud": API oficial da Meta. "evolution": login por QR code (gateway não oficial, risco
    # de banimento do número; ver README).
    whatsapp_provider: Literal["cloud", "evolution"] = "cloud"
    # Só estes números (só dígitos, ex.: 5511987651234) falam com o bot; vazio = todos.
    bot_numeros_permitidos: list[str] = []
    evolution_api_url: str | None = None
    evolution_api_key: SecretStr | None = None
    evolution_instance: str = "acai"
    evolution_webhook_url: str | None = None  # URL desta API, vista pelo gateway
    evolution_webhook_secret: SecretStr | None = None
    whatsapp_verify_token: SecretStr | None = None
    whatsapp_app_secret: SecretStr | None = None
    whatsapp_access_token: SecretStr | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_graph_version: str = "v21.0"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-2.5-flash"
    gemini_timeout_s: float = Field(default=10.0, gt=0, le=60)
    bot_rascunho_ttl_min: int = Field(default=30, ge=1)
    bot_handoff_ttl_min: int = Field(default=60, ge=1)
    bot_max_itens: int = Field(default=20, ge=1, le=50)
    bot_max_comandas_abertas: int = Field(default=3, ge=1)
    bot_rate_limit_msgs: int = Field(default=15, ge=1)
    bot_rate_limit_janela_s: int = Field(default=600, ge=1)
    bot_gemini_max_dia: int = Field(default=2000, ge=1)
    bot_retencao_dias: int = Field(default=30, ge=1)

    # --- avisos no celular por Web Push (opcional; sem as chaves só o SSE com a aba aberta) ---
    # Gere o par com `python -m scripts.gerar_vapid` (ou `vapid --gen`).
    vapid_private_key: SecretStr | None = None
    vapid_public_key: str | None = None  # base64url, o que o front passa ao `subscribe`
    vapid_subject: str | None = None  # `mailto:` do responsável (exigido pelos serviços de push)

    # --- worker durável do bot (Fase 6) ---
    bot_worker_poll_s: float = Field(default=1.0, gt=0)
    bot_worker_timeout_s: int = Field(default=120, ge=1)
    bot_worker_max_tentativas: int = Field(default=3, ge=1)
    bot_worker_shutdown_s: float = Field(default=30.0, gt=0)
    # Dev: roda o loop como tarefa da API. Em produção, processo separado (`python -m app.worker`).
    worker_embutido: bool = False
    manutencao_intervalo_min: int = Field(default=60, ge=1)

    @field_validator("database_url")
    @classmethod
    def _driver_assincrono(cls, url: str) -> str:
        """A API é assíncrona: URLs sem driver (ou com psycopg) passam a usar asyncpg."""
        for prefixo in ("postgresql://", "postgres://", "postgresql+psycopg://"):
            if url.startswith(prefixo):
                return "postgresql+asyncpg://" + url[len(prefixo) :]
        return url

    @field_validator("timezone")
    @classmethod
    def _fuso_valido(cls, nome: str) -> str:
        try:
            ZoneInfo(nome)
        except (ZoneInfoNotFoundError, ValueError) as erro:
            raise ValueError(f"TIMEZONE inválido: {nome}") from erro
        return nome

    @property
    def push_configurado(self) -> bool:
        return bool(
            self.vapid_private_key
            and self.vapid_private_key.get_secret_value()
            and self.vapid_public_key
            and self.vapid_subject
        )

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @model_validator(mode="after")
    def _segredo_nao_pode_ser_o_do_exemplo(self) -> Self:
        if self.is_production and self.secret_key.startswith(_PREFIXO_SEGREDO_EXEMPLO):
            raise ValueError("SECRET_KEY de produção não pode ser o valor de .env.example")
        return self

    @model_validator(mode="after")
    def _redis_obrigatorio_em_producao(self) -> Self:
        if self.is_production and not (self.redis_url and self.redis_url.get_secret_value()):
            raise ValueError("REDIS_URL é obrigatória em produção")
        return self

    @model_validator(mode="after")
    def _borda_em_producao(self) -> Self:
        """Em produção, borda mal configurada impede a API de subir."""
        if not self.is_production:
            return self
        if not self.allowed_hosts or "*" in self.allowed_hosts:
            raise ValueError("ALLOWED_HOSTS é obrigatório em produção (sem '*')")
        if "*" in self.trusted_proxies:
            raise ValueError("TRUSTED_PROXIES não pode ser '*' em produção")
        for origem in self.cors_origins:
            host = origem.split("://", 1)[-1].split(":", 1)[0].split("/", 1)[0]
            if origem == "*" or host in ("*", "localhost", "127.0.0.1", "[::1]"):
                raise ValueError("CORS_ORIGINS não pode conter '*' nem localhost em produção")
        if self.metrics_ativo and not (
            self.metrics_token and self.metrics_token.get_secret_value()
        ):
            raise ValueError("METRICS_TOKEN é obrigatório em produção com METRICS_ATIVO=true")
        return self

    @property
    def forwarded_allow_ips(self) -> str:
        """Valor de `--forwarded-allow-ips` do uvicorn (vazio: nenhum proxy confiável)."""
        return ",".join(self.trusted_proxies)

    @property
    def redis_chave_base(self) -> str:
        """Prefixo de toda chave: `acai:<ambiente>:` (evita colisão em Redis compartilhado)."""
        return f"{self.redis_prefixo}:{self.environment}:"

    @model_validator(mode="after")
    def _segredos_do_bot_em_producao(self) -> Self:
        """Em produção com o bot ligado, faltar segredo ou usar o placeholder impede subir."""
        if not (self.is_production and self.bot_ativo):
            return self
        if self.whatsapp_provider == "evolution":
            segredos = {
                "EVOLUTION_API_KEY": self.evolution_api_key,
                "EVOLUTION_WEBHOOK_SECRET": self.evolution_webhook_secret,
                "GEMINI_API_KEY": self.gemini_api_key,
            }
            textos = {
                "EVOLUTION_API_URL": self.evolution_api_url,
                "EVOLUTION_WEBHOOK_URL": self.evolution_webhook_url,
            }
        else:
            segredos = {
                "WHATSAPP_VERIFY_TOKEN": self.whatsapp_verify_token,
                "WHATSAPP_APP_SECRET": self.whatsapp_app_secret,
                "WHATSAPP_ACCESS_TOKEN": self.whatsapp_access_token,
                "GEMINI_API_KEY": self.gemini_api_key,
            }
            textos = {"WHATSAPP_PHONE_NUMBER_ID": self.whatsapp_phone_number_id}
        for nome, segredo in segredos.items():
            valor = segredo.get_secret_value() if segredo else ""
            if not valor or valor.startswith(_PREFIXO_SEGREDO_EXEMPLO):
                raise ValueError(f"{nome} ausente ou igual ao placeholder (BOT_ATIVO=true)")
        for nome, texto in textos.items():
            if not texto or texto.startswith(_PREFIXO_SEGREDO_EXEMPLO):
                raise ValueError(f"{nome} ausente ou igual ao placeholder (BOT_ATIVO=true)")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
