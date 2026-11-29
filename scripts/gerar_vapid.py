"""Gera o par de chaves VAPID do Web Push e imprime as linhas para o `.env`.

Uso: python -m scripts.gerar_vapid
A chave privada é segredo (só no servidor); a pública é a que o front passa ao `subscribe`.
"""

import base64

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid01


def _b64url(dados: bytes) -> str:
    return base64.urlsafe_b64encode(dados).rstrip(b"=").decode()


def main() -> None:
    vapid = Vapid01()
    vapid.generate_keys()
    privada = vapid.private_key.private_numbers().private_value.to_bytes(32, "big")
    publica = vapid.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    print(f"VAPID_PRIVATE_KEY={_b64url(privada)}")
    print(f"VAPID_PUBLIC_KEY={_b64url(publica)}")
    print("VAPID_SUBJECT=mailto:responsavel@seudominio.com")


if __name__ == "__main__":
    main()
