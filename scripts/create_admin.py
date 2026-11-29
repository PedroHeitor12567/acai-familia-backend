"""Cria o primeiro administrador **ou redefine** a senha de um existente.

Uso: python -m scripts.create_admin
  (ou ADMIN_NOME / ADMIN_EMAIL / ADMIN_PASSWORD no ambiente; em produção:
   docker compose -f deploy/docker-compose.prod.yml run --rm -it api python -m scripts.create_admin)

E-mail já cadastrado: a senha é redefinida, o usuário é reativado e todas as sessões dele são
revogadas (todos os refresh tokens). Fica na auditoria como `redefinir_senha_via_script`.
"""

import asyncio
import getpass
import os

from app.application.usuarios.use_cases.encerrar_sessao import revogar_sessoes
from app.bootstrap.container import abrir_sessao, build_criar_usuario, build_uow, get_hasher
from app.domain.seguranca.refresh import MotivoRevogacao
from app.domain.usuarios.entities import Papel


async def main() -> None:
    nome = os.getenv("ADMIN_NOME") or input("Nome: ")
    email = (os.getenv("ADMIN_EMAIL") or input("E-mail: ")).lower()
    senha = os.getenv("ADMIN_PASSWORD") or getpass.getpass("Senha (mín. 8): ")
    if len(senha) < 8:
        raise SystemExit("Senha muito curta.")
    async with abrir_sessao() as db:
        uow = build_uow(db)
        existente = await uow.usuarios.obter_por_email(email)
        if existente is None:
            u = await build_criar_usuario(db).executar(None, nome, email, senha, Papel.ADMIN)
            print(f"Admin criado: {u.email}")
            return
        existente.senha_hash = await get_hasher().hash(senha)
        existente.ativo = True
        await uow.usuarios.atualizar(existente)
        await revogar_sessoes(uow, existente.id_persistido, MotivoRevogacao.SENHA_REDEFINIDA, None)
        await uow.auditoria.registrar(
            None,
            "redefinir_senha_via_script",
            "usuario",
            str(existente.id_persistido),
            {"campos": ["senha", "ativo"]},
        )
        await uow.commit()
        print(f"Senha redefinida e sessões revogadas: {existente.email}")


if __name__ == "__main__":
    asyncio.run(main())
