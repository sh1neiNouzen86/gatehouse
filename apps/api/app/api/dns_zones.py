from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app import audit
from app.config import get_settings
from app.db import get_db
from app.dns_ops import CredentialUnreadable, list_provider_zones
from app.models import DnsConnection
from gatehouse_dns.base import ProviderError

router = APIRouter()


@router.get('/dns-connections/{conn_id}/zones')
async def list_dns_connection_zones(conn_id: str, read_only: bool = Query(default=False), db: Session = Depends(get_db)):
    conn = db.query(DnsConnection).filter(DnsConnection.id == conn_id).first()
    if conn is None:
        raise HTTPException(status_code=404, detail='dns connection not found')
    if not get_settings().gatehouse_live_dns and not read_only:
        return JSONResponse(status_code=409, content={'error': {'code': 'live_dns_disabled', 'message': 'set GATEHOUSE_LIVE_DNS=1 to contact the DNS provider'}})
    try:
        zones = await list_provider_zones(conn)
    except ProviderError:
        return JSONResponse(status_code=502, content={'error': {'code': 'provider_error', 'message': 'the DNS provider request failed'}})
    except CredentialUnreadable:
        return JSONResponse(status_code=409, content={'error': {'code': 'credential_unreadable', 'message': 'the stored credential cannot be read; add the connection again'}})
    audit.record(db, 'api', 'dns_connection.list_zones', 'dns_connection', conn.id, {'count': len(zones)})
    return zones
