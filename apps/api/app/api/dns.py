from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import audit
from app import dns_provider_oauth
from app.db import get_db
from app.models import Deployment, DnsConnection, DnsOAuthClient, Domain
from app.schemas import DnsConnectionCreate, DnsConnectionOut, DomainCreate, DomainOut
from app.security import Principal, credential_hint, decrypt_credential, encrypt_credential, require_user

router = APIRouter()


def dns_out(conn):
    hint = '****'
    try:
        if conn.credential_encrypted:
            plaintext = decrypt_credential(conn.credential_encrypted)
            try:
                parsed = json.loads(plaintext)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, dict) and isinstance(parsed.get('access_token_encrypted'), str) and parsed.get('access_token_encrypted'):
                hint = '****'
            else:
                hint = credential_hint(plaintext)
    except Exception:
        hint = '****'
    return {'id': conn.id, 'provider': conn.provider, 'label': conn.label, 'credential_hint': hint, 'status': conn.status, 'created_at': conn.created_at}


def domain_out(domain):
    return {'id': domain.id, 'zone': domain.zone, 'dns_connection_id': domain.dns_connection_id, 'provider': domain.provider, 'created_at': domain.created_at}


def oauth_client_out(row):
    scopes = row.scopes.split() if isinstance(row.scopes, str) and row.scopes else []
    client_id = row.client_id or ''
    return {'id': row.id, 'provider': row.provider, 'label': row.label, 'client_id_hint': '***' + client_id[-4:] if client_id else '***', 'has_secret': bool(row.client_secret_encrypted), 'scopes': scopes, 'created_at': row.created_at}


def _reg_value(result, key):
    if isinstance(result, dict):
        return result.get(key) or ''
    return getattr(result, key, '') or ''


class DnsOAuthClientCreateBody(BaseModel):
    provider: Literal['cloudflare', 'digitalocean']
    label: str = Field(default='', max_length=100)
    client_id: str | None = Field(default=None, max_length=512)
    client_secret: str | None = Field(default=None, max_length=8192)
    scopes: list[str] = Field(default_factory=list)


class DnsOAuthStartBody(BaseModel):
    oauth_client_id: str = Field(max_length=64)
    label: str = Field(default='', max_length=100)
    browser_key: str = Field(min_length=32, max_length=128)


class DnsOAuthFinishBody(BaseModel):
    ticket: str = Field(min_length=1, max_length=256)
    browser_key: str = Field(min_length=32, max_length=128)


class DnsOAuthStartResponse(BaseModel):
    url: str


@router.get('/dns-connections/oauth/clients')
def list_dns_oauth_clients(who: Principal = Depends(require_user), db: Session = Depends(get_db)):
    rows = db.query(DnsOAuthClient).order_by(DnsOAuthClient.created_at).all()
    return [oauth_client_out(row) for row in rows]


@router.post('/dns-connections/oauth/clients', status_code=201)
def create_dns_oauth_client(payload: DnsOAuthClientCreateBody, who: Principal = Depends(require_user), db: Session = Depends(get_db)):
    if len(payload.scopes) > 10 or any(len(s) > 128 for s in payload.scopes):
        raise HTTPException(status_code=400, detail='scopes invalid')
    if db.query(DnsOAuthClient).count() >= 20:
        raise HTTPException(status_code=400, detail='too many oauth clients')
    if payload.provider == 'cloudflare' and not payload.client_id:
        raise HTTPException(status_code=400, detail='client_id required')
    if payload.provider == 'digitalocean' and not payload.client_id:
        try:
            registered = dns_provider_oauth.register_profile(payload.provider, scopes=payload.scopes)
        except dns_provider_oauth.DnsOAuthError:
            raise HTTPException(status_code=400, detail='provider authorisation failed') from None
        client_id = _reg_value(registered, 'client_id')
        client_secret_encrypted = _reg_value(registered, 'client_secret_encrypted')
        registration_encrypted = _reg_value(registered, 'registration_encrypted')
    else:
        client_id = payload.client_id or ''
        client_secret_encrypted = encrypt_credential(payload.client_secret) if payload.client_secret else ''
        registration_encrypted = ''
    row = DnsOAuthClient(provider=payload.provider, label=payload.label, client_id=client_id, client_secret_encrypted=client_secret_encrypted, registration_encrypted=registration_encrypted, scopes=' '.join(payload.scopes))
    db.add(row)
    db.commit()
    db.refresh(row)
    audit.record(db, 'api', 'dns_oauth_client.create', 'dns_oauth_client', row.id, {'provider': row.provider, 'label': row.label})
    return oauth_client_out(row)


@router.delete('/dns-connections/oauth/clients/{client_id}')
def delete_dns_oauth_client(client_id: str, who: Principal = Depends(require_user), db: Session = Depends(get_db)):
    row = db.query(DnsOAuthClient).filter(DnsOAuthClient.id == client_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail='not found')
    db.delete(row)
    db.commit()
    audit.record(db, 'api', 'dns_oauth_client.delete', 'dns_oauth_client', client_id, {'provider': row.provider})
    return {'deleted': True}


@router.post('/dns-connections/oauth/start', response_model=DnsOAuthStartResponse)
def dns_oauth_start(payload: DnsOAuthStartBody, who: Principal = Depends(require_user), db: Session = Depends(get_db)):
    row = db.query(DnsOAuthClient).filter(DnsOAuthClient.id == payload.oauth_client_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail='not found')
    try:
        result = dns_provider_oauth.start_for_client(row, who, payload.browser_key, label=payload.label or row.label)
    except dns_provider_oauth.DnsOAuthError:
        raise HTTPException(status_code=400, detail='provider authorisation failed') from None
    url = result if isinstance(result, str) else result.get('url') if isinstance(result, dict) else None
    if not isinstance(url, str) or not url:
        raise HTTPException(status_code=502, detail='provider authorisation failed')
    return {'url': url}


@router.post('/dns-connections/oauth/finish', response_model=DnsConnectionOut, status_code=201)
def dns_oauth_finish(payload: DnsOAuthFinishBody, who: Principal = Depends(require_user), db: Session = Depends(get_db)):
    try:
        redeemed = dns_provider_oauth.finish(payload.ticket, principal=who, browser_key=payload.browser_key)
        envelope = redeemed.get('envelope') if isinstance(redeemed, dict) else None
        label = redeemed.get('label', '') if isinstance(redeemed, dict) else ''
    except dns_provider_oauth.DnsOAuthError as exc:
        message = str(exc)
        if any(word in message for word in ('expired', 'already used', 'mismatch', 'binding')):
            raise HTTPException(status_code=401, detail='sign-in expired') from None
        raise HTTPException(status_code=400, detail='sign-in failed') from None
    if not isinstance(envelope, dict) or not envelope.get('provider'):
        raise HTTPException(status_code=502, detail='sign-in failed')
    conn = DnsConnection(provider=envelope['provider'], label=label if isinstance(label, str) else '', credential_encrypted=encrypt_credential(json.dumps(envelope)), status='unvalidated')
    db.add(conn)
    db.commit()
    db.refresh(conn)
    audit.record(db, 'api', 'dns_connection.create', 'dns_connection', conn.id, {'provider': conn.provider, 'label': conn.label, 'via': 'oauth'})
    return dns_out(conn)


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
