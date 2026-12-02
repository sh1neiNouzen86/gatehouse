from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import audit
from app.config import get_settings
from app.db import get_db
from app.deploy import RouteNotRemoved, apply_deployment, build_preview, deployment_out, disable_all_public, disable_deployment, rollback_deployment, transition, validate_deployment
from app.models import Deployment, Domain, Service
from app.schemas import ApproveRequest, DeploymentCreate, DeploymentOut, PreviewOut

router = APIRouter()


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
