"""Changes outside Gatehouse that a publication can need: Cloudflare zone settings, tunnel hostnames, the proxy's DNS token.

Callers only reach the writing functions after the owner confirmed. A tunnel update replaces the whole configuration at
Cloudflare, so every other rule and key is sent back untouched and the result is read again and compared. Nothing here
ever puts a token or a response body into an exception.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse

import httpx

from app import publish_k8s
from app.config import get_settings
from app.plan import runtime

_BASE = 'https://api.cloudflare.com/client/v4'
_TIMEOUT = 30.0
_MAX_PAGES = 20
RECOMMENDED = {'ssl': 'strict', 'tls_client_auth': 'on', 'always_use_https': 'on', 'min_tls_version': '1.2'}
_TUNNEL_ID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
_TUNNEL_NAME = re.compile(r'^[a-z0-9]([a-z0-9._-]{0,62}[a-z0-9])?$')
_SERVICE = re.compile(r'^(https?|tcp)://(\[[0-9a-fA-F:]+\]|[A-Za-z0-9._-]+):([0-9]{1,5})$')
_SECRET_NAME = re.compile(r'^([a-z0-9-]{1,63})/([a-z0-9.-]{1,253})$')
_SECRET_KEY = re.compile(r'^[A-Za-z0-9._-]{1,253}$')


class OutsideError(Exception):
    """Something failed. The message is safe to show."""


class OutsideUncertain(OutsideError):
    """A change was sent but could not be confirmed, so it may have taken effect."""


class OutsideRefused(Exception):
    """Gatehouse will not make this change. The message says why."""


def _norm(value) -> str:
    return str(value or '').strip().rstrip('.').lower()


async def _call(method, path, token, *, body=None, transport=None) -> dict:
    headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}
    try:
        async with httpx.AsyncClient(transport=transport, timeout=_TIMEOUT) as client:
            response = await client.request(method, _BASE + path, headers=headers, json=body)
    except (httpx.HTTPError, ValueError) as exc:
        raise OutsideError('Cloudflare could not be reached: ' + type(exc).__name__) from None
    if response.status_code in (401, 403):
        raise OutsideRefused('the Cloudflare token is not allowed to do this: give it the permission for this change')
    if response.status_code >= 400:
        raise OutsideError('Cloudflare refused the request with status ' + str(response.status_code))
    try:
        data = response.json()
    except ValueError:
        raise OutsideError('Cloudflare sent an unreadable response') from None
    if not isinstance(data, dict) or data.get('success') is not True:
        raise OutsideError('Cloudflare did not report success')
    return data


async def zone_info(token, zone, *, transport=None) -> dict:
    wanted = _norm(zone)
    data = await _call('GET', '/zones?name=' + urllib.parse.quote(wanted, safe=''), token, transport=transport)
    for item in data.get('result') or []:
        if _norm(item.get('name')) == wanted:
            return {'zone_id': str(item.get('id') or ''), 'account_id': str((item.get('account') or {}).get('id') or '')}
    raise OutsideRefused('this token cannot see the zone ' + wanted)


def _setting_ok(name, current) -> bool:
    if name == 'min_tls_version':
        try:
            return float(current) >= float(RECOMMENDED[name])
        except (TypeError, ValueError):
            return False
    return current == RECOMMENDED[name]


async def _read_settings(token, zone_id, transport) -> list[dict]:
    found = []
    for name, wanted in RECOMMENDED.items():
        data = await _call('GET', '/zones/' + zone_id + '/settings/' + name, token, transport=transport)
        current = (data.get('result') or {}).get('value')
        found.append({'id': name, 'current': current, 'recommended': wanted, 'ok': _setting_ok(name, current)})
    return found


async def _zone_id(token, zone, transport) -> str:
    return urllib.parse.quote((await zone_info(token, zone, transport=transport))['zone_id'], safe='')


async def read_zone_settings(token, zone, *, transport=None) -> list[dict]:
    return await _read_settings(token, await _zone_id(token, zone, transport), transport)


async def apply_zone_settings(token, zone, ids, *, transport=None) -> list[dict]:
    """Zone-wide. Only the recommended settings, only those that fall short, so nothing already stricter is lowered."""
    unknown = [item for item in ids if item not in RECOMMENDED]
    if unknown:
        raise OutsideRefused('unknown zone setting: ' + str(unknown[0])[:40])
    zone_id = await _zone_id(token, zone, transport)
    for item in await _read_settings(token, zone_id, transport):
        if item['id'] in ids and not item['ok']:
            await _call('PATCH', '/zones/' + zone_id + '/settings/' + item['id'], token, body={'value': item['recommended']}, transport=transport)
    return await _read_settings(token, zone_id, transport)


async def _account(token, zone, transport) -> str:
    info = await zone_info(token, zone, transport=transport)
    if not info['account_id']:
        raise OutsideError('Cloudflare did not say which account owns the zone')
    return urllib.parse.quote(info['account_id'], safe='')


async def list_tunnels(token, zone, *, transport=None) -> list[dict]:
    account = await _account(token, zone, transport)
    found = []
    for page in range(1, _MAX_PAGES + 1):
        data = await _call('GET', '/accounts/' + account + '/cfd_tunnel?is_deleted=false&per_page=50&page=' + str(page), token, transport=transport)
        batch = data.get('result') or []
        for item in batch:
            remote = item.get('config_src') == 'cloudflare' or item.get('remote_config') is True
            found.append({'id': str(item.get('id') or ''), 'name': str(item.get('name') or ''), 'status': str(item.get('status') or ''), 'remote': remote})
        if len(batch) < 50:
            return found
    raise OutsideError('too many tunnels to list')


async def tunnel_token(token, zone, tunnel_id, *, transport=None) -> str:
    """The token the connector uses to run a tunnel. Hand it straight to the Secret the connector reads;
    it never goes into an exception, a log, or an audit record."""
    if not _TUNNEL_ID.fullmatch(str(tunnel_id or '')):
        raise OutsideRefused('that is not a tunnel id')
    path = '/accounts/' + await _account(token, zone, transport) + '/cfd_tunnel/' + tunnel_id + '/token'
    result = (await _call('GET', path, token, transport=transport)).get('result')
    if not isinstance(result, str) or not 1 <= len(result) <= 4096:
        raise OutsideError('Cloudflare did not return a tunnel token')
    return result


async def create_tunnel(token, zone, name, *, transport=None) -> str:
    """Create a remotely-managed tunnel named name, or reuse the one that already has that name. Returns its id."""
    name = str(name or '').strip()
    if not _TUNNEL_NAME.fullmatch(name):
        raise OutsideRefused('the tunnel name must be 1-64 lower-case letters, digits, dots, dashes or underscores')
    account = await _account(token, zone, transport)
    for item in await list_tunnels(token, zone, transport=transport):
        if item['name'] == name:
            if not item['remote']:
                raise OutsideRefused('the tunnel ' + name + ' exists but is configured on a machine; Gatehouse only manages remotely-managed tunnels')
            return item['id']
    data = await _call('POST', '/accounts/' + account + '/cfd_tunnel', token, body={'name': name, 'config_src': 'cloudflare'}, transport=transport)
    tunnel_id = str((data.get('result') or {}).get('id') or '')
    if not _TUNNEL_ID.fullmatch(tunnel_id):
        raise OutsideError('Cloudflare did not return a tunnel id')
    return tunnel_id


async def ensure_tunnel(token, zone, name, *, transport=None) -> dict:
    """Find or create the remotely-managed tunnel, and return {'id', 'token'}. The token is only for the
    connector Secret; callers must not log it or put it in a response."""
    tunnel_id = await create_tunnel(token, zone, name, transport=transport)
    return {'id': tunnel_id, 'token': await tunnel_token(token, zone, tunnel_id, transport=transport)}


async def _config(token, zone, tunnel_id, transport):
    if not _TUNNEL_ID.fullmatch(str(tunnel_id or '')):
        raise OutsideRefused('that is not a tunnel id')
    path = '/accounts/' + await _account(token, zone, transport) + '/cfd_tunnel/' + tunnel_id + '/configurations'
    result = (await _call('GET', path, token, transport=transport)).get('result') or {}
    config = result.get('config')
    if config is None and result.get('source') == 'cloudflare':
        config = {}
    if result.get('source') == 'local' or not isinstance(config, dict):
        raise OutsideRefused('this tunnel is not configured in Cloudflare: add the hostname in its own configuration')
    rules = config.get('ingress') or []
    if not isinstance(rules, list) or not all(isinstance(rule, dict) for rule in rules):
        raise OutsideError('the tunnel configuration has an unexpected shape')
    return path, config, list(rules)


async def tunnel_hostnames(token, zone, tunnel_id, *, transport=None) -> list[dict]:
    _, _, rules = await _config(token, zone, tunnel_id, transport)
    return [{'hostname': str(rule['hostname']), 'service': str(rule.get('service') or '')} for rule in rules if rule.get('hostname')]


def _comparable(rules) -> list:
    return [{key: value for key, value in rule.items() if value not in ({}, None, '')} for rule in rules]


async def _write(token, zone, tunnel_id, path, config, rules, transport):
    try:
        await _call('PUT', path, token, body={'config': {**config, 'ingress': rules}}, transport=transport)
        _, after_config, after = await _config(token, zone, tunnel_id, transport)
    except OutsideError as exc:
        raise OutsideUncertain('the tunnel change could not be confirmed: ' + str(exc)) from None
    others = {key: value for key, value in config.items() if key != 'ingress' and value not in ({}, None)}
    if _comparable(after) != _comparable(rules) or any(after_config.get(key) != value for key, value in others.items()):
        raise OutsideUncertain('the tunnel configuration does not read back as written: check it in the Cloudflare dashboard')


def _captures(rule, hostname) -> bool:
    """Whether this rule would take the hostname's traffic away from a rule placed after it."""
    if rule.get('path'):
        return False
    pattern = _norm(rule.get('hostname'))
    return not pattern or pattern == '*' or (pattern.startswith('*.') and hostname.endswith(pattern[1:]))


