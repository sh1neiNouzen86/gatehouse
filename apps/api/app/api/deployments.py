from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import audit
from app.config import get_settings
from app.db import get_db
from app.deploy import RouteNotRemoved, apply_deployment, build_preview, deployment_out, disable_all_public, disable_deployment, rollback_deployment, transition, validate_deployment
from pydantic import BaseModel, Field

from app.models import Deployment, DeploymentOptions, Domain, Service
from app.schemas import ApproveRequest, DeploymentCreate, DeploymentOut, PreviewOut

router = APIRouter()


class DomainSwitchRequest(BaseModel):
    to_domain_id: str
    approved_by: str = Field(min_length=1, max_length=100)
    confirm_zone: str = Field(max_length=253)  # the target zone, typed: every route on the old domain moves


# One live deployment per hostname. A draft that was never applied gives way to a newer one for the same name;
# anything approved or published must be disabled first.
_PRE_APPLY = ('DRAFT', 'VALIDATION_FAILED', 'READY_FOR_APPROVAL')
_ENDED = ('DISABLED', 'CANCELLED', 'ROLLED_BACK')


def _claim_hostname(db, hostname, actor):
    """Cancel unapplied drafts on hostname; return the deployment that still holds it (published or in flight), if any."""
    for other in db.query(Deployment).filter(Deployment.hostname == hostname, Deployment.state.notin_(_ENDED)).all():
        if other.state not in _PRE_APPLY:
            return other
        transition(other, 'CANCELLED')
        db.commit()
        audit.record(db, actor, 'deployment.cancel', 'deployment', other.id, {'reason': 'superseded by a new deployment for ' + hostname})
    return None


def _get_deployment(db, deployment_id):
    deployment = db.query(Deployment).filter(Deployment.id == deployment_id).first()
    if deployment is None:
        raise HTTPException(status_code=404, detail='deployment not found')
    return deployment


@router.post('/emergency/disable-public')
def emergency_disable_public(db: Session = Depends(get_db)):
    disabled, failed = disable_all_public(db)
    result = {'disabled': disabled, 'failed': failed} if failed else {'disabled': disabled}
    audit.record(db, 'api', 'emergency.disable_public', 'deployment', '', result)
    return result


@router.post('/deployments', response_model=DeploymentOut, status_code=201)
def create_deployment(payload: DeploymentCreate, db: Session = Depends(get_db)):
    service = db.query(Service).filter(Service.id == payload.service_id).first()
    if service is None:
        raise HTTPException(status_code=404, detail='service not found')
    domain = db.query(Domain).filter(Domain.id == payload.domain_id).first()
    if domain is None:
        raise HTTPException(status_code=404, detail='domain not found')
    if service.classification == 'sensitive' and payload.access != 'private':
        raise HTTPException(status_code=422, detail='a sensitive service can only be published privately')
    hostname = payload.subdomain.lower() + '.' + domain.zone.lower()
    holder = _claim_hostname(db, hostname, 'api')
    if holder is not None:
        raise HTTPException(status_code=409, detail=hostname + ' is already ' + holder.state.lower() + ' (deployment ' + holder.id + '): disable it before publishing it again')
    deployment = Deployment(service_id=service.id, service_name=service.name, hostname=hostname, ingress=payload.ingress, access=payload.access, state='DRAFT', errors_json='[]')
    db.add(deployment)
    db.commit()
    db.refresh(deployment)
    audit.record(db, 'api', 'deployment.create', 'deployment', deployment.id, {'hostname': hostname})
    return deployment_out(deployment)


@router.get('/deployments', response_model=list[DeploymentOut])
def list_deployments(db: Session = Depends(get_db)):
    rows = db.query(Deployment).order_by(Deployment.created_at).all()
    return [deployment_out(row) for row in rows]


@router.get('/deployments/{deployment_id}', response_model=DeploymentOut)
def get_deployment(deployment_id: str, db: Session = Depends(get_db)):
    return deployment_out(_get_deployment(db, deployment_id))


@router.get('/deployments/{deployment_id}/preview', response_model=PreviewOut)
def preview_deployment(deployment_id: str, db: Session = Depends(get_db)):
    deployment = _get_deployment(db, deployment_id)
    return build_preview(db, deployment)


