"""Validadores de `Settings` em produção: borda mal configurada impede a API de subir."""

from typing import Any

import pytest

from app.config import Settings

OK: dict[str, Any] = {
    "_env_file": None,
    "database_url": "postgresql://u:p@db/acai",
    "secret_key": "x" * 40,
    "environment": "production",
    "redis_url": "redis://:senha@redis:6379/0",
    "allowed_hosts": ["api.acai.com.br"],
    "trusted_proxies": ["172.18.0.0/16"],
    "cors_origins": ["https://painel.acai.com.br"],
    "metrics_token": "token-de-metricas",
}


def _cria(**alterar: Any) -> Settings:
    return Settings(**{**OK, **alterar})


def test_configuracao_valida_sobe() -> None:
    s = _cria()
    assert s.forwarded_allow_ips == "172.18.0.0/16"
    assert s.database_url.startswith("postgresql+asyncpg://")


@pytest.mark.parametrize(
    ("alteracao", "trecho"),
    [
        ({"redis_url": None}, "REDIS_URL"),
        ({"allowed_hosts": []}, "ALLOWED_HOSTS"),
        ({"allowed_hosts": ["*"]}, "ALLOWED_HOSTS"),
        ({"trusted_proxies": ["*"]}, "TRUSTED_PROXIES"),
        ({"cors_origins": ["*"]}, "CORS_ORIGINS"),
        ({"cors_origins": ["http://localhost:5173"]}, "CORS_ORIGINS"),
        ({"cors_origins": ["http://127.0.0.1:3000"]}, "CORS_ORIGINS"),
        ({"metrics_token": None}, "METRICS_TOKEN"),
    ],
)
def test_producao_invalida_nao_sobe(alteracao: dict[str, Any], trecho: str) -> None:
    with pytest.raises(ValueError, match=trecho):
        _cria(**alteracao)


def test_sem_metricas_nao_exige_token() -> None:
    assert _cria(metrics_token=None, metrics_ativo=False).metrics_ativo is False


def test_desenvolvimento_nao_exige_nada_disso() -> None:
    s = Settings(  # type: ignore[call-arg]
        _env_file=None, database_url="sqlite+aiosqlite:///:memory:", secret_key="x" * 40
    )
    assert s.allowed_hosts == [] and s.redis_url is None and s.trusted_proxies == []
