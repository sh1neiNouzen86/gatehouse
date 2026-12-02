from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from gatehouse_shared.classify import classify

from app import audit
from app.db import get_db
from app.models import Node, Service
from app.schemas import HeartbeatRequest
from app.security import require_agent_token

router = APIRouter()


@router.post('/agent/heartbeat', dependencies=[Depends(require_agent_token)])
def heartbeat(payload: HeartbeatRequest, db: Session = Depends(get_db)):
    node = db.query(Node).filter(Node.name == payload.node_name, Node.archived == False).first()
    now = datetime.now(timezone.utc)
    if node is None:
        node = Node(name=payload.node_name, os='linux', address='', kind='agent', status='online', last_heartbeat=now)
        db.add(node)
        db.commit()
        db.refresh(node)
    else:
        node.status = 'online'
        node.last_heartbeat = now
        db.commit()
    accepted = 0
    for item in payload.services:
        existing = db.query(Service).filter(Service.node_id == node.id, Service.name == item.name, Service.port == item.port, Service.archived == False).first()
        if existing is not None:
            if item.protocol in ('http', 'https') and existing.protocol != item.protocol:
                existing.protocol = item.protocol
                classification, reason = classify(item.name, item.port, item.protocol)
                existing.classification = classification
                existing.classification_reason = reason
            accepted += 1
            continue
        classification, reason = classify(item.name, item.port, item.protocol)
        service = Service(name=item.name, node_id=node.id, node_name=node.name, address=node.tailscale_ip or node.address, port=item.port, protocol=item.protocol, source=item.source, classification=classification, classification_reason=reason, health='unknown', exposure='private')
        db.add(service)
        accepted += 1
    db.commit()
    audit.record(db, 'agent', 'agent.heartbeat', 'node', node.id, {'node_name': node.name, 'accepted': accepted})
    return {'accepted': accepted}