@router.post('/deployments/{deployment_id}/validate', response_model=DeploymentOut)
def validate_deployment_endpoint(deployment_id: str, db: Session = Depends(get_db)):
    deployment = _get_deployment(db, deployment_id)
    if deployment.state not in ('DRAFT', 'VALIDATION_FAILED', 'ROLLED_BACK', 'DISABLED'):
        raise HTTPException(status_code=409, detail='cannot validate from ' + deployment.state)
    try:
        transition(deployment, 'VALIDATING')
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.commit()
    checks, info = validate_deployment(db, deployment)
    if info is not None and all(item['ok'] for item in checks):
        deployment.state = 'READY_FOR_APPROVAL'
        deployment.errors_json = '[]'
    else:
        deployment.state = 'VALIDATION_FAILED'
        deployment.errors_json = json.dumps([item['detail'] for item in checks if not item['ok']])
    db.commit()
    db.refresh(deployment)
    audit.record(db, 'api', 'deployment.validate', 'deployment', deployment.id, {'state': deployment.state, 'dns': 'skipped (dry run)'})
    return deployment_out(deployment)


@router.post('/deployments/{deployment_id}/approve', response_model=DeploymentOut)
def approve_deployment(deployment_id: str, payload: ApproveRequest, db: Session = Depends(get_db)):
    deployment = _get_deployment(db, deployment_id)
    if deployment.state != 'READY_FOR_APPROVAL':
        raise HTTPException(status_code=409, detail='cannot approve from ' + deployment.state)
    service = db.query(Service).filter(Service.id == deployment.service_id).first()
    if service is not None and service.classification in ('unknown', 'sensitive') and not payload.reviewed:
        raise HTTPException(status_code=422, detail='reviewed:true required when classification is ' + service.classification)
    if deployment.access != 'private' and payload.confirm_hostname != deployment.hostname:
        raise HTTPException(status_code=422, detail='confirm_hostname must match hostname for public deployments')
    deployment.state = 'APPROVED'
    db.commit()
    db.refresh(deployment)
    audit.record(db, payload.approved_by, 'deployment.approve', 'deployment', deployment.id, {'hostname': deployment.hostname, 'access': deployment.access})
    return deployment_out(deployment)


@router.post('/deployments/{deployment_id}/apply', response_model=DeploymentOut)
def apply_deployment_endpoint(deployment_id: str, db: Session = Depends(get_db)):
    deployment = _get_deployment(db, deployment_id)
    if deployment.state != 'APPROVED':
        raise HTTPException(status_code=409, detail='cannot apply from ' + deployment.state)
    claimed = db.query(Deployment).filter(Deployment.id == deployment_id, Deployment.state == 'APPROVED').update({Deployment.state: 'APPLYING', Deployment.updated_at: datetime.now(timezone.utc)}, synchronize_session=False)
    if claimed != 1:
        db.rollback()
        current = db.query(Deployment).filter(Deployment.id == deployment_id).first()
        raise HTTPException(status_code=409, detail='cannot apply from ' + (current.state if current is not None else 'unknown'))
    db.commit()
    db.refresh(deployment)
    result = apply_deployment(db, deployment)
    audit.record(db, 'api', 'deployment.apply', 'deployment', deployment.id, {'state': result.state, 'dns': 'on' if get_settings().gatehouse_live_dns else 'skipped (dry run)'})
    return deployment_out(result)


@router.post('/deployments/{deployment_id}/rollback', response_model=DeploymentOut)
def rollback_deployment_endpoint(deployment_id: str, db: Session = Depends(get_db)):
    deployment = _get_deployment(db, deployment_id)
    try:
        result = rollback_deployment(db, deployment)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except RouteNotRemoved as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    audit.record(db, 'api', 'deployment.rollback', 'deployment', deployment.id, {'state': result.state})
    return deployment_out(result)


@router.post('/deployments/{deployment_id}/disable', response_model=DeploymentOut)
def disable_deployment_endpoint(deployment_id: str, db: Session = Depends(get_db)):
    deployment = _get_deployment(db, deployment_id)
    try:
        result = disable_deployment(db, deployment)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except RouteNotRemoved as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    audit.record(db, 'api', 'deployment.disable', 'deployment', deployment.id, {'state': result.state})
    return deployment_out(result)


def _domain_routes(db, zone):
    suffix = '.' + zone.lower()
    return [d for d in db.query(Deployment).filter(Deployment.state == 'ACTIVE').order_by(Deployment.created_at).all() if d.hostname.lower().endswith(suffix)]


