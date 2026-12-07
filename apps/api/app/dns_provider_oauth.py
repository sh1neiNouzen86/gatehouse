'''
DNS provider OAuth: Cloudflare and DigitalOcean, authorization code with PKCE.

Fixed endpoints only, no discovery. Public clients need no secret: when no
client_secret is supplied the client_id is sent in the token body and no HTTP
Basic auth is used. When a secret is supplied it is sent only as HTTP Basic
auth on the token request, never in the body, never in a URL, and never logged.

Scopes are never invented here: a scope is sent only when the caller supplies
it, for authorization, token refresh, and DigitalOcean registration alike.

DigitalOcean dynamic registration is public-client only and never returns a
client secret. Its registration token and client URI are management
credentials, so both are kept only encrypted, carried through the flow and
ticket into the saved envelope. A confidential client secret supplied at
start is likewise kept only encrypted in the envelope, so a later refresh
can still use HTTP Basic auth without the caller resupplying it.

Flow, mirroring app.oauth: start stores a bounded single-use state with the
PKCE verifier and the authenticated browser binding; callback takes the state
once, exchanges the code, and stores a bounded single-use ticket holding the
server-side token envelope; finish takes the ticket once and only for the
browser that started the flow. Tokens live only in the encrypted envelope.

Callback path: /api/v1/auth/oauth/callback/provider, with the provider as the
final segment, for example /api/v1/auth/oauth/callback/cloudflare.
'''

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import threading
import time
from urllib.parse import urlencode, urlparse

import httpx

from app.config import get_settings
from app.security import Principal, decrypt_credential, encrypt_credential

logger = logging.getLogger(__name__)

CALLBACK_PATH = '/api/v1/auth/oauth/callback/provider'
CALLBACK_TEMPLATE = '/api/v1/auth/oauth/callback/{provider}'
FLOW_SECONDS = 600.0
TICKET_SECONDS = 120.0
MAX_PENDING = 200
DEFAULT_EXPIRES_IN = 3600

CLOUDFLARE_ENDPOINTS = {
    'authorization_endpoint': 'https://dash.cloudflare.com/oauth2/auth',
    'token_endpoint': 'https://dash.cloudflare.com/oauth2/token',
    'userinfo_endpoint': 'https://dash.cloudflare.com/oauth2/userinfo',
    'revocation_endpoint': 'https://dash.cloudflare.com/oauth2/revoke',
}

DIGITALOCEAN_ENDPOINTS = {
    'authorization_endpoint': 'https://cloud.digitalocean.com/v1/oauth/authorize',
    'token_endpoint': 'https://cloud.digitalocean.com/v1/oauth/token',
    'registration_endpoint': 'https://cloud.digitalocean.com/v1/oauth/register',
    'userinfo_endpoint': 'https://api.digitalocean.com/v2/account',
}

ENDPOINTS = {
    'cloudflare': CLOUDFLARE_ENDPOINTS,
    'digitalocean': DIGITALOCEAN_ENDPOINTS,
}

_PROVIDER_ALIASES = {
    'cf': 'cloudflare',
    'do': 'digitalocean',
    'digital_ocean': 'digitalocean',
    'digital-ocean': 'digitalocean',
}

__all__ = [
    'CALLBACK_PATH',
    'CALLBACK_TEMPLATE',
    'CLOUDFLARE_ENDPOINTS',
    'DIGITALOCEAN_ENDPOINTS',
    'ENDPOINTS',
    'FLOW_SECONDS',
    'TICKET_SECONDS',
    'MAX_PENDING',
    'DnsOAuthError',
    'OAuthError',
    'Pending',
    'flows',
    'tickets',
    'digest',
    'redirect_uri',
    'callback_uri',
    'endpoints',
    'authorization_url',
    'start',
    'begin',
    'callback',
    'handle_callback',
    'finish',
    'redeem_ticket',
    'exchange_code',
    'make_envelope',
    'decrypt_envelope',
    'envelope_expired',
    'refresh',
    'refresh_envelope',
    'register_client',
    'register_digitalocean_client',
    'start_for_client',
    'register_profile',
]


