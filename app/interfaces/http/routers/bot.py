from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Response
from fastapi import status as http_status

from app.application.bot.ports import FiltrosMensagem
from app.domain.bot.entidades import StatusMensagem
from app.interfaces.http.deps import (
    DesconectarConexaoDep,
    GestorDep,
    IniciarConexaoDep,
    ListarMensagensDep,
    ObterConexaoDep,
    ObterStatusBotDep,
)
from app.interfaces.http.schemas.bot import (
    ConexaoOut,
    MensagemBotOut,
    PaginaMensagensBotOut,
    StatusBotOut,
)

router = APIRouter(prefix="/bot", tags=["bot"])

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


@router.get("/mensagens", response_model=PaginaMensagensBotOut)
async def listar_mensagens(
    ator: GestorDep,
    caso: ListarMensagensDep,
    status: StatusMensagem | None = None,
    wa_id: Annotated[str | None, Query(max_length=32)] = None,
    de: Annotated[datetime | None, Query(description="recebida_em >= de")] = None,
    ate: Annotated[datetime | None, Query(description="recebida_em <= ate")] = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> PaginaMensagensBotOut:
    itens, total = await caso.executar(ator, FiltrosMensagem(status, wa_id, de, ate), limit, offset)
    return PaginaMensagensBotOut(
        itens=[MensagemBotOut.de_entidade(m) for m in itens],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/status", response_model=StatusBotOut)
async def status_do_bot(ator: GestorDep, caso: ObterStatusBotDep) -> StatusBotOut:
    return StatusBotOut.de_entidade(await caso.executar(ator))


@router.get("/conexao", response_model=ConexaoOut)
async def situacao_da_conexao(ator: GestorDep, caso: ObterConexaoDep) -> ConexaoOut:
    """Estado do WhatsApp ligado por QR code (só com `WHATSAPP_PROVIDER=evolution`)."""
    return ConexaoOut.de_entidade(await caso.executar(ator))


@router.post("/conexao", response_model=ConexaoOut)
async def conectar_whatsapp(ator: GestorDep, caso: IniciarConexaoDep) -> ConexaoOut:
    """Inicia (ou renova) a conexão e devolve o QR code para o dono escanear em
    WhatsApp > Aparelhos conectados. Repita a chamada a cada ~20 s até `status = conectado`."""
    return ConexaoOut.de_entidade(await caso.executar(ator))


@router.delete("/conexao", status_code=http_status.HTTP_204_NO_CONTENT)
async def desconectar_whatsapp(ator: GestorDep, caso: DesconectarConexaoDep) -> Response:
    await caso.executar(ator)
    return Response(status_code=http_status.HTTP_204_NO_CONTENT)
