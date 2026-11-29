"""Endurecimento em PostgreSQL real: `statement_timeout`, `application_name`, pool e `/ready`.

Só roda com `TEST_DATABASE_URL` (schema migrado pelo Alembic até o head).
"""

import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.bootstrap.container import get_db
from app.bootstrap.saude import head_do_codigo
from app.config import Settings
from app.infrastructure.persistence.session import make_engine
from app.main import create_app

pytestmark = pytest.mark.postgres


def _settings(url: str, **extra: object) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url=url,
        secret_key="x" * 40,
        environment="test",
        **extra,
    )


async def test_engine_aplica_statement_timeout_application_name_e_pool() -> None:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL não definida")
    cfg = _settings(
        url,
        db_statement_timeout_ms=12_345,
        db_application_name="acai-worker",
        db_pool_size=3,
        db_max_overflow=1,
    )
    engine = make_engine(cfg.database_url, cfg)
    try:
        async with engine.connect() as conn:
            timeout = (await conn.execute(text("SHOW statement_timeout"))).scalar_one()
            nome = (await conn.execute(text("SHOW application_name"))).scalar_one()
        assert timeout == "12345ms" and nome == "acai-worker"
        assert engine.pool.size() == 3  # type: ignore[attr-defined]
    finally:
        await engine.dispose()


async def test_ready_acusa_banco_sem_o_head(pg_session: AsyncSession) -> None:
    app = create_app()

    async def _db() -> AsyncIterator[AsyncSession]:
        yield pg_session

    app.dependency_overrides[get_db] = _db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        ok = await c.get("/ready")
        assert ok.status_code == 200, ok.text
        assert ok.json()["migrations"] is True

        # `pg_session` é uma transação revertida no fim: a mudança some sozinha.
        await pg_session.execute(text("UPDATE alembic_version SET version_num = '0001'"))
        atrasado = await c.get("/ready")
    assert atrasado.status_code == 503
    assert atrasado.json() == {"db": True, "redis": True, "migrations": False}
    assert head_do_codigo() is not None
