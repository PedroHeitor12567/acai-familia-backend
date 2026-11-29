from fastapi import APIRouter, Depends, Request, Response, status

from app.interfaces.http.deps import (
    AlterarPropriaSenhaDep,
    AutenticarUsuarioDep,
    CurrentUser,
    LogoutDep,
    LogoutTodosDep,
    RenovarTokenDep,
    limitar_refresh,
)
from app.interfaces.http.schemas.auth import LoginIn, RefreshIn, TokenOut
from app.interfaces.http.schemas.usuarios import AlterarSenhaIn, UsuarioOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenOut)
async def login(body: LoginIn, request: Request, caso: AutenticarUsuarioDep) -> TokenOut:
    origem = request.client.host if request.client else "desconhecido"
    par = await caso.executar(body.email, body.senha, origem)
    return TokenOut(access_token=par.access_token, refresh_token=par.refresh_token)


@router.post("/refresh", response_model=TokenOut, dependencies=[Depends(limitar_refresh)])
async def refresh(body: RefreshIn, caso: RenovarTokenDep) -> TokenOut:
    par = await caso.executar(body.refresh_token)
    return TokenOut(access_token=par.access_token, refresh_token=par.refresh_token)


@router.post(
    "/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(limitar_refresh)]
)
async def logout(body: RefreshIn, caso: LogoutDep) -> Response:
    await caso.executar(body.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/logout-todos", status_code=status.HTTP_204_NO_CONTENT)
async def logout_todos(usuario: CurrentUser, caso: LogoutTodosDep) -> Response:
    await caso.executar(usuario)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UsuarioOut)
async def me(usuario: CurrentUser) -> UsuarioOut:
    return UsuarioOut.de_entidade(usuario)


@router.post("/alterar-senha", response_model=TokenOut)
async def alterar_senha(
    body: AlterarSenhaIn, usuario: CurrentUser, caso: AlterarPropriaSenhaDep
) -> TokenOut:
    """Revoga todas as sessões e devolve um par novo para a sessão atual."""
    par = await caso.executar(usuario, body.senha_atual, body.nova_senha)
    return TokenOut(access_token=par.access_token, refresh_token=par.refresh_token)