async def add_tunnel_hostname(token, zone, tunnel_id, hostname, service, *, no_tls_verify=False, transport=None) -> bool:
    """True when a rule was added, False when this hostname already goes to this service. Never changes an existing rule."""
    hostname, zone = _norm(hostname), _norm(zone)
    if hostname != zone and not hostname.endswith('.' + zone):
        raise OutsideRefused('the hostname is not inside the zone')
    match = _SERVICE.fullmatch(str(service or ''))
    if not match or not 1 <= int(match.group(3)) <= 65535:
        raise OutsideRefused('the tunnel service must look like https://host:port')
    path, config, rules = await _config(token, zone, tunnel_id, transport)
    existing = [rule for rule in rules if _norm(rule.get('hostname')) == hostname]
    if existing:
        if all(rule.get('service') == service and not rule.get('path') for rule in existing):
            return False
        raise OutsideRefused('the tunnel already routes this hostname: Gatehouse does not change a rule it did not add')
    origin = {'originServerName': hostname, 'httpHostHeader': hostname}
    if no_tls_verify:
        origin['noTLSVerify'] = True
    if not rules or rules[-1].get('hostname') or rules[-1].get('path'):
        rules.append({'service': 'http_status:404'})
    position = next((index for index, other in enumerate(rules) if _captures(other, hostname)), len(rules) - 1)
    rules.insert(position, {'hostname': hostname, 'service': service, 'originRequest': origin})
    await _write(token, zone, tunnel_id, path, config, rules, transport)
    return True


