from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from gatehouse_shared.classify import classify

from app import audit
from app.db import get_db
from app.models import Node, Service
from app.schemas import ServiceCreate, ServiceOut, ServicePatch

router = APIRouter()


def service_out(service):
    return {'id': service.id, 'name': service.name, 'node_id': service.node_id, 'node_name': service.node_name, 'address': service.address, 'port': service.port, 'protocol': service.protocol, 'source': service.source, 'classification': service.classification, 'classification_reason': service.classification_reason, 'health': service.health, 'exposure': service.exposure, 'notes': service.notes, 'created_at': service.created_at}


@router.post('/services', response_model=ServiceOut, status_code=201)
def create_service(payload: ServiceCreate, db: Session = Depends(get_db)):
    node = db.query(Node).filter(Node.id == payload.node_id).first()
    if node is None:
        raise HTTPException(status_code=404, detail='node not found')
    classification, reason = classify(payload.name, payload.port, payload.protocol)
    service = Service(name=payload.name, node_id=node.id, node_name=node.name, address=node.tailscale_ip or node.address, port=payload.port, protocol=payload.protocol, source=payload.source, classification=classification, classification_reason=reason, health='unknown', exposure='private')
    db.add(service)
    db.commit()
    db.refresh(service)
    audit.record(db, 'api', 'service.create', 'service', service.id, {'name': service.name, 'classification': classification})
    return service_out(service)


@router.get('/services', response_model=list[ServiceOut])
def list_services(exposure: str | None = None, health: str | None = None, node_id: str | None = None, db: Session = Depends(get_db)):
    query = db.query(Service).filter(Service.archived == False)
    if exposure:
        query = query.filter(Service.exposure == exposure)
    if health:
        query = query.filter(Service.health == health)
    if node_id:
        query = query.filter(Service.node_id == node_id)
    rows = query.order_by(Service.created_at).all()
    return [service_out(row) for row in rows]


@router.get('/services/{service_id}', response_model=ServiceOut)
def get_service(service_id: str, db: Session = Depends(get_db)):
    service = db.query(Service).filter(Service.id == service_id).first()
    if service is None:
        raise HTTPException(status_code=404, detail='service not found')
    return service_out(service)


@router.patch('/services/{service_id}', response_model=ServiceOut)
def patch_service(service_id: str, payload: ServicePatch, db: Session = Depends(get_db)):
    service = db.query(Service).filter(Service.id == service_id).first()
    if service is None:
        raise HTTPException(status_code=404, detail='service not found')
    if payload.name is not None:
        service.name = payload.name
    if payload.health is not None:
        service.health = payload.health
    if payload.notes is not None:
        service.notes = payload.notes
    db.commit()
    db.refresh(service)
    audit.record(db, 'api', 'service.update', 'service', service.id, {'name': service.name})
    return service_out(service)


@router.delete('/services/{service_id}')
def delete_service(service_id: str, db: Session = Depends(get_db)):
    service = db.query(Service).filter(Service.id == service_id).first()
    if service is None:
        raise HTTPException(status_code=404, detail='service not found')
    service.archived = True
    db.commit()
    audit.record(db, 'api', 'service.archive', 'service', service.id, {'name': service.name})
    return {'archived': True}