class DnsOAuthError(Exception):
    pass


OAuthError = DnsOAuthError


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


def _normalize_provider(provider):
    if not isinstance(provider, str) or not provider.strip():
        raise DnsOAuthError('unknown dns provider')
    name = provider.strip().lower()
    name = _PROVIDER_ALIASES.get(name, name)
    if name not in ENDPOINTS:
        raise DnsOAuthError('unknown dns provider')
    return name


def _principal_digest(principal):
    if principal is None:
        return ''
    if isinstance(principal, str):
        return digest(principal)
    via = getattr(principal, 'via', None)
    session = getattr(principal, 'session', None)
    if isinstance(via, str):
        return digest(via + chr(0) + (session if isinstance(session, str) else ''))
    if isinstance(principal, dict):
        return digest(str(principal.get('via', '')) + chr(0) + str(principal.get('session', '')))
    return digest(str(principal))


_BROWSER_KEY_RE = re.compile(r'[A-Za-z0-9_-]{32,128}')


def _validate_browser_key(browser_key):
    if not isinstance(browser_key, str) or not _BROWSER_KEY_RE.fullmatch(browser_key):
        raise DnsOAuthError('invalid browser_key')
    return browser_key


def _binding(principal=None, browser_key=None):
    if principal is None:
        raise DnsOAuthError('authenticated browser binding required')
    principal_value = _principal_digest(principal)
    if not principal_value:
        raise DnsOAuthError('authenticated browser binding required')
    _validate_browser_key(browser_key)
    return digest(principal_value + chr(0) + digest(browser_key))


def _check_binding(expected, principal=None, browser_key=None):
    if principal is None or not browser_key:
        raise DnsOAuthError('authenticated browser binding required')
    actual = _binding(principal=principal, browser_key=browser_key)
    if not expected or not secrets.compare_digest(actual, expected):
        raise DnsOAuthError('browser binding mismatch')


def redirect_uri(provider):
    name = _normalize_provider(provider)
    return get_settings().gatehouse_public_url.rstrip('/') + '/api/v1/auth/oauth/callback/' + name


callback_uri = redirect_uri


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


def _client(transport=None):
    if transport is not None:
        return httpx.Client(timeout=10, follow_redirects=False, transport=transport)
    return httpx.Client(timeout=10, follow_redirects=False)


def _close(client):
    close = getattr(client, 'close', None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _json(response, allowed=(200,)):
    if response.status_code not in allowed:
        raise DnsOAuthError('provider request failed')
    try:
        data = response.json()
    except Exception:
        raise DnsOAuthError('provider request failed') from None
    if not isinstance(data, dict):
        raise DnsOAuthError('provider request failed')
    return data


def endpoints(provider):
    name = _normalize_provider(provider)
    return dict(ENDPOINTS[name])


def _scopes(scopes):
    if scopes is None:
        return None
    if isinstance(scopes, str):
        value = scopes.strip()
        return value if value else None
    if isinstance(scopes, (list, tuple)):
        parts = [str(item).strip() for item in scopes if isinstance(item, str) and str(item).strip()]
        return ' '.join(parts) if parts else None
    raise DnsOAuthError('invalid scopes')


def _scopes_list(scopes):
    value = _scopes(scopes)
    return value.split(' ') if value else []


def _challenge(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('utf-8')).digest()).decode('ascii').rstrip('=')


