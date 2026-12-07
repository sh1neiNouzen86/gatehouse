from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import AuditEvent
from app.schemas import AuditEventOut

router = APIRouter()


@router.get('/audit', response_model=list[AuditEventOut])
def list_audit(
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0, le=10000),
    actor: str | None = Query(None),
    event_type: str | None = Query(None),
    service_id: str | None = Query(None),
    deployment_id: str | None = Query(None),
    db: Session = Depends(get_db),
):
    query = db.query(AuditEvent)
    if actor is not None:
        query = query.filter(AuditEvent.actor == actor)
    if event_type is not None:
        query = query.filter(AuditEvent.action == event_type)
    if service_id is not None:
        query = query.filter(AuditEvent.target_type == 'service', AuditEvent.target_id == service_id)
    if deployment_id is not None:
        query = query.filter(AuditEvent.target_type == 'deployment', AuditEvent.target_id == deployment_id)
    rows = query.order_by(AuditEvent.at.desc(), AuditEvent.id.desc()).offset(offset).limit(limit).all()
    out = []
    for row in rows:
        detail = row.detail
        try:
            detail = json.loads(row.detail)
        except Exception:
            pass
        out.append({'id': row.id, 'at': row.at, 'actor': row.actor, 'action': row.action, 'target_type': row.target_type, 'target_id': row.target_id, 'detail': detail})
    return out
