from __future__ import annotations

import re
import secrets
from typing import Literal
from urllib.parse import urlparse, urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import accounts, audit, dns_provider_oauth, oauth
from app.config import get_settings
from app.db import get_db
from app.models import OAuthIdentity, OAuthProvider, UiSession
from app.security import Principal, decrypt_credential, encrypt_credential, principal_from, require_user

router = APIRouter()
private = APIRouter()

_BROWSER_KEY_RE = re.compile(r'[A-Za-z0-9_-]{32,128}')


class LoginBody(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=200)


class OAuthStartBody(BaseModel):
    browser_key: str = Field(min_length=32, max_length=128)
    purpose: Literal['login', 'link'] = 'login'


class OAuthFinishBody(BaseModel):
    ticket: str = Field(max_length=128)
    browser_key: str = Field(min_length=32, max_length=128)


class AccountBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=12, max_length=200)
    current_password: str = Field(default='', max_length=200)


class ProviderBody(BaseModel):
    kind: Literal['github', 'oidc']
    label: str = Field(min_length=1, max_length=60)
    issuer: str = Field(default='', max_length=300)
    client_id: str = Field(min_length=1, max_length=256)
    client_secret: str = Field(min_length=1, max_length=1024)


def _check_browser_key(browser_key):
    if not _BROWSER_KEY_RE.fullmatch(browser_key):
        raise HTTPException(status_code=422, detail='invalid browser_key')


def _unauthorized(authorization):
    if not authorization:
        raise HTTPException(status_code=401, detail='missing bearer token')
    raise HTTPException(status_code=401, detail='invalid token')


@router.get('/auth/state')
def get_state(db: Session = Depends(get_db)):
    provider_ids = {row[0] for row in db.query(OAuthIdentity.provider_id).distinct().all()}
    providers = []
    if provider_ids:
        providers = db.query(OAuthProvider).filter(OAuthProvider.id.in_(provider_ids)).all()
    return {'account': accounts.owner(db) is not None, 'providers': [{'id': p.id, 'kind': p.kind, 'label': p.label} for p in providers], 'redirect_uri': oauth.redirect_uri()}


@router.post('/auth/login')
def login(payload: LoginBody, db: Session = Depends(get_db)):
    try:
        accounts.reserve_guess()
    except accounts.TooManyGuesses:
        raise HTTPException(status_code=429, detail='too many attempts; wait 15 minutes or use the API token') from None
    account = accounts.owner(db)
    if not accounts.password_matches(account, payload.username, payload.password):
        audit.record(db, payload.username, 'auth.login_failed', 'auth', payload.username, {'username': payload.username})
        raise HTTPException(status_code=401, detail='wrong username or password')
    accounts.clear_guesses()
    token, expires_at = accounts.open_session(db, 'password')
    audit.record(db, payload.username, 'auth.login', 'auth', payload.username, {'username': payload.username})
    return {'token': token, 'expires_at': expires_at}