def _validate_client_id(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise DnsOAuthError('client_id required')
    return client_id.strip()


def _normalize_label(label):
    if label is None:
        return ''
    if not isinstance(label, str):
        raise DnsOAuthError('invalid label')
    return label.strip()[:100]


def authorization_url(provider, client_id=None, principal=None, browser_key=None, scopes=None, purpose='dns', client_secret=None, label=None, transport=None, oauth_client_id=None, client_secret_encrypted=None):
    name = _normalize_provider(provider)
    registration = register_client(name, 'Gatehouse', [redirect_uri(name)], scopes=scopes, transport=transport) if name == 'digitalocean' and not (isinstance(client_id, str) and client_id.strip()) else None
    cid = registration['client_id'] if registration else _validate_client_id(client_id)
    binding = _binding(principal=principal, browser_key=browser_key)
    if purpose is not None and (not isinstance(purpose, str) or not purpose.strip()):
        raise DnsOAuthError('invalid purpose')
    scope_value = _scopes(scopes)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = _challenge(verifier)
    query = [('client_id', cid), ('redirect_uri', redirect_uri(name)), ('response_type', 'code'), ('state', state), ('code_challenge', challenge), ('code_challenge_method', 'S256')]
    if scope_value:
        query.append(('scope', scope_value))
    base = ENDPOINTS[name]['authorization_endpoint']
    sep = '&' if '?' in base else '?'
    url = base + sep + urlencode(query)
    registration_secret_encrypted = registration.get('client_secret_encrypted') if isinstance(registration, dict) else None
    flow_secret_encrypted = registration_secret_encrypted or client_secret_encrypted or _encrypted_client_secret(client_secret)
    flows.put(state, {'provider': name, 'client_id': cid, 'client_secret_encrypted': flow_secret_encrypted, 'oauth_client_id': oauth_client_id, 'purpose': purpose or 'dns', 'principal': _principal_digest(principal), 'browser': digest(browser_key), 'binding': binding, 'verifier': verifier, 'scopes': _scopes_list(scopes), 'label': _normalize_label(label), 'registration': registration})
    logger.info('dns oauth flow started provider=%s purpose=%s', name, purpose or 'dns')
    return url


def start(provider, client_id=None, principal=None, browser_key=None, scopes=None, purpose='dns', client_secret=None, label=None, transport=None):
    return authorization_url(provider, client_id, principal=principal, browser_key=browser_key, scopes=scopes, purpose=purpose, client_secret=client_secret, label=label, transport=transport)


begin = start


def start_for_client(client, principal, browser_key, label=None, transport=None):
    scopes = client.scopes.split() if isinstance(client.scopes, str) and client.scopes.strip() else []
    return authorization_url(client.provider, client_id=client.client_id, principal=principal, browser_key=browser_key, scopes=scopes, client_secret=None, client_secret_encrypted=client.client_secret_encrypted or None, oauth_client_id=client.id, label=label, transport=transport)


def _plain_client_secret(client_secret):
    if not client_secret:
        return None
    try:
        return decrypt_credential(client_secret)
    except Exception:
        return client_secret


def _encrypted_client_secret(client_secret):
    if not client_secret:
        return None
    try:
        decrypt_credential(client_secret)
        return client_secret
    except Exception:
        return encrypt_credential(client_secret)


def _sanitize_registration(registration):
    if not isinstance(registration, dict):
        return registration
    clean = dict(registration)
    secret = clean.pop('client_secret', None)
    if secret:
        clean['client_secret_encrypted'] = clean.get('client_secret_encrypted') or _encrypted_client_secret(secret)
    token = clean.pop('registration_access_token', None)
    if token:
        clean['registration_access_token_encrypted'] = clean.get('registration_access_token_encrypted') or _encrypted_client_secret(token)
    uri = clean.pop('registration_client_uri', None)
    if uri:
        clean['registration_client_uri_encrypted'] = clean.get('registration_client_uri_encrypted') or _encrypted_client_secret(uri)
    return clean


def _token_post(client, provider_name, data, client_id, client_secret):
    auth = None
    body = dict(data)
    secret = _plain_client_secret(client_secret)
    if secret:
        auth = (client_id, secret)
    else:
        body['client_id'] = client_id
    endpoint = ENDPOINTS[provider_name]['token_endpoint']
    response = client.post(endpoint, data=body, headers={'Accept': 'application/json'}, auth=auth)
    return _json(response)


def _expires_in(token_data):
    value = token_data.get('expires_in')
    if isinstance(value, bool):
        return DEFAULT_EXPIRES_IN
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, float) and value > 0:
        return int(value)
    return DEFAULT_EXPIRES_IN


