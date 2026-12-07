"""Setup checks for a deployment, its options, and the confirmed changes outside Gatehouse."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import audit, cloudflare_outside, dns_ops
from app.config import get_settings
from app.db import get_db
from app.deploy import options_for
from app.models import Deployment, DnsConnection, Domain
from app.plan import valid_host_header
from app.readiness import readiness

router = APIRouter()
_EDITABLE = ('DRAFT', 'VALIDATION_FAILED', 'READY_FOR_APPROVAL', 'ROLLED_BACK', 'DISABLED')
_TUNNEL_ID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


class Options(BaseModel):
    host_header: str = Field(default='', max_length=260)
    skip_tls_verify: bool = False
    tunnel_id: str = Field(default='', max_length=36)


class ZoneConfirm(BaseModel):
    confirm_zone: str = Field(max_length=253)


class ZoneChange(ZoneConfirm):
    ids: list[str] | None = Field(default=None, max_length=8)


def _error(status, code, message):
    return JSONResponse(status_code=status, content={'error': {'code': code, 'message': message}})


def _deployment(db, deployment_id):
    row = db.query(Deployment).filter(Deployment.id == deployment_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail='deployment not found')
    return row


def _options_out(row):
    return {'host_header': row.host_header if row else '', 'skip_tls_verify': bool(row and row.skip_tls_verify), 'tunnel_id': row.tunnel_id if row else ''}


@router.get('/deployments/{deployment_id}/readiness')
def get_readiness(deployment_id: str, db: Session = Depends(get_db)):
    return readiness(db, _deployment(db, deployment_id))


@router.get('/deployments/{deployment_id}/options')
def get_options(deployment_id: str, db: Session = Depends(get_db)):
    return _options_out(options_for(db, _deployment(db, deployment_id)))


@router.put('/deployments/{deployment_id}/options')
def put_options(deployment_id: str, payload: Options, db: Session = Depends(get_db)):
    deployment = _deployment(db, deployment_id)
    if deployment.state not in _EDITABLE:
        raise HTTPException(status_code=409, detail='options cannot change while the deployment is ' + deployment.state)
    host_header, tunnel_id = payload.host_header.strip(), payload.tunnel_id.strip().lower()
    if not valid_host_header(host_header):
        raise HTTPException(status_code=422, detail='the Host header must be a host name, optionally with a port')
    if tunnel_id and not _TUNNEL_ID.fullmatch(tunnel_id):
        raise HTTPException(status_code=422, detail='that is not a tunnel id')
    row = options_for(db, deployment, create=True)
    if row.tunnel_service and tunnel_id != row.tunnel_id:
        raise HTTPException(status_code=409, detail='a hostname Gatehouse added is still on the current tunnel: remove it there first')
    row.host_header, row.skip_tls_verify, row.tunnel_id = host_header, payload.skip_tls_verify, tunnel_id
    if deployment.state == 'READY_FOR_APPROVAL':
        deployment.state = 'DRAFT'  # what was checked is no longer what would be published
    db.commit()
    audit.record(db, 'api', 'deployment.options', 'deployment', deployment.id, _options_out(row))
    return _options_out(row)


def _cloudflare(db, domain_id, writing):
    """The domain and its token, or the refusal to send back."""
    domain = db.query(Domain).filter(Domain.id == domain_id).first()
    if domain is None:
        raise HTTPException(status_code=404, detail='domain not found')
    settings = get_settings()
    if writing and not (settings.gatehouse_live_dns and settings.gatehouse_manage_cloudflare):
        return None, None, _error(409, 'outside_changes_disabled', 'set GATEHOUSE_LIVE_DNS=1 and GATEHOUSE_MANAGE_CLOUDFLARE=1 to let Gatehouse change Cloudflare')
    if not settings.gatehouse_live_dns:
        return None, None, _error(409, 'live_dns_disabled', 'set GATEHOUSE_LIVE_DNS=1 to contact the DNS provider')
    conn = db.query(DnsConnection).filter(DnsConnection.id == domain.dns_connection_id).first()
    if conn is None or conn.provider != 'cloudflare':
        raise HTTPException(status_code=422, detail='this domain has no Cloudflare connection')
    try:
        return domain, dns_ops.read_credential(conn), None
    except dns_ops.CredentialUnreadable:
        return None, None, _error(409, 'credential_unreadable', 'the stored credential cannot be read; add the connection again')


async def _ask(call):
    try:
        return await call, None
    except cloudflare_outside.OutsideRefused as exc:
        return None, _error(409, 'refused', str(exc))
    except cloudflare_outside.OutsideError as exc:
        return None, _error(502, 'provider_error', str(exc))


def _confirm(domain, confirm_zone):
    if confirm_zone.strip().lower() != domain.zone.lower():
        raise HTTPException(status_code=422, detail='type the zone name to confirm')


@router.get('/domains/{domain_id}/zone-settings')
async def zone_settings(domain_id: str, db: Session = Depends(get_db)):
    domain, token, refusal = _cloudflare(db, domain_id, writing=False)
    if refusal:
        return refusal
    found, failed = await _ask(cloudflare_outside.read_zone_settings(token, domain.zone))
    return failed or found


@router.get('/domains/{domain_id}/tunnels')
async def tunnels(domain_id: str, db: Session = Depends(get_db)):
    domain, token, refusal = _cloudflare(db, domain_id, writing=False)
    if refusal:
        return refusal
    found, failed = await _ask(cloudflare_outside.list_tunnels(token, domain.zone))
    return failed or found


@router.post('/domains/{domain_id}/zone-settings')
async def change_zone_settings(domain_id: str, payload: ZoneChange, db: Session = Depends(get_db)):
    domain, token, refusal = _cloudflare(db, domain_id, writing=True)
    if refusal:
        return refusal
    _confirm(domain, payload.confirm_zone)
    ids = payload.ids if payload.ids is not None else list(cloudflare_outside.RECOMMENDED)
    found, failed = await _ask(cloudflare_outside.apply_zone_settings(token, domain.zone, ids))
    # Recorded either way: a failure part of the way through may still have changed something.
    audit.record(db, 'api', 'cloudflare.zone_settings', 'domain', domain.id, {'zone': domain.zone, 'ids': ids, 'ok': failed is None})
    return failed or found


@router.post('/domains/{domain_id}/certificate-token')
async def certificate_token(domain_id: str, payload: ZoneConfirm, db: Session = Depends(get_db)):
    """Hands the proxy the same token the DNS connection holds. Nothing is typed again and nothing is sent back."""
    domain, token, refusal = _cloudflare(db, domain_id, writing=True)
    if refusal:
        return refusal
    _confirm(domain, payload.confirm_zone)
    stored, failed = await _ask(cloudflare_outside.store_certificate_token(token))
    if failed:
        return failed
    audit.record(db, 'api', 'certificate_token.stored', 'domain', domain.id, {'where': stored['where']})
    return stored