@router.post('/auth/oauth/{provider_id}/start')
def oauth_start(provider_id: str, payload: OAuthStartBody, authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    _check_browser_key(payload.browser_key)
    provider = db.query(OAuthProvider).filter(OAuthProvider.id == provider_id).first()
    if provider is None:
        raise HTTPException(status_code=404, detail='unknown provider')
    if payload.purpose == 'link':
        if principal_from(authorization, db) is None:
            _unauthorized(authorization)
    if payload.purpose == 'login':
        identity = db.query(OAuthIdentity).filter(OAuthIdentity.provider_id == provider.id).first()
        if identity is None:
            raise HTTPException(status_code=409, detail='no linked account for this provider')
    try:
        url = oauth.authorization_url(provider, payload.browser_key, payload.purpose)
    except oauth.OAuthError:
        raise HTTPException(status_code=502, detail='the provider could not be reached') from None
    return {'url': url}


@router.get('/auth/oauth/callback')
def oauth_callback(state: str | None = Query(default=None, max_length=2048), code: str | None = Query(default=None, max_length=2048), error: str | None = Query(default=None, max_length=2048), db: Session = Depends(get_db)):
    headers = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'}
    base = urlsplit(get_settings().gatehouse_public_url).path.rstrip('/') + '/'
    flow = oauth.flows.take(state) if state else None
    if flow is None:
        return RedirectResponse(url=base + '#oauth_error=expired', status_code=303, headers=headers)
    provider = db.query(OAuthProvider).filter(OAuthProvider.id == flow['provider_id']).first()
    if provider is None:
        return RedirectResponse(url=base + '#oauth_error=expired', status_code=303, headers=headers)
    if error or not code:
        return RedirectResponse(url=base + '#oauth_error=refused', status_code=303, headers=headers)
    try:
        secret = decrypt_credential(provider.client_secret_encrypted)
        subject, display = oauth.identify(provider, secret, code, flow['verifier'], flow['nonce'])
    except oauth.OAuthError:
        return RedirectResponse(url=base + '#oauth_error=provider', status_code=303, headers=headers)
    except Exception:
        return RedirectResponse(url=base + '#oauth_error=provider', status_code=303, headers=headers)
    ticket = secrets.token_urlsafe(32)
    oauth.tickets.put(oauth.digest(ticket), {'provider_id': provider.id, 'purpose': flow['purpose'], 'browser': flow['browser'], 'subject': subject, 'display': display})
    return RedirectResponse(url=base + '#oauth=' + ticket, status_code=303, headers=headers)


@router.get('/auth/oauth/callback/{provider}')
def dns_oauth_callback(provider: str, state: str | None = Query(default=None, max_length=2048), code: str | None = Query(default=None, max_length=2048), error: str | None = Query(default=None, max_length=2048)):
    headers = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'}
    base = urlsplit(get_settings().gatehouse_public_url).path.rstrip('/') + '/dns'
    if error:
        return RedirectResponse(url=base + '#dns_oauth_error=refused', status_code=303, headers=headers)
    if not state or not code:
        return RedirectResponse(url=base + '#dns_oauth_error=expired', status_code=303, headers=headers)
    try:
        ticket = dns_provider_oauth.callback(state, code, provider=provider)
    except dns_provider_oauth.DnsOAuthError as exc:
        message = str(exc)
        error_code = 'expired' if 'expired' in message or 'already used' in message or 'state' in message or 'mismatch' in message else 'provider'
        return RedirectResponse(url=base + '#dns_oauth_error=' + error_code, status_code=303, headers=headers)
    except Exception:
        return RedirectResponse(url=base + '#dns_oauth_error=provider', status_code=303, headers=headers)
    return RedirectResponse(url=base + '#dns_oauth=' + ticket, status_code=303, headers=headers)


@router.post('/auth/oauth/finish')
def oauth_finish(payload: OAuthFinishBody, authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    _check_browser_key(payload.browser_key)
    found = oauth.tickets.take(oauth.digest(payload.ticket))
    if found is None:
        raise HTTPException(status_code=401, detail='that sign-in expired or was started elsewhere')
    if not secrets.compare_digest(found['browser'], oauth.digest(payload.browser_key)):
        raise HTTPException(status_code=401, detail='that sign-in expired or was started elsewhere')
    provider = db.query(OAuthProvider).filter(OAuthProvider.id == found['provider_id']).first()
    if provider is None:
        raise HTTPException(status_code=401, detail='that sign-in expired or was started elsewhere')
    if found['purpose'] == 'link':
        principal = principal_from(authorization, db)
        if principal is None:
            _unauthorized(authorization)
        identity = db.query(OAuthIdentity).filter(OAuthIdentity.provider_id == provider.id, OAuthIdentity.subject == found['subject']).first()
        if identity is None:
            identity = OAuthIdentity(provider_id=provider.id, subject=found['subject'], display=found['display'])
            db.add(identity)
        else:
            identity.display = found['display']
        db.commit()
        audit.record(db, 'owner', 'auth.identity_linked', 'oauth_identity', identity.id, {'provider_id': provider.id, 'display': found['display']})
        return {'linked': found['display']}
    identity = db.query(OAuthIdentity).filter(OAuthIdentity.provider_id == provider.id, OAuthIdentity.subject == found['subject']).first()
    if identity is None:
        audit.record(db, 'oauth', 'auth.login_failed', 'oauth_identity', found['subject'], {'provider_id': provider.id})
        raise HTTPException(status_code=403, detail='that account is not linked to this Gatehouse; sign in another way and link it in Settings')
    token, expires_at = accounts.open_session(db, 'oauth', identity.id)
    audit.record(db, identity.display, 'auth.login', 'auth', identity.id, {'provider_id': provider.id, 'identity_id': identity.id})
    return {'token': token, 'expires_at': expires_at}


@private.get('/auth/me')
def get_me(who: Principal = Depends(require_user), db: Session = Depends(get_db)):
    account = accounts.owner(db)
    providers = db.query(OAuthProvider).all()
    identities = db.query(OAuthIdentity).all()
    return {'via': who.via, 'username': account.username if account else None, 'providers': [{'id': p.id, 'kind': p.kind, 'label': p.label, 'issuer': p.issuer, 'client_id': p.client_id} for p in providers], 'identities': [{'id': i.id, 'provider_id': i.provider_id, 'display': i.display} for i in identities], 'redirect_uri': oauth.redirect_uri()}


@private.post('/auth/account')
def save_account(payload: AccountBody, who: Principal = Depends(require_user), db: Session = Depends(get_db)):
    account = accounts.owner(db)
    if who.via != 'api_token' and account is not None:
        try:
            accounts.reserve_guess()
        except accounts.TooManyGuesses:
            raise HTTPException(status_code=429, detail='too many attempts; wait 15 minutes or use the API token') from None
        if not accounts.password_matches(account, account.username, payload.current_password):
            raise HTTPException(status_code=403, detail='the current password is wrong')
        accounts.clear_guesses()
    try:
        username = accounts.set_owner(db, payload.username, payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    accounts.end_sessions(db, keep=who.session)
    audit.record(db, username, 'auth.account_saved', 'auth', username, {'username': username})
    return {'username': username}


@private.post('/auth/logout')
def logout(who: Principal = Depends(require_user), db: Session = Depends(get_db)):
    signed_out = bool(who.session)
    if who.session:
        db.query(UiSession).filter(UiSession.token_hash == who.session).delete(synchronize_session=False)
        db.commit()
    audit.record(db, who.via, 'auth.logout', 'auth', who.session, {'via': who.via})
    return {'signed_out': signed_out}


@private.post('/auth/providers', status_code=201)
def create_provider(payload: ProviderBody, who: Principal = Depends(require_user), db: Session = Depends(get_db)):
    label = payload.label.strip()
    issuer = payload.issuer.strip()
    client_id = payload.client_id.strip()
    client_secret = payload.client_secret.strip()
    if not label or not client_id or not client_secret:
        raise HTTPException(status_code=422, detail='label, client_id and client_secret are required')
    if db.query(OAuthProvider).count() >= 10:
        raise HTTPException(status_code=409, detail='too many providers')
    if payload.kind == 'oidc':
        issuer = issuer.rstrip('/')
        parsed = urlparse(issuer)
        if not oauth.safe_url(issuer) or parsed.query:
            raise HTTPException(status_code=422, detail='the issuer must be an https address')
    else:
        issuer = ''
    provider = OAuthProvider(kind=payload.kind, label=label, issuer=issuer, client_id=client_id, client_secret_encrypted=encrypt_credential(client_secret))
    db.add(provider)
    db.commit()
    db.refresh(provider)
    audit.record(db, who.via, 'auth.provider_added', 'oauth_provider', provider.id, {'kind': payload.kind, 'label': label})
    return {'id': provider.id, 'kind': provider.kind, 'label': provider.label, 'issuer': provider.issuer, 'client_id': provider.client_id}


@private.delete('/auth/providers/{provider_id}')
def delete_provider(provider_id: str, who: Principal = Depends(require_user), db: Session = Depends(get_db)):
    provider = db.query(OAuthProvider).filter(OAuthProvider.id == provider_id).first()
    if provider is None:
        raise HTTPException(status_code=404, detail='unknown provider')
    identity_ids = [row.id for row in db.query(OAuthIdentity).filter(OAuthIdentity.provider_id == provider.id).all()]
    accounts.end_sessions(db, identity_ids=identity_ids)
    audit.record(db, who.via, 'auth.provider_deleted', 'oauth_provider', provider.id, {'kind': provider.kind, 'label': provider.label})
    db.query(OAuthIdentity).filter(OAuthIdentity.provider_id == provider.id).delete(synchronize_session=False)
    db.delete(provider)
    db.commit()
    return {'deleted': True}


@private.delete('/auth/identities/{identity_id}')
def delete_identity(identity_id: str, who: Principal = Depends(require_user), db: Session = Depends(get_db)):
    identity = db.query(OAuthIdentity).filter(OAuthIdentity.id == identity_id).first()
    if identity is None:
        raise HTTPException(status_code=404, detail='unknown identity')
    accounts.end_sessions(db, identity_ids=[identity_id])
    audit.record(db, who.via, 'auth.identity_deleted', 'oauth_identity', identity.id, {'provider_id': identity.provider_id})
    db.delete(identity)
    db.commit()
    return {'deleted': True}
