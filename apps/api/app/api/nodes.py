from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import audit
from app.db import get_db
from app.models import Node
from app.schemas import NodeCreate, NodeOut

router = APIRouter()


def node_out(node):
    return {'id': node.id, 'name': node.name, 'os': node.os, 'address': node.address, 'tailscale_ip': node.tailscale_ip, 'kind': node.kind, 'status': node.status, 'last_heartbeat': node.last_heartbeat, 'created_at': node.created_at}


@router.post('/nodes', response_model=NodeOut, status_code=201)
def create_node(payload: NodeCreate, db: Session = Depends(get_db)):
    node = Node(name=payload.name, os=payload.os, address=payload.address, tailscale_ip=payload.tailscale_ip, kind=payload.kind)
    db.add(node)
    db.commit()
    db.refresh(node)
    audit.record(db, 'api', 'node.create', 'node', node.id, {'name': node.name})
    return node_out(node)


@router.get('/nodes', response_model=list[NodeOut])
def list_nodes(db: Session = Depends(get_db)):
    rows = db.query(Node).filter(Node.archived == False).order_by(Node.created_at).all()
    return [node_out(row) for row in rows]


@router.get('/nodes/{node_id}', response_model=NodeOut)
def get_node(node_id: str, db: Session = Depends(get_db)):
    node = db.query(Node).filter(Node.id == node_id).first()
    if node is None:
        raise HTTPException(status_code=404, detail='node not found')
    return node_out(node)


@router.delete('/nodes/{node_id}')
def delete_node(node_id: str, db: Session = Depends(get_db)):
    node = db.query(Node).filter(Node.id == node_id).first()
    if node is None:
        raise HTTPException(status_code=404, detail='node not found')
    node.archived = True
    db.commit()
    audit.record(db, 'api', 'node.archive', 'node', node.id, {'name': node.name})
    return {'archived': True}
