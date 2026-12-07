from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import audit
from app.db import get_db
from app.models import Deployment, DnsConnection, Domain
from app.schemas import DnsConnectionCreate, DnsConnectionOut, DomainCreate, DomainOut
from app.security import credential_hint, decrypt_credential, encrypt_credential

router = APIRouter()


def dns_out(conn):
    hint = '****'
    try:
        if conn.credential_encrypted:
            hint = credential_hint(decrypt_credential(conn.credential_encrypted))
    except Exception:
        hint = '****'
    return {'id': conn.id, 'provider': conn.provider, 'label': conn.label, 'credential_hint': hint, 'status': conn.status, 'created_at': conn.created_at}


def domain_out(domain):
    return {'id': domain.id, 'zone': domain.zone, 'dns_connection_id': domain.dns_connection_id, 'provider': domain.provider, 'created_at': domain.created_at}


@router.post('/dns-connections', response_model=DnsConnectionOut, status_code=201)
def create_dns_connection(payload: DnsConnectionCreate, db: Session = Depends(get_db)):
    conn = DnsConnection(provider=payload.provider, label=payload.label, credential_encrypted=encrypt_credential(payload.credential), status='unvalidated')
    db.add(conn)
    db.commit()
    db.refresh(conn)
    audit.record(db, 'api', 'dns_connection.create', 'dns_connection', conn.id, {'provider': conn.provider, 'label': conn.label})
    return dns_out(conn)


@router.get('/dns-connections', response_model=list[DnsConnectionOut])
def list_dns_connections(db: Session = Depends(get_db)):
    rows = db.query(DnsConnection).order_by(DnsConnection.created_at).all()
    return [dns_out(row) for row in rows]


@router.delete('/dns-connections/{conn_id}')
def delete_dns_connection(conn_id: str, db: Session = Depends(get_db)):
    conn = db.query(DnsConnection).filter(DnsConnection.id == conn_id).first()
    if conn is None:
        raise HTTPException(status_code=404, detail='dns connection not found')
    db.delete(conn)
    db.commit()
    audit.record(db, 'api', 'dns_connection.delete', 'dns_connection', conn_id, {'provider': conn.provider})
    return {'deleted': True}


@router.post('/domains', response_model=DomainOut, status_code=201)
def create_domain(payload: DomainCreate, db: Session = Depends(get_db)):
    conn = db.query(DnsConnection).filter(DnsConnection.id == payload.dns_connection_id).first()
    if conn is None:
        raise HTTPException(status_code=404, detail='dns connection not found')
    domain = Domain(zone=payload.zone, dns_connection_id=conn.id, provider=conn.provider)
    db.add(domain)
    db.commit()
    db.refresh(domain)
    audit.record(db, 'api', 'domain.create', 'domain', domain.id, {'zone': domain.zone})
    return domain_out(domain)


@router.delete('/domains/{domain_id}')
def delete_domain(domain_id: str, db: Session = Depends(get_db)):
    domain = db.query(Domain).filter(Domain.id == domain_id).first()
    if domain is None:
        raise HTTPException(status_code=404, detail='domain not found')
    zone = domain.zone.lower()
    live = db.query(Deployment).filter(Deployment.state.in_(['APPROVED', 'APPLYING', 'ACTIVE', 'VERIFICATION_FAILED', 'APPLY_FAILED'])).all()
    if any(row.hostname == zone or row.hostname.endswith('.' + zone) for row in live):
        raise HTTPException(status_code=409, detail='disable or cancel the deployments under this domain first')
    db.delete(domain)
    db.commit()
    audit.record(db, 'api', 'domain.delete', 'domain', domain_id, {'zone': zone})
    return {'deleted': True}


@router.get('/domains', response_model=list[DomainOut])
def list_domains(db: Session = Depends(get_db)):
    rows = db.query(Domain).order_by(Domain.created_at).all()
    return [domain_out(row) for row in rows]