async def remove_tunnel_hostname(token, zone, tunnel_id, hostname, service, *, transport=None) -> bool:
    """Remove only the rule with this hostname and this service. False when there is no such rule any more."""
    hostname = _norm(hostname)
    if not hostname or not service:
        raise OutsideRefused('a hostname and the service Gatehouse set are both required')
    path, config, rules = await _config(token, _norm(zone), tunnel_id, transport)
    kept = [rule for rule in rules if not (_norm(rule.get('hostname')) == hostname and rule.get('service') == service and not rule.get('path'))]
    if len(kept) == len(rules):
        return False
    await _write(token, _norm(zone), tunnel_id, path, config, kept, transport)
    return True


async def store_certificate_token(token, *, transport=None) -> dict:
    """Hand the proxy its DNS token. Write only: nothing here reads a stored one back."""
    if not token or len(token) > 512 or any(not 33 <= ord(char) <= 126 for char in token):
        raise OutsideRefused('that does not look like a token')
    settings = get_settings()
    if runtime() == 'file':
        path = settings.gatehouse_data_dir / 'cf-dns-token'
        temporary = path.with_name('.cf-dns-token.' + str(os.getpid()))
        try:
            temporary.unlink(missing_ok=True)
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as handle:
                handle.write(token)
            os.replace(temporary, path)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise OutsideError('the token file could not be written') from None
        return {'where': str(path), 'restart_needed': True}
    named = _SECRET_NAME.fullmatch(settings.gatehouse_cert_token_secret)
    key = settings.gatehouse_cert_token_key
    if not named or not _SECRET_KEY.fullmatch(key):
        raise OutsideRefused('set GATEHOUSE_CERT_TOKEN_SECRET to namespace/name of the Secret the proxy reads its token from')
    url = '/api/v1/namespaces/' + named.group(1) + '/secrets/' + named.group(2)
    try:
        with publish_k8s._client(transport) as client:
            # The reply echoes the Secret, so only its status is ever looked at.
            status = client.patch(url, headers={'Content-Type': 'application/merge-patch+json'}, content=json.dumps({'stringData': {key: token}}).encode()).status_code
    except (httpx.HTTPError, publish_k8s.PublishError, OSError) as exc:
        raise OutsideError('the cluster could not be reached: ' + type(exc).__name__) from None
    if status == 404:
        raise OutsideRefused('that Secret does not exist yet: create it with deploy.ps1 -CertTokenSecret')
    if status == 403:
        raise OutsideRefused('Gatehouse is not allowed to patch that Secret: run deploy.ps1 -CertTokenSecret')
    if status != 200:
        raise OutsideError('the cluster refused the change with status ' + str(status))
    return {'where': settings.gatehouse_cert_token_secret, 'restart_needed': True}