def make_envelope(token_data, provider=None, client_id=None, registration=None, client_secret=None, client_secret_encrypted=None):
    if not isinstance(token_data, dict):
        raise DnsOAuthError('provider token invalid')
    access_token = token_data.get('access_token')
    if not isinstance(access_token, str) or not access_token:
        raise DnsOAuthError('provider token invalid')
    refresh_token = token_data.get('refresh_token')
    if refresh_token is not None and (not isinstance(refresh_token, str) or not refresh_token):
        raise DnsOAuthError('provider token invalid')
    token_type = token_data.get('token_type')
    if token_type is not None and not isinstance(token_type, str):
        raise DnsOAuthError('provider token invalid')
    scope = token_data.get('scope')
    if scope is not None and not isinstance(scope, str):
        raise DnsOAuthError('provider token invalid')
    name = _normalize_provider(provider) if provider else None
    expires_at = int(time.time()) + _expires_in(token_data)
    envelope = {
        'provider': name,
        'client_id': client_id,
        'token_type': token_type or 'Bearer',
        'scope': scope,
        'expires_at': expires_at,
        'access_token_encrypted': encrypt_credential(access_token),
        'refresh_token_encrypted': encrypt_credential(refresh_token) if refresh_token else None,
    }
    clean_registration = _sanitize_registration(registration)
    secret_encrypted = client_secret_encrypted
    if not secret_encrypted and client_secret:
        secret_encrypted = _encrypted_client_secret(client_secret)
    if not secret_encrypted and isinstance(clean_registration, dict):
        secret_encrypted = clean_registration.get('client_secret_encrypted')
    if secret_encrypted:
        envelope['client_secret_encrypted'] = secret_encrypted
    if isinstance(clean_registration, dict):
        envelope['registration'] = clean_registration
    return envelope


def decrypt_envelope(envelope):
    if not isinstance(envelope, dict):
        raise DnsOAuthError('invalid token envelope')
    try:
        access_encrypted = envelope.get('access_token_encrypted')
        if not isinstance(access_encrypted, str) or not access_encrypted:
            raise DnsOAuthError('invalid token envelope')
        access_token = decrypt_credential(access_encrypted)
        refresh_encrypted = envelope.get('refresh_token_encrypted')
        refresh_token = decrypt_credential(refresh_encrypted) if isinstance(refresh_encrypted, str) and refresh_encrypted else None
    except DnsOAuthError:
        raise
    except Exception:
        raise DnsOAuthError('invalid token envelope') from None
    return {'provider': envelope.get('provider'), 'client_id': envelope.get('client_id'), 'token_type': envelope.get('token_type') or 'Bearer', 'scope': envelope.get('scope'), 'expires_at': envelope.get('expires_at'), 'access_token': access_token, 'refresh_token': refresh_token}


def envelope_expired(envelope, leeway=60):
    expires_at = envelope.get('expires_at') if isinstance(envelope, dict) else None
    if not isinstance(expires_at, (int, float)) or isinstance(expires_at, bool):
        return True
    return time.time() >= float(expires_at) - float(leeway)


