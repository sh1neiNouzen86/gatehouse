from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Deployment, DnsConnection, Node, Service
from app.schemas import OverviewOut

router = APIRouter()


@router.get('/overview', response_model=OverviewOut)
def get_overview(db: Session = Depends(get_db)):
    return {
        'nodes': db.query(Node).filter(Node.archived == False).count(),
        'services': db.query(Service).filter(Service.archived == False).count(),
        'private_services': db.query(Service).filter(Service.archived == False, Service.exposure == 'private').count(),
        'public_services': db.query(Service).filter(Service.archived == False, Service.exposure == 'public').count(),
        'deployments_active': db.query(Deployment).filter(Deployment.state == 'ACTIVE').count(),
        'dns_connections': db.query(DnsConnection).count(),
        'pending_approval': db.query(Deployment).filter(Deployment.state == 'READY_FOR_APPROVAL').count(),
    }