@router.get('/domains/{domain_id}/routes', response_model=list[DeploymentOut])
def domain_routes(domain_id: str, db: Session = Depends(get_db)):
    domain = db.query(Domain).filter(Domain.id == domain_id).first()
    if domain is None:
        raise HTTPException(status_code=404, detail='domain not found')
    return [deployment_out(d) for d in _domain_routes(db, domain.zone)]


@router.post('/domains/{domain_id}/switch')
def switch_domain(domain_id: str, payload: DomainSwitchRequest, db: Session = Depends(get_db)):
    """Move every active route from this domain to another, keeping subdomain, service, ingress and access.

    Make-before-break: each new route is validated, approved and applied first; the old one (and the DNS record
    it wrote) is taken down only once the new one is ACTIVE. A route that fails to move stays where it was.
    """
    source = db.query(Domain).filter(Domain.id == domain_id).first()
    target = db.query(Domain).filter(Domain.id == payload.to_domain_id).first()
    if source is None or target is None:
        raise HTTPException(status_code=404, detail='domain not found')
    if source.id == target.id or source.zone.lower() == target.zone.lower():
        raise HTTPException(status_code=422, detail='source and target are the same domain')
    if payload.confirm_zone.strip().lower() != target.zone.lower():
        raise HTTPException(status_code=422, detail='confirm_zone must be the target zone, ' + target.zone)
    moved, failed = [], []
    for old in _domain_routes(db, source.zone):
        subdomain = old.hostname[: -(len(source.zone) + 1)]
        new_hostname = subdomain.lower() + '.' + target.zone.lower()
        entry = {'from': old.hostname, 'to': new_hostname, 'service': old.service_name}
        clash = _claim_hostname(db, new_hostname, payload.approved_by)
        if clash is not None:
            failed.append({**entry, 'error': new_hostname + ' is already ' + clash.state})
            continue
        new = Deployment(service_id=old.service_id, service_name=old.service_name, hostname=new_hostname, ingress=old.ingress, access=old.access, state='DRAFT', errors_json='[]')
        db.add(new)
        db.commit()
        db.refresh(new)
        old_options = db.query(DeploymentOptions).filter(DeploymentOptions.deployment_id == old.id).first()
        if old_options is not None:
            db.add(DeploymentOptions(deployment_id=new.id, host_header=old_options.host_header, skip_tls_verify=old_options.skip_tls_verify, tunnel_id=old_options.tunnel_id))
            db.commit()
        audit.record(db, payload.approved_by, 'deployment.create', 'deployment', new.id, {'hostname': new_hostname, 'switched_from': old.hostname})
        try:
            step = validate_deployment_endpoint(new.id, db)
            if step['state'] != 'READY_FOR_APPROVAL':
                raise HTTPException(status_code=422, detail='; '.join(step['errors']) or step['state'])
            approve_deployment(new.id, ApproveRequest(approved_by=payload.approved_by, reviewed=True, confirm_hostname=new_hostname), db)
            step = apply_deployment_endpoint(new.id, db)
            if step['state'] != 'ACTIVE':
                raise HTTPException(status_code=502, detail='; '.join(step['errors']) or step['state'])
        except HTTPException as exc:
            current = db.query(Deployment).filter(Deployment.id == new.id).first()
            if current is not None and current.state in ('DRAFT', 'VALIDATION_FAILED', 'READY_FOR_APPROVAL', 'APPROVED'):
                transition(current, 'CANCELLED')
                db.commit()
            failed.append({**entry, 'error': str(exc.detail)})
            continue
        try:
            disable_deployment_endpoint(old.id, db)
        except HTTPException as exc:
            failed.append({**entry, 'error': 'moved, but the old route is still up: ' + str(exc.detail), 'new_id': new.id})
            continue
        moved.append({**entry, 'new_id': new.id, 'old_id': old.id})
    result = {'from': source.zone, 'to': target.zone, 'moved': moved, 'failed': failed}
    audit.record(db, payload.approved_by, 'domain.switch', 'domain', source.id, {'to': target.zone, 'moved': len(moved), 'failed': len(failed)})
    return result


@router.post('/deployments/{deployment_id}/cancel', response_model=DeploymentOut)
def cancel_deployment_endpoint(deployment_id: str, db: Session = Depends(get_db)):
    deployment = _get_deployment(db, deployment_id)
    try:
        transition(deployment, 'CANCELLED')
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.commit()
    db.refresh(deployment)
    audit.record(db, 'api', 'deployment.cancel', 'deployment', deployment.id, {'hostname': deployment.hostname})
    return deployment_out(deployment)
