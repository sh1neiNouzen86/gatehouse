from __future__ import annotations

import json

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import AuditEvent
from app.schemas import AuditEventOut

router = APIRouter()


@router.get('/audit', response_model=list[AuditEventOut])
def list_audit(limit: int = 100, db: Session = Depends(get_db)):
    rows = db.query(AuditEvent).order_by(AuditEvent.at.desc()).limit(limit).all()
    out = []
    for row in rows:
        detail = row.detail
        try:
            detail = json.loads(row.detail)
        except Exception:
            pass
        out.append({'id': row.id, 'at': row.at, 'actor': row.actor, 'action': row.action, 'target_type': row.target_type, 'target_id': row.target_id, 'detail': detail})
    return out