def _exchange_code(provider, client_id, client_secret, code, verifier, transport=None, registration=None):
    name = _normalize_provider(provider)
    cid = _validate_client_id(client_id)
    if not isinstance(code, str) or not code:
        raise DnsOAuthError('authorization code required')
    if not isinstance(verifier, str) or not verifier:
        raise DnsOAuthError('code verifier required')
    client = _client(transport)
    try:
        data = {'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri(name), 'code_verifier': verifier}
        token_data = _token_post(client, name, data, cid, client_secret)
        return make_envelope(token_data, name, client_id=cid, registration=registration, client_secret=client_secret)
    except DnsOAuthError:
        raise
    except httpx.HTTPError:
        raise DnsOAuthError('provider request failed') from None
    finally:
        _close(client)


def exchange_code(provider, client_id, code, verifier, client_secret=None, transport=None, registration=None):
    return _exchange_code(provider, client_id, client_secret, code, verifier, transport=transport, registration=registration)


def callback(state, code, provider=None, client_id=None, client_secret=None, transport=None):
    if not isinstance(state, str) or not state:
        raise DnsOAuthError('oauth state required')
    if not isinstance(code, str) or not code:
        raise DnsOAuthError('authorization code required')
    flow = flows.take(state)
    if flow is None:
        raise DnsOAuthError('oauth state expired or already used')
    name = _normalize_provider(provider) if provider else flow.get('provider')
    if name != flow.get('provider'):
        raise DnsOAuthError('oauth provider mismatch')
    cid = client_id or flow.get('client_id')
    if client_secret is not None:
        secret = _plain_client_secret(client_secret)
    elif flow.get('client_secret_encrypted'):
        secret = _plain_client_secret(flow.get('client_secret_encrypted'))
    elif isinstance(flow.get('registration'), dict) and flow.get('registration').get('client_secret_encrypted'):
        secret = _plain_client_secret(flow.get('registration').get('client_secret_encrypted'))
    else:
        secret = _plain_client_secret(flow.get('client_secret'))
    envelope = _exchange_code(name, cid, secret, code, flow.get('verifier'), transport=transport, registration=flow.get('registration'))
    ticket = secrets.token_urlsafe(32)
    tickets.put(ticket, {'provider': name, 'client_id': cid, 'oauth_client_id': flow.get('oauth_client_id'), 'principal': flow.get('principal'), 'browser': flow.get('browser'), 'binding': flow.get('binding'), 'purpose': flow.get('purpose'), 'label': flow.get('label', ''), 'registration': flow.get('registration'), 'envelope': envelope})
    logger.info('dns oauth callback completed provider=%s purpose=%s', name, flow.get('purpose'))
    return ticket


def handle_callback(provider, state, code, client_id=None, client_secret=None, transport=None):
    return callback(state, code, provider=provider, client_id=client_id, client_secret=client_secret, transport=transport)


def finish(ticket, principal=None, browser_key=None):
    if not isinstance(ticket, str) or not ticket:
        raise DnsOAuthError('ticket required')
    item = tickets.take(ticket)
    if item is None:
        raise DnsOAuthError('ticket expired or already used')
    _check_binding(item.get('binding'), principal=principal, browser_key=browser_key)
    logger.info('dns oauth ticket redeemed provider=%s', item.get('provider'))
    label = item.get('label')
    envelope = item.get('envelope')
    if isinstance(envelope, dict) and item.get('oauth_client_id'):
        envelope['oauth_client_id'] = item.get('oauth_client_id')
    return {'envelope': envelope, 'label': label if isinstance(label, str) else ''}


redeem_ticket = finish


def refresh(provider, envelope, client_id=None, client_secret=None, transport=None):
    name = _normalize_provider(provider)
    if not isinstance(envelope, dict):
        raise DnsOAuthError('invalid token envelope')
    cid = client_id or envelope.get('client_id')
    if not isinstance(cid, str) or not cid:
        raise DnsOAuthError('client_id required')
    refresh_token = None
    encrypted = envelope.get('refresh_token_encrypted')
    if isinstance(encrypted, str) and encrypted:
        try:
            refresh_token = decrypt_credential(encrypted)
        except Exception:
            raise DnsOAuthError('invalid token envelope') from None
    elif isinstance(envelope.get('refresh_token'), str) and envelope.get('refresh_token'):
        refresh_token = envelope.get('refresh_token')
    if not refresh_token:
        raise DnsOAuthError('no refresh token')
    secret_encrypted = _encrypted_client_secret(client_secret) if client_secret else envelope.get('client_secret_encrypted')
    if not secret_encrypted and isinstance(envelope.get('registration'), dict):
        secret_encrypted = envelope.get('registration').get('client_secret_encrypted')
    client = _client(transport)
    try:
        data = {'grant_type': 'refresh_token', 'refresh_token': refresh_token}
        token_data = _token_post(client, name, data, cid, secret_encrypted)
        new_envelope = make_envelope(token_data, name, client_id=cid, registration=envelope.get('registration'), client_secret_encrypted=secret_encrypted)
        if new_envelope.get('refresh_token_encrypted') is None and encrypted:
            new_envelope['refresh_token_encrypted'] = encrypted
        if envelope.get('oauth_client_id'):
            new_envelope['oauth_client_id'] = envelope.get('oauth_client_id')
        logger.info('dns oauth token refreshed provider=%s', name)
        return new_envelope
    except DnsOAuthError:
        raise
    except httpx.HTTPError:
        raise DnsOAuthError('provider request failed') from None
    finally:
        _close(client)


refresh_envelope = refresh


def register_client(provider, name, redirect_uris, scopes=None, transport=None):
    if _normalize_provider(provider) != 'digitalocean':
        raise DnsOAuthError('dynamic client registration is only supported for digitalocean')
    if not isinstance(name, str) or not name.strip():
        raise DnsOAuthError('client name required')
    if not isinstance(redirect_uris, (list, tuple)) or not redirect_uris:
        raise DnsOAuthError('redirect_uris required')
    uris = []
    for uri in redirect_uris:
        if not isinstance(uri, str) or not safe_url(uri):
            raise DnsOAuthError('redirect_uri invalid')
        uris.append(uri)
    if len(uris) > 5:
        raise DnsOAuthError('redirect_uris invalid')
    _scopes(scopes)
    body = {'client_name': name.strip(), 'redirect_uris': uris, 'token_endpoint_auth_method': 'none', 'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code']}
    client = _client(transport)
    try:
        response = client.post(ENDPOINTS['digitalocean']['registration_endpoint'], json=body, headers={'Accept': 'application/json'})
        data = _json(response, allowed=(200, 201))
    except DnsOAuthError:
        raise
    except httpx.HTTPError:
        raise DnsOAuthError('provider request failed') from None
    finally:
        _close(client)
    payload = data
    for key in ('oauth_client', 'client', 'registration'):
        if isinstance(data.get(key), dict):
            payload = data.get(key)
            break
    client_id_value = payload.get('client_id')
    if not isinstance(client_id_value, str) or not client_id_value:
        raise DnsOAuthError('provider registration invalid')
    registration_token = payload.get('registration_access_token')
    if registration_token is not None and not isinstance(registration_token, str):
        raise DnsOAuthError('provider registration invalid')
    registration_uri = payload.get('registration_client_uri')
    if registration_uri is not None and not isinstance(registration_uri, str):
        raise DnsOAuthError('provider registration invalid')
    registration_secret = payload.get('client_secret')
    if registration_secret is not None and not isinstance(registration_secret, str):
        raise DnsOAuthError('provider registration invalid')
    logger.info('dns oauth client registered provider=digitalocean')
    return {'provider': 'digitalocean', 'client_id': client_id_value, 'client_secret': None, 'client_secret_encrypted': _encrypted_client_secret(registration_secret) if registration_secret else None, 'registration_access_token_encrypted': encrypt_credential(registration_token) if registration_token else None, 'registration_client_uri_encrypted': encrypt_credential(registration_uri) if registration_uri else None, 'client_name': name.strip(), 'redirect_uris': uris, 'scopes': _scopes_list(scopes)}


register_digitalocean_client = register_client


def register_profile(provider, scopes=None, transport=None):
    name = _normalize_provider(provider)
    if name != 'digitalocean':
        raise DnsOAuthError('dynamic client registration is only supported for digitalocean')
    result = register_client(name, 'Gatehouse', [redirect_uri(name)], scopes=scopes, transport=transport)
    registration = {}
    if result.get('registration_access_token_encrypted'):
        registration['registration_access_token_encrypted'] = result.get('registration_access_token_encrypted')
    if result.get('registration_client_uri_encrypted'):
        registration['registration_client_uri_encrypted'] = result.get('registration_client_uri_encrypted')
    return {'client_id': result.get('client_id') or '', 'client_secret_encrypted': result.get('client_secret_encrypted') or '', 'registration_encrypted': encrypt_credential(json.dumps(registration)) if registration else ''}
