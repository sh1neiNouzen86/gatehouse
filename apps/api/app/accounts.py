from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone

import bcrypt

from app.basic_auth import hash_credentials
from app.config import get_settings
from app.models import OwnerAccount, UiSession

SESSION_PREFIX = 'ghs_'
MAX_SESSIONS = 50
GUESS_LIMIT = 10
GUESS_WINDOW = 900.0


class TooManyGuesses(Exception):
    pass


_guesses = deque()
_guess_lock = threading.Lock()


def reserve_guess():
    with _guess_lock:
        now = time.monotonic()
        while _guesses and _guesses[0] <= now - GUESS_WINDOW:
            _guesses.popleft()
        if len(_guesses) >= GUESS_LIMIT:
            raise TooManyGuesses('too many attempts')
        _guesses.append(now)


def clear_guesses():
    with _guess_lock:
        _guesses.clear()


def owner(db):
    return db.query(OwnerAccount).filter(OwnerAccount.id == 1).first()


def set_owner(db, username, password):
    hashed = hash_credentials(username, password)
    account = owner(db)
    if account is None:
        account = OwnerAccount(id=1, username=username, password_hash=hashed, updated_at=now())
        db.add(account)
    else:
        account.username = username
        account.password_hash = hashed
        account.updated_at = now()
    db.commit()
    return username


_dummy_hash = []


def _dummy_check():
    # One bcrypt check, the same cost as a real one, so a wrong username takes as long as a wrong password.
    if not _dummy_hash:
        _dummy_hash.append(bcrypt.hashpw(b'gatehouse-dummy', bcrypt.gensalt(rounds=12)))
    bcrypt.checkpw(b'not-the-password', _dummy_hash[0])


def password_matches(account, username, password):
    if account is None:
        _dummy_check()
        return False
    if not isinstance(username, str) or not isinstance(password, str):
        _dummy_check()
        return False
    if not secrets.compare_digest(username.encode('utf-8'), account.username.encode('utf-8')):
        _dummy_check()
        return False
    encoded = password.encode('utf-8')
    if len(encoded) > 72:
        _dummy_check()
        return False
    try:
        return bcrypt.checkpw(encoded, account.password_hash.encode('ascii'))
    except Exception:
        return False


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def digest(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def open_session(db, method, identity_id=''):
    current = now()
    db.query(UiSession).filter(UiSession.expires_at <= current).delete(synchronize_session=False)
    while db.query(UiSession).count() >= MAX_SESSIONS:
        oldest = db.query(UiSession).order_by(UiSession.created_at.asc()).first()
        if oldest is None:
            break
        db.delete(oldest)
        db.flush()
    token = SESSION_PREFIX + secrets.token_urlsafe(32)
    expires_at = current + timedelta(hours=get_settings().gatehouse_session_hours)
    row = UiSession(token_hash=digest(token), method=method, identity_id=identity_id, created_at=current, expires_at=expires_at)
    db.add(row)
    db.commit()
    return token, expires_at


def find_session(db, token):
    if not isinstance(token, str) or not token.startswith(SESSION_PREFIX):
        return None
    row = db.query(UiSession).filter(UiSession.token_hash == digest(token)).first()
    if row is None:
        return None
    if row.expires_at <= now():
        return None
    return row


def end_sessions(db, keep='', identity_ids=None):
    if identity_ids is None:
        query = db.query(UiSession)
        if keep:
            query = query.filter(UiSession.token_hash != keep)
        query.delete(synchronize_session=False)
    else:
        if identity_ids:
            db.query(UiSession).filter(UiSession.identity_id.in_(list(identity_ids))).delete(synchronize_session=False)
    db.commit()
