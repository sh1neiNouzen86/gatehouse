from __future__ import annotations

from app.security import decrypt_credential
from gatehouse_dns.registry import get_provider


class CredentialUnreadable(Exception):
    pass


def read_credential(conn) -> str:
    try:
        return decrypt_credential(conn.credential_encrypted)
    except Exception:
        raise CredentialUnreadable() from None


async def list_provider_zones(conn, *, transport=None) -> list[dict]:
    credential = read_credential(conn)
    provider = get_provider(conn.provider, credential, transport=transport)
    zones = await provider.list_zones()
    out = [{'id': zone.id, 'name': zone.name} for zone in zones]
    out.sort(key=lambda item: item['name'])
    return out[:1000]
