from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
from urllib.parse import quote, urlencode, urlparse

import httpx

from app.config import get_settings

CALLBACK_PATH = '/api/v1/auth/oauth/callback'
FLOW_SECONDS = 600.0
TICKET_SECONDS = 120.0
MAX_PENDING = 200


class OAuthError(Exception):
    pass


class Pending:
    def __init__(self, ttl):
        self._ttl = float(ttl)
        self._items = {}
        self._lock = threading.Lock()

    def _prune(self, now):
        expired = [k for k, (exp, _v) in self._items.items() if exp <= now]
        for k in expired:
            del self._items[k]

    def put(self, key, value):
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            if key in self._items:
                del self._items[key]
            while len(self._items) >= MAX_PENDING:
                oldest = next(iter(self._items))
                del self._items[oldest]
            self._items[key] = (now + self._ttl, value)

    def take(self, key):
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            item = self._items.pop(key, None)
            if item is None:
                return None
            return item[1]


flows = Pending(FLOW_SECONDS)
tickets = Pending(TICKET_SECONDS)


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def redirect_uri():
    return get_settings().gatehouse_public_url.rstrip('/') + CALLBACK_PATH


def safe_url(url):
    try:
        if not isinstance(url, str) or not url:
            return False
        parsed = urlparse(url)
        if not parsed.hostname:
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        if parsed.fragment:
            return False
        if parsed.scheme == 'https':
            return True
        if parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1', '::1'):
            return True
        return False
    except Exception:
        return False


def _client():
    return httpx.Client(timeout=10, follow_redirects=False)


def _json(response):
    if response.status_code != 200:
        raise OAuthError('provider request failed')
    try:
        data = response.json()
    except Exception:
        raise OAuthError('provider request failed') from None
    if not isinstance(data, dict):
        raise OAuthError('provider request failed')
    return data


def _close(client):
    close = getattr(client, 'close', None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _endpoints(provider, client):
    if provider.kind == 'github':
        return {'authorization_endpoint': 'https://github.com/login/oauth/authorize', 'token_endpoint': 'https://github.com/login/oauth/access_token', 'userinfo_endpoint': 'https://api.github.com/user'}
    if provider.kind == 'oidc':
        try:
            url = provider.issuer.rstrip('/') + '/.well-known/openid-configuration'
            response = client.get(url, headers={'Accept': 'application/json'})
            discovery = _json(response)
        except OAuthError:
            raise
        except Exception:
            raise OAuthError('provider request failed') from None
        issuer = discovery.get('issuer')
        if not isinstance(issuer, str) or issuer.rstrip('/') != provider.issuer:
            raise OAuthError('provider issuer mismatch')
        for key in ('authorization_endpoint', 'token_endpoint', 'userinfo_endpoint'):
            value = discovery.get(key)
            if not isinstance(value, str) or not safe_url(value):
                raise OAuthError('provider endpoint invalid')
        return discovery
    raise OAuthError('unknown provider kind')


def authorization_url(provider, browser_key, purpose):
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    nonce = secrets.token_urlsafe(24)
    client = _client()
    try:
        endpoints = _endpoints(provider, client)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('utf-8')).digest()).decode('ascii').rstrip('=')
        query = [('client_id', provider.client_id), ('redirect_uri', redirect_uri()), ('response_type', 'code'), ('state', state), ('code_challenge', challenge), ('code_challenge_method', 'S256')]
        if provider.kind == 'github':
            query.append(('scope', 'read:user'))
        elif provider.kind == 'oidc':
            query.append(('scope', 'openid profile email'))
            query.append(('nonce', nonce))
        base = endpoints['authorization_endpoint']
        sep = '&' if '?' in base else '?'
        url = base + sep + urlencode(query)
    finally:
        _close(client)
    flows.put(state, {'provider_id': provider.id, 'purpose': purpose, 'browser': digest(browser_key), 'verifier': verifier, 'nonce': nonce})
    return url


def identify(provider, client_secret, code, verifier, nonce):
    try:
        client = _client()
        try:
            endpoints = _endpoints(provider, client)
            data = {'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri(), 'code_verifier': verifier}
            auth = None
            if provider.kind == 'oidc':
                methods = endpoints.get('token_endpoint_auth_methods_supported')
                if methods is None or 'client_secret_basic' in methods:
                    auth = (quote(provider.client_id, safe=''), quote(client_secret, safe=''))
                else:
                    data['client_id'] = provider.client_id
                    data['client_secret'] = client_secret
            else:
                data['client_id'] = provider.client_id
                data['client_secret'] = client_secret
            token_response = client.post(endpoints['token_endpoint'], data=data, headers={'Accept': 'application/json'}, auth=auth)
            token_data = _json(token_response)
            access_token = token_data.get('access_token')
            if not isinstance(access_token, str) or not access_token:
                raise OAuthError('provider token invalid')
            user_response = client.get(endpoints['userinfo_endpoint'], headers={'Authorization': 'Bearer ' + access_token, 'Accept': 'application/json', 'User-Agent': 'gatehouse'})
            user = _json(user_response)
            if provider.kind == 'github':
                uid = user.get('id')
                if isinstance(uid, bool) or not isinstance(uid, int):
                    raise OAuthError('provider user invalid')
                login = user.get('login')
                if not isinstance(login, str) or not login:
                    raise OAuthError('provider user invalid')
                return str(uid), login
            sub = user.get('sub')
            if not isinstance(sub, str) or not sub:
                raise OAuthError('provider user invalid')
            id_token = token_data.get('id_token')
            if not isinstance(id_token, str) or not id_token:
                raise OAuthError('provider token invalid')
            parts = id_token.split('.')
            if len(parts) != 3:
                raise OAuthError('provider token invalid')
            raw = parts[1]
            raw += '=' * (-len(raw) % 4)
            payload = json.loads(base64.urlsafe_b64decode(raw.encode('ascii')))
            if not isinstance(payload, dict):
                raise OAuthError('provider token invalid')
            if payload.get('iss') != endpoints.get('issuer'):
                raise OAuthError('provider token invalid')
            aud = payload.get('aud')
            if isinstance(aud, str):
                if aud != provider.client_id:
                    raise OAuthError('provider token invalid')
            elif isinstance(aud, list):
                if provider.client_id not in aud:
                    raise OAuthError('provider token invalid')
            else:
                raise OAuthError('provider token invalid')
            if payload.get('nonce') != nonce:
                raise OAuthError('provider token invalid')
            if payload.get('sub') != sub:
                raise OAuthError('provider token invalid')
            exp = payload.get('exp')
            if not isinstance(exp, (int, float)) or isinstance(exp, bool) or exp <= time.time():
                raise OAuthError('provider token invalid')
            display = None
            for key in ('email', 'preferred_username', 'name'):
                value = user.get(key)
                if isinstance(value, str) and value:
                    display = value
                    break
            if display is None:
                display = sub
            return sub, display[:200]
        finally:
            _close(client)
    except OAuthError:
        raise
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
        raise OAuthError('provider request failed') from None
