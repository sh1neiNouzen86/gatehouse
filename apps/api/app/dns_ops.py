from __future__ import annotations

import json
import time

from sqlalchemy import update
from sqlalchemy.orm import object_session

from app import audit
from app import dns_provider_oauth
from app.dns_provider_oauth import DnsOAuthError, decrypt_envelope, envelope_expired
from app.models import DnsConnection
from app.security import decrypt_credential, encrypt_credential
from gatehouse_dns.registry import get_provider


class CredentialUnreadable(Exception):
    pass


_LEASE_SECONDS = 30
_WAIT_SECONDS = 15
_POLL_SECONDS = 0.5
_MAX_ATTEMPTS = 3


def _oauth_envelope(plaintext):
    try:
        parsed = json.loads(plaintext)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    marker = parsed.get('access_token_encrypted')
    if not isinstance(marker, str) or not marker:
        return None
    return parsed


def is_oauth_connection(conn) -> bool:
    '''True only for an OAuth envelope; never returns a secret.'''
    try:
        plaintext = decrypt_credential(conn.credential_encrypted)
    except Exception:
        return False
    return _oauth_envelope(plaintext) is not None


def _oauth_access_token(plaintext):
    parsed = _oauth_envelope(plaintext)
    if parsed is None:
        return None
    try:
        decoded = decrypt_envelope(parsed)
    except DnsOAuthError:
        raise CredentialUnreadable() from None
    if envelope_expired(parsed):
        raise CredentialUnreadable() from None
    access_token = decoded.get('access_token')
    if not isinstance(access_token, str) or not access_token:
        raise CredentialUnreadable() from None
    return access_token


def _wait_for_refreshed_token(db, conn, old_ciphertext):
    deadline = time.time() + _WAIT_SECONDS
    while time.time() < deadline:
        time.sleep(_POLL_SECONDS)
        try:
            db.refresh(conn)
            current = conn.credential_encrypted
            plaintext = decrypt_credential(current)
        except Exception:
            raise CredentialUnreadable() from None
        if current == old_ciphertext:
            continue
        if _oauth_envelope(plaintext) is None:
            raise CredentialUnreadable()
        return _oauth_access_token(plaintext)
    raise CredentialUnreadable()


def refresh_connection(conn, transport=None) -> str:
    db = object_session(conn)
    if db is None:
        raise CredentialUnreadable()
    for _attempt in range(_MAX_ATTEMPTS):
        try:
            db.refresh(conn)
            current_ciphertext = conn.credential_encrypted
            plaintext = decrypt_credential(current_ciphertext)
        except Exception:
            raise CredentialUnreadable() from None
        envelope = _oauth_envelope(plaintext)
        if envelope is None:
            raise CredentialUnreadable()
        if not envelope_expired(envelope):
            return _oauth_access_token(plaintext)
        provider = envelope.get('provider')
        lease_until = envelope.get('refresh_lease_until')
        if isinstance(lease_until, (int, float)) and not isinstance(lease_until, bool) and lease_until > time.time():
            return _wait_for_refreshed_token(db, conn, current_ciphertext)
        leased = dict(envelope)
        leased['refresh_lease_until'] = time.time() + _LEASE_SECONDS
        try:
            leased_ciphertext = encrypt_credential(json.dumps(leased))
        except Exception:
            raise CredentialUnreadable() from None
        try:
            claimed = db.execute(update(DnsConnection).where(DnsConnection.id == conn.id, DnsConnection.credential_encrypted == current_ciphertext).values(credential_encrypted=leased_ciphertext))
            db.commit()
        except Exception:
            raise CredentialUnreadable() from None
        if claimed.rowcount != 1:
            continue
        try:
            new_envelope = dns_provider_oauth.refresh(provider, envelope, transport=transport)
        except Exception:
            try:
                restored_ciphertext = encrypt_credential(json.dumps(envelope))
                db.execute(update(DnsConnection).where(DnsConnection.id == conn.id, DnsConnection.credential_encrypted == leased_ciphertext).values(credential_encrypted=restored_ciphertext, status='invalid'))
                db.commit()
                db.refresh(conn)
            except Exception:
                try:
                    db.rollback()
                except Exception:
                    pass
            try:
                audit.record(db, 'system', 'dns_connection.refresh_failed', 'dns_connection', conn.id, {'provider': provider})
            except Exception:
                pass
            raise CredentialUnreadable() from None
        try:
            new_ciphertext = encrypt_credential(json.dumps(new_envelope))
            stored = db.execute(update(DnsConnection).where(DnsConnection.id == conn.id, DnsConnection.credential_encrypted == leased_ciphertext).values(credential_encrypted=new_ciphertext))
            db.commit()
            if stored.rowcount != 1:
                raise CredentialUnreadable()
            db.refresh(conn)
        except CredentialUnreadable:
            raise
        except Exception:
            raise CredentialUnreadable() from None
        audit.record(db, 'system', 'dns_connection.token_refreshed', 'dns_connection', conn.id, {'provider': provider})
        try:
            decoded = decrypt_envelope(new_envelope)
        except DnsOAuthError:
            raise CredentialUnreadable() from None
        token = decoded.get('access_token')
        if not isinstance(token, str) or not token:
            raise CredentialUnreadable()
        return token
    raise CredentialUnreadable()


def read_credential(conn, transport=None) -> str:
    try:
        plaintext = decrypt_credential(conn.credential_encrypted)
    except Exception:
        raise CredentialUnreadable() from None
    envelope = _oauth_envelope(plaintext)
    if envelope is None:
        return plaintext
    if envelope_expired(envelope):
        return refresh_connection(conn, transport=transport)
    return _oauth_access_token(plaintext)


async def list_provider_zones(conn, *, transport=None) -> list[dict]:
    credential = read_credential(conn, transport=transport)
    provider = get_provider(conn.provider, credential, transport=transport)
    zones = await provider.list_zones()
    out = [{'id': zone.id, 'name': zone.name} for zone in zones]
    out.sort(key=lambda item: item['name'])
    return out[:1000]
