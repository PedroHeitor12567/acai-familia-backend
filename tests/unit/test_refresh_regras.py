from datetime import UTC, datetime, timedelta

from app.domain.seguranca.refresh import Decisao, RefreshRegistro, decidir_renovacao

AGORA = datetime(2026, 1, 1, tzinfo=UTC)


def _reg(**kw: object) -> RefreshRegistro:
    base: dict[str, object] = {
        "jti": "a" * 32,
        "usuario_id": 1,
        "familia_id": "f" * 32,
        "expira_em": AGORA + timedelta(days=1),
    }
    base.update(kw)
    return RefreshRegistro(**base)  # type: ignore[arg-type]


def test_valido() -> None:
    assert decidir_renovacao(_reg(), AGORA) is Decisao.VALIDO


def test_desconhecido_e_invalido() -> None:
    assert decidir_renovacao(None, AGORA) is Decisao.INVALIDO


def test_expirado_e_invalido() -> None:
    assert decidir_renovacao(_reg(expira_em=AGORA), AGORA) is Decisao.INVALIDO


def test_usado_ou_revogado_e_reuso() -> None:
    assert decidir_renovacao(_reg(usado_em=AGORA), AGORA) is Decisao.REUSO
    assert decidir_renovacao(_reg(revogado_em=AGORA), AGORA) is Decisao.REUSO
