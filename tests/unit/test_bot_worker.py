"""Worker durável: fila na tabela, ordem por cliente, recuperação de travadas e retentativas.

Tudo sobre SQLite com fakes de WhatsApp e Gemini e relógio injetado (nenhum `sleep`).
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.bot.use_cases.receber_mensagem import ReceberMensagens
from app.application.bot.use_cases.worker import (
    ManutencaoPeriodica,
    RecuperarTravadas,
    ReivindicarEProcessar,
)
from app.bootstrap.container import build_processar_mensagem, build_uow, build_uow_factory
from app.config import Settings
from app.domain.bot.entidades import MensagemEntrada, StatusMensagem
from app.infrastructure.bot_limites import ContadorGeminiDiario, LimitadorJanelaDeslizante
from app.infrastructure.persistence.bot.models import WhatsappMensagemModel
from app.infrastructure.persistence.comandas.models import ComandaModel
from app.worker import Worker
from tests.bot_helpers import (
    WA_ID,
    FakeInterpretador,
    FakeMensageiro,
    FakeNotificador,
    Relogio,
    pedido,
    so_intencao,
)
from tests.comandas_helpers import Semente, semear_cardapio

Factory = async_sessionmaker[AsyncSession]
OUTRO = "5521999998888"


class Cenario:
    def __init__(self, factory: Factory, sem: Semente, interpretador: FakeInterpretador) -> None:
        self.factory = factory
        self.sem = sem
        self.relogio = Relogio()
        self.mensageiro = FakeMensageiro()
        self.notificador = FakeNotificador()
        self.interpretador = interpretador
        self.settings = Settings(  # type: ignore[call-arg]
            _env_file=None,
            database_url="sqlite+aiosqlite:///:memory:",
            secret_key="x" * 40,
            environment="test",
            bot_ativo=True,
        )
        self.limitador = LimitadorJanelaDeslizante(1000, 600)
        self.contador = ContadorGeminiDiario(10_000)
        self.abrir = build_uow_factory(factory)
        self.passo = ReivindicarEProcessar(
            self.abrir,
            lambda uow: build_processar_mensagem(
                uow,
                self.settings,
                self.mensageiro,
                self.interpretador,
                self.notificador,
                self.limitador,
                self.contador,
                repetir_falhas=True,
            ),
            agora=self.relogio,
        )
        self.recuperar = RecuperarTravadas(
            self.abrir, self.notificador, timeout_s=120, max_tentativas=3, agora=self.relogio
        )

    async def receber(self, message_id: str, texto: str = "oi", wa_id: str = WA_ID) -> None:
        async with self.factory() as s:
            await ReceberMensagens(
                build_uow(s),
                lambda _: [MensagemEntrada(message_id, wa_id, "text", texto, "Maria")],
                True,
                self.relogio,
            ).executar({})

    async def mensagem(self, message_id: str) -> WhatsappMensagemModel:
        async with self.factory() as s:
            m = await s.scalar(
                select(WhatsappMensagemModel).where(WhatsappMensagemModel.message_id == message_id)
            )
            assert m is not None
            return m

    async def comandas(self) -> int:
        async with self.factory() as s:
            return int(await s.scalar(select(func.count()).select_from(ComandaModel)) or 0)


@pytest.fixture
async def c(factory: Factory) -> AsyncIterator[Cenario]:
    async with factory() as s:
        sem = await semear_cardapio(s)
    yield Cenario(factory, sem, FakeInterpretador(so_intencao("outro")))


async def test_processa_a_fila_em_ordem_e_fica_ocioso(c: Cenario) -> None:
    await c.receber("a")
    await c.receber("b", wa_id=OUTRO)
    assert await c.passo.executar() is True
    assert await c.passo.executar() is True
    assert await c.passo.executar() is False
    for mid in ("a", "b"):
        m = await c.mensagem(mid)
        assert m.status == "processada" and m.tentativas == 1 and m.reservada_em is not None
    assert len(c.mensageiro.enviadas) == 2


async def test_nao_reprocessa_mensagem_ja_processada(c: Cenario) -> None:
    await c.receber("a")
    await c.passo.executar()
    enviadas = len(c.mensageiro.enviadas)
    assert await c.passo.executar() is False
    assert len(c.mensageiro.enviadas) == enviadas


async def test_ordem_por_cliente_numero_diferente_passa_na_frente(c: Cenario) -> None:
    await c.receber("a1", wa_id=WA_ID)
    await c.receber("a2", wa_id=WA_ID)
    await c.receber("b1", wa_id=OUTRO)
    async with c.abrir() as uow:
        primeira = await uow.bot.reivindicar_proxima(c.relogio())
        segunda = await uow.bot.reivindicar_proxima(c.relogio())  # a1 ainda `processando`
        terceira = await uow.bot.reivindicar_proxima(c.relogio())
        await uow.commit()
    assert primeira is not None and primeira.message_id == "a1"
    assert segunda is not None and segunda.message_id == "b1"  # outro número segue em paralelo
    assert terceira is None  # a2 espera a1 terminar
    async with c.abrir() as uow:
        await uow.bot.finalizar("a1", StatusMensagem.PROCESSADA, c.relogio())
        proxima = await uow.bot.reivindicar_proxima(c.relogio())
        await uow.commit()
    assert proxima is not None and proxima.message_id == "a2"


async def test_travada_volta_para_a_fila_so_depois_do_timeout(c: Cenario) -> None:
    await c.receber("a")
    async with c.abrir() as uow:
        await uow.bot.reivindicar_proxima(c.relogio())  # o worker "morre" aqui
        await uow.commit()
    c.relogio.avancar(seconds=100)
    assert (await c.recuperar.executar()).reenfileiradas == 0
    assert (await c.mensagem("a")).status == "processando"
    c.relogio.avancar(seconds=30)
    assert (await c.recuperar.executar()).reenfileiradas == 1
    m = await c.mensagem("a")
    assert m.status == "recebida" and m.reservada_em is None
    assert await c.passo.executar() is True
    assert (await c.mensagem("a")).tentativas == 2


async def test_tres_tentativas_viram_falhou_e_avisam_o_atendente(c: Cenario) -> None:
    await c.receber("a")
    for _ in range(3):
        async with c.abrir() as uow:
            assert await uow.bot.reivindicar_proxima(c.relogio()) is not None
            await uow.commit()
        c.relogio.avancar(seconds=121)
        await c.recuperar.executar()
    m = await c.mensagem("a")
    assert m.status == "falhou" and m.erro == "tentativas_esgotadas" and m.tentativas == 3
    assert c.notificador.tipos == ["falha_processamento"]
    assert WA_ID not in str(c.notificador.eventos[0].dados)  # número mascarado
    assert await c.passo.executar() is False


async def test_erro_inesperado_devolve_a_fila_e_esgota_sem_comanda_parcial(c: Cenario) -> None:
    c.interpretador = FakeInterpretador(RuntimeError("boom"))
    await c.receber("a", texto="quero um açaí")
    assert await c.passo.executar() is True
    assert (await c.mensagem("a")).status == "recebida"
    assert await c.passo.executar() is True
    assert await c.passo.executar() is True  # 3ª tentativa: esgotou
    m = await c.mensagem("a")
    assert m.status == "falhou" and m.erro == "tentativas_esgotadas"
    assert c.notificador.tipos == ["falha_processamento"]
    assert await c.comandas() == 0


async def test_morreu_depois_de_criar_a_comanda_nao_duplica(c: Cenario) -> None:
    sem = c.sem
    c.interpretador = FakeInterpretador(
        pedido(sem.produto_id, sem.tamanho_id), so_intencao("confirmar")
    )
    await c.receber("a", "quero")
    await c.receber("b", "sim")
    await c.passo.executar()
    await c.passo.executar()
    assert await c.comandas() == 1
    b = await c.mensagem("b")
    assert b.status == "processada" and b.comanda_id is not None

    # Simula o crash: a mensagem ficou `processando` e a resposta nunca saiu.
    async with c.factory() as s:
        m = await s.scalar(
            select(WhatsappMensagemModel).where(WhatsappMensagemModel.message_id == "b")
        )
        assert m is not None
        m.status, m.reservada_em, m.resposta_status = "processando", c.relogio(), "nao_enviada"
        await s.commit()
    c.relogio.avancar(seconds=121)
    await c.recuperar.executar()
    assert (await c.mensagem("b")).status == "processada"  # nunca volta à fila
    assert await c.passo.executar() is False
    assert await c.comandas() == 1

    # Já reivindicada de novo por engano: só reenvia a confirmação, sem nova comanda.
    async with c.factory() as s:
        m = await s.scalar(
            select(WhatsappMensagemModel).where(WhatsappMensagemModel.message_id == "b")
        )
        assert m is not None
        m.status = "recebida"
        await s.commit()
    enviadas = len(c.mensageiro.enviadas)
    assert await c.passo.executar() is True
    assert await c.comandas() == 1
    assert len(c.mensageiro.enviadas) == enviadas + 1
    assert "Comanda nº" in c.mensageiro.textos[-1]


async def test_manutencao_aplica_retencao_e_apaga_refresh_vencido(c: Cenario) -> None:
    await c.receber("a", "texto sensível")
    c.relogio.avancar(days=31)
    manutencao = ManutencaoPeriodica(c.abrir, retencao_dias=30, agora=c.relogio)
    resultado = await manutencao.executar()
    assert resultado["textos_anulados"] == 1
    assert (await c.mensagem("a")).texto is None


# --- loop e desligamento ---------------------------------------------------------------------


class _PassoFalso:
    def __init__(self, worker_ref: list[Worker], parar_no_primeiro: bool = True) -> None:
        self.chamadas = 0
        self._ref = worker_ref
        self._parar = parar_no_primeiro

    async def executar(self) -> bool:
        self.chamadas += 1
        if self._parar and self.chamadas == 1:
            self._ref[0].parar()  # SIGTERM chega no meio da mensagem em curso
            await asyncio.sleep(0)
        return True


class _Nada:
    async def executar(self) -> dict[str, int]:
        return {}

    async def pulsar(self) -> None:
        self.pulsos = getattr(self, "pulsos", 0) + 1

    async def adquirir(self, ttl_s: int) -> bool:
        return True


async def test_sigterm_termina_a_mensagem_em_curso_e_sai() -> None:
    ref: list[Worker] = []
    passo = _PassoFalso(ref)
    nada = _Nada()
    w = Worker(passo, nada, nada, nada, nada, poll_s=0.01)  # type: ignore[arg-type]
    ref.append(w)
    await asyncio.wait_for(w.rodar(), timeout=2)
    assert passo.chamadas == 1  # terminou a em curso e não reivindicou outra


async def test_ciclo_pulsa_recupera_e_faz_manutencao_no_intervalo() -> None:
    relogio = Relogio()
    nada = _Nada()
    ref: list[Worker] = []
    passo = _PassoFalso(ref, parar_no_primeiro=False)
    w = Worker(
        passo,  # type: ignore[arg-type]
        nada,  # type: ignore[arg-type]
        nada,  # type: ignore[arg-type]
        nada,
        nada,
        recuperar_a_cada_s=30,
        manutencao_a_cada_s=3600,
        agora=relogio,
    )
    await w.ciclo()
    await w.ciclo()  # nada devido ainda: só o passo roda
    assert nada.pulsos == 1 and passo.chamadas == 2
    relogio.agora += timedelta(seconds=11)
    await w.ciclo()
    assert nada.pulsos == 2
