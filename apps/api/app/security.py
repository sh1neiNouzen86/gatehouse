from __future__ import annotations

import logging
import secrets

from fastapi import Header, HTTPException

from app.config import get_settings


def _check_token(authorization: str | None, expected: str):
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(status_code=401, detail='missing bearer token')
    token = authorization[7:].strip()
    if not expected or not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail='invalid token')


def require_api_token(authorization: str | None = Header(default=None)):
    settings = get_settings()
    _check_token(authorization, settings.gatehouse_api_token)
    return 'api'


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
