from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import audit
from app.basic_auth import set_credentials, status
from app.db import get_db
from app.publish_k8s import PublishError

router = APIRouter()


class PublicAuthBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=12, max_length=200)


@router.get('/public-auth')
def get_public_auth():
    return status()


@router.put('/public-auth')
def set_public_auth(payload: PublicAuthBody, db: Session = Depends(get_db)):
    try:
        result = set_credentials(payload.username, payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except PublishError:
        return JSONResponse(status_code=502, content={'error': {'code': 'cluster_write_failed', 'message': 'could not store the sign-in in the cluster'}})
    audit.record(db, 'api', 'public_auth.set', 'public_auth', result['username'], {'username': result['username']})
    return result
