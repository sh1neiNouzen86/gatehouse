"""Helpers for recording trace spans. A trace is the set of spans sharing one trace_id."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models import Span


def new_id() -> str:
    return uuid.uuid4().hex[:16]


def record_span(db: Session, trace_id: str, name: str, kind: str, started_at: datetime, duration_ms: float,
                status: str = 'ok', parent_id: str | None = None, service_id: str | None = None,
                attrs: dict | None = None) -> str:
    """Add one span (the caller commits). Attributes must never contain secrets."""
    span_id = new_id()
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    db.add(Span(id=span_id, trace_id=trace_id, parent_id=parent_id, name=name, kind=kind, service_id=service_id,
                started_at=started_at, duration_ms=float(duration_ms), status=status, attrs_json=json.dumps(attrs or {})))
    return span_id
