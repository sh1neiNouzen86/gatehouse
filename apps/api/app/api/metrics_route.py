from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.metrics import render

router = APIRouter()


def _check_metrics_token(authorization):
    settings = get_settings()
    expected = settings.gatehouse_metrics_token or settings.gatehouse_api_token
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(status_code=401, detail='missing bearer token')
    token = authorization[7:].strip()
    if not expected or not hmac.compare_digest(token.encode('utf-8'), expected.encode('utf-8')):
        raise HTTPException(status_code=401, detail='invalid token')


@router.get('/metrics')
def get_metrics(authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    _check_metrics_token(authorization)
    text = render(db)
    return PlainTextResponse(text, media_type='text/plain; version=0.0.4; charset=utf-8')
