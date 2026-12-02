from __future__ import annotations

import json

from app.models import AuditEvent

SECRET_KEYS = ('credential', 'token', 'secret', 'password', 'passwd', 'api_key', 'apikey', 'authorization', 'private_key', 'access_key')
AUTH_VALUE_MARKERS = ('bearer ', 'basic ')


def _is_secret_key(key):
    lowered = str(key).lower()
    return any(word in lowered for word in SECRET_KEYS)


def _is_auth_value(value):
    return any(marker in value.lower() for marker in AUTH_VALUE_MARKERS)


def _redact_any(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if _is_secret_key(key):
                out[key] = '[REDACTED]'
            else:
                out[key] = _redact_any(item)
        return out
    if isinstance(value, list):
        return [_redact_any(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_any(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return [_redact_any(item) for item in value]
    if isinstance(value, str):
        if _is_auth_value(value):
            return '[REDACTED]'
        return value
    return value


def redact_detail(detail):
    if isinstance(detail, str):
        lowered = detail.lower()
        if _is_auth_value(detail) or any(word in lowered for word in SECRET_KEYS):
            return '[REDACTED]'
        return detail
    return _redact_any(detail)


def record(db, actor, action, target_type, target_id, detail=None):
    redacted = redact_detail(detail or {})
    if isinstance(redacted, str):
        detail_text = redacted
    else:
        detail_text = json.dumps(redacted, default=str)
    event = AuditEvent(actor=actor, action=action, target_type=target_type, target_id=str(target_id), detail=detail_text)
    db.add(event)
    db.commit()
    return event
