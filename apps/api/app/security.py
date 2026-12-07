from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException

from app import accounts
from app.config import get_settings
from app.db import get_db


def _check_token(authorization: str | None, expected: str):
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(status_code=401, detail='missing bearer token')
    token = authorization[7:].strip()
    # Bytes, not str: compare_digest raises TypeError on a non-ASCII str, which would turn a bad header into a 500.
    if not expected or not secrets.compare_digest(token.encode('utf-8'), expected.encode('utf-8')):
        raise HTTPException(status_code=401, detail='invalid token')


@dataclass
class Principal:
    via: str
    session: str = ''


def principal_from(authorization: str | None, db):
    if not authorization or not authorization.startswith('Bearer '):
        return None
    token = authorization[7:].strip()
    settings = get_settings()
    expected = settings.gatehouse_api_token
    if expected and secrets.compare_digest(token.encode('utf-8'), expected.encode('utf-8')):
        return Principal('api_token')
    row = accounts.find_session(db, token)
    if row is None:
        return None
    return Principal(row.method, row.token_hash)


def require_user(authorization: str | None = Header(default=None), db=Depends(get_db)):
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(status_code=401, detail='missing bearer token')
    principal = principal_from(authorization, db)
    if principal is None:
        raise HTTPException(status_code=401, detail='invalid token')
    return principal


def require_agent_token(authorization: str | None = Header(default=None)):
    settings = get_settings()
    _check_token(authorization, settings.gatehouse_agent_token)
    return 'agent'


def encrypt_credential(credential: str) -> str:
    return get_settings().fernet().encrypt(credential.encode()).decode()


def decrypt_credential(encrypted: str) -> str:
    return get_settings().fernet().decrypt(encrypted.encode()).decode()


def credential_hint(credential: str) -> str:
    if len(credential) >= 4:
        return '****' + credential[-4:]
    return '****'


class RedactingFilter(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) == 5 and isinstance(record.args[2], str) and '/auth/oauth/callback' in record.args[2]:
            record.args = record.args[:2] + (record.args[2].split('?')[0],) + record.args[3:]
            return True
        try:
            msg = record.getMessage()
        except Exception:
            return True
        lowered = msg.lower()
        if 'bearer ' in lowered:
            idx = lowered.find('bearer ')
            head = msg[:idx + 7]
            rest = msg[idx + 7:]
            parts = rest.split(None, 1)
            tail = ''
            if len(parts) > 1:
                tail = ' ' + parts[1]
            record.msg = head + '[REDACTED]' + tail
            record.args = ()
            return True
        for word in ('credential', 'secret', 'password', 'api_key', 'gatehouse_api_token', 'gatehouse_agent_token', 'gatehouse_secret_key'):
            if word in lowered:
                record.msg = '[REDACTED]'
                record.args = ()
                return True
        return True


def install_logging_filter():
    root = logging.getLogger()
    root.addFilter(RedactingFilter())
    for name in ('uvicorn', 'uvicorn.access', 'uvicorn.error', 'fastapi'):
        logging.getLogger(name).addFilter(RedactingFilter())
    # httpx logs every request URL at INFO, and Namecheap carries its API key in the query string. A filter on a logger
    # never sees records propagating up from child loggers, so the redaction above cannot catch this: silence it at the source.
    for name in ('httpx', 'httpcore'):
        logging.getLogger(name).setLevel(logging.WARNING)
