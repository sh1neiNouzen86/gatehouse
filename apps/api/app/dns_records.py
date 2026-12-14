from __future__ import annotations

import ipaddress

import httpx

from app.config import get_settings
from app.dns_ops import CredentialUnreadable, read_credential
from gatehouse_dns.base import ProviderError
from gatehouse_dns.registry import get_provider
from gatehouse_shared.models import DNSRecord, OWNER_MARKER


class DnsRefused(Exception):
    pass


class DnsError(Exception):
    pass


_TRACE_URL = 'https://1.1.1.1/cdn-cgi/trace'
_MANAGED_TYPES = ('A', 'AAAA', 'CNAME')
_UNOWNED_MESSAGE = 'a record with this name already exists and was not created by Gatehouse'


def _norm_name(name) -> str:
    return str(name).strip().rstrip('.').lower()


def _norm_content(content) -> str:
    return str(content).strip().rstrip('.').lower()


def _is_owned(record) -> bool:
    # Cloudflare reports the marker in the record comment; the other adapters
    # report it the same way via a _gatehouse companion TXT record. Namecheap
    # never reports ownership, so its records are treated as not owned.
    return OWNER_MARKER in (record.comment or '')


def _is_global_ipv4(value) -> bool:
    try:
        address = ipaddress.IPv4Address(str(value).strip())
    except ValueError:
        return False
    return address.is_global


def _same_record(existing, record) -> bool:
    return (
        existing.type == record.type
        and _norm_content(existing.content) == _norm_content(record.content)
        and bool(existing.proxied) == bool(record.proxied)
    )


def _provider(conn, transport=None):
    try:
        credential = read_credential(conn)
    except CredentialUnreadable:
        raise DnsError('could not read DNS credential') from None
    try:
        return get_provider(conn.provider, credential, transport=transport)
    except ProviderError:
        raise DnsError('the DNS provider request failed') from None


async def _zone_id(provider, zone) -> str:
    try:
        zones = await provider.list_zones()
    except ProviderError:
        raise DnsError('the DNS provider request failed') from None
    wanted = _norm_name(zone)
    for candidate in zones:
        if _norm_name(candidate.name) == wanted:
            return str(candidate.id)
    raise DnsRefused('zone not found: ' + str(zone))


def _check_hostname(zone, hostname) -> None:
    wanted = _norm_name(zone)
    actual = _norm_name(hostname)
    if actual != wanted and not actual.endswith('.' + wanted):
        raise DnsRefused('hostname is not in zone: ' + str(hostname))


async def _list_records(provider, zone_id):
    try:
        return await provider.list_records(zone_id)
    except ProviderError:
        raise DnsError('the DNS provider request failed') from None


async def detect_public_address(*, transport=None) -> str:
    configured = get_settings().gatehouse_public_address.strip()
    if configured:
        if not _is_global_ipv4(configured):
            raise DnsError('configured public address is not a global IPv4 address')
        return configured
    try:
        async with httpx.AsyncClient(transport=transport, timeout=30.0) as client:
            resp = await client.get(_TRACE_URL)
    except httpx.HTTPError:
        raise DnsError('could not detect public address') from None
    if resp.status_code >= 400:
        raise DnsError('could not detect public address')
    address = ''
    for line in resp.text.splitlines():
        if line.startswith('ip='):
            address = line[3:].strip()
            break
    if not _is_global_ipv4(address):
        raise DnsError('could not detect a global IPv4 address')
    return address


def desired_record(provider, ingress, hostname, *, public_address='', proxy_address='', tunnel_target='', proxied=None) -> DNSRecord:
    """proxied: None asks for the usual choice; False keeps a record unproxied, which raw TCP needs."""
    if ingress == 'direct':
        if not str(public_address).strip():
            raise DnsRefused('GATEHOUSE_PUBLIC_ADDRESS is not set')
        proxied = provider == 'cloudflare' if proxied is None else proxied
        return DNSRecord(type='A', name=str(hostname), content=str(public_address).strip(), ttl=1 if proxied else 300, proxied=proxied, comment=OWNER_MARKER)
    if ingress == 'tailscale':
        if not str(proxy_address).strip():
            raise DnsRefused('GATEHOUSE_PROXY_ADDRESS is not set')
        return DNSRecord(type='A', name=str(hostname), content=str(proxy_address).strip(), ttl=300, proxied=False, comment=OWNER_MARKER)
    if ingress == 'tunnel':
        if not str(tunnel_target).strip():
            raise DnsRefused('GATEHOUSE_TUNNEL_TARGET is not set')
        proxied = provider == 'cloudflare'
        return DNSRecord(type='CNAME', name=str(hostname), content=str(tunnel_target).strip(), ttl=1 if proxied else 300, proxied=proxied, comment=OWNER_MARKER)
    raise DnsRefused('unsupported ingress: ' + str(ingress))


async def publish(conn, zone, hostname, record, *, transport=None, before_write=None) -> DNSRecord:
    provider = _provider(conn, transport)
    zone_id = await _zone_id(provider, zone)
    _check_hostname(zone, hostname)
    existing = await _list_records(provider, zone_id)
    matching = [item for item in existing if item.type in _MANAGED_TYPES and _norm_name(item.name) == _norm_name(hostname)]
    for item in matching:
        if not _is_owned(item):
            raise DnsRefused(_UNOWNED_MESSAGE)
    same_type = [item for item in matching if item.type == record.type]
    other_type = [item for item in matching if item.type != record.type]
    # Persist the attempt after ownership checks but before the provider can accept a mutation.
    # A timeout or failed readback must not hide a record from deployment cleanup.
    if before_write is not None and (other_type or not same_type or not _same_record(same_type[0], record)):
        before_write()
    try:
        for item in other_type:
            await provider.delete_record(zone_id, item.id)
        if same_type and _same_record(same_type[0], record):
            result = same_type[0]
        elif same_type:
            result = await provider.update_record(zone_id, same_type[0].id, record)
        else:
            result = await provider.create_record(zone_id, record)
    except ProviderError:
        raise DnsError('the DNS provider request failed') from None
    try:
        visible = await provider.verify_record(zone_id, record)
    except ProviderError:
        raise DnsError('the DNS provider request failed') from None
    if not visible:
        raise DnsError('the record is not visible after writing')
    return result


async def remove(conn, zone, hostname, *, transport=None) -> int:
    provider = _provider(conn, transport)
    zone_id = await _zone_id(provider, zone)
    records = await _list_records(provider, zone_id)
    count = 0
    try:
        for item in records:
            if item.type not in _MANAGED_TYPES or _norm_name(item.name) != _norm_name(hostname):
                continue
            if not _is_owned(item):
                continue
            await provider.delete_record(zone_id, item.id)
            count += 1
    except ProviderError:
        raise DnsError('the DNS provider request failed') from None
    return count


async def refresh_address(conn, zone, hostname, address, *, transport=None) -> bool:
    if not str(address).strip():
        raise DnsRefused('address is required')
    provider = _provider(conn, transport)
    zone_id = await _zone_id(provider, zone)
    records = await _list_records(provider, zone_id)
    changed = False
    try:
        for item in records:
            if item.type != 'A' or _norm_name(item.name) != _norm_name(hostname):
                continue
            if not _is_owned(item):
                continue
            if _norm_content(item.content) == _norm_content(address):
                continue
            updated = DNSRecord(type='A', name=item.name, content=str(address).strip(), ttl=item.ttl, proxied=item.proxied, id=item.id, comment=item.comment)
            await provider.update_record(zone_id, item.id, updated)
            changed = True
    except ProviderError:
        raise DnsError('the DNS provider request failed') from None
    return changed
