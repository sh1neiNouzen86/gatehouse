from __future__ import annotations

import json

from app.models import AuditEvent

SECRET_KEYS = ('credential', 'token', 'secret', 'password', 'api_key', 'authorization')


def redact_detail(detail):
    if isinstance(detail, dict):
        out = {}
        for key, value in detail.items():
            lowered = str(key).lower()
            if any(word in lowered for word in SECRET_KEYS):
                out[key] = '[REDACTED]'
            elif isinstance(value, dict):
                out[key] = redact_detail(value)
            elif isinstance(value, str) and any(word in value.lower() for word in ('bearer ',)):
                out[key] = '[REDACTED]'
            else:
                out[key] = value
        return out
    if isinstance(detail, str):
        lowered = detail.lower()
        if any(word in lowered for word in SECRET_KEYS):
            return '[REDACTED]'
        return detail
    return detail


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
