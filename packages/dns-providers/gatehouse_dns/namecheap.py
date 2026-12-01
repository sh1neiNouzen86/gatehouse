"""Namecheap adapter. Written from the public XML API docs and NOT verified against the live API."""
from __future__ import annotations

import xml.etree.ElementTree as ET

import httpx

from gatehouse_shared.models import DNSRecord, Zone

from .base import DNSProvider, ProviderError


class NamecheapProvider(DNSProvider):
    def __init__(self, credential, transport=None):
        super().__init__(credential, transport=transport)
        parts = str(credential).split(':')
        if len(parts) != 3 or not parts[0] or not parts[1] or not parts[2]:
            raise ProviderError('invalid Namecheap credential format')
        self._apiuser = parts[0]
        self._apikey = parts[1]
        self._clientip = parts[2]
        self._base = 'https://api.namecheap.com/xml.response'

    def _split_zone(self, zone_id):
        parts = str(zone_id).split('.', 1)
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise ProviderError('invalid zone name')
        return parts[0], parts[1]

    async def _request_xml(self, command, extra=None):
        params = {'ApiUser': self._apiuser, 'ApiKey': self._apikey, 'UserName': self._apiuser, 'ClientIp': self._clientip, 'Command': command}
        if extra:
            params.update(extra)
        async with httpx.AsyncClient(transport=self._transport, timeout=30.0) as client:
            try:
                resp = await client.get(self._base, params=params)
            except httpx.HTTPError as exc:
                raise ProviderError('request failed: ' + type(exc).__name__) from exc
        if resp.status_code >= 400:
            raise ProviderError('Namecheap request failed with status ' + str(resp.status_code))
        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError:
            raise ProviderError('invalid XML response from Namecheap') from None
        if root.get('Status') != 'OK':
            detail = ''
            errors = root.find('Errors')
            if errors is not None:
                texts = [str(e.text or '').strip() for e in errors if e.text]
                detail = '; '.join(t for t in texts if t)
            raise ProviderError('Namecheap ' + command + ' failed' + (': ' + detail if detail else ''))
        return root

    def _fqdn(self, raw_name, domain):
        if raw_name == '@':
            return domain
        if raw_name.endswith('.' + domain):
            return raw_name
        return raw_name + '.' + domain

    def _relative(self, name, domain):
        if name == domain:
            return '@'
        if name.endswith('.' + domain):
            return name[: -len(domain) - 1]
        return name

    async def validate_credentials(self) -> bool:
        try:
            await self._request_xml('namecheap.domains.getList')
        except ProviderError:
            return False
        return True

    async def list_zones(self) -> list[Zone]:
        root = await self._request_xml('namecheap.domains.getList')
        zones = []
        result = root.find('CommandResponse/DomainGetListResult')
        if result is not None:
            for domain in result.findall('Domain'):
                name = domain.get('Name')
                if name:
                    zones.append(Zone(id=str(name), name=str(name)))
        return zones

    async def _get_hosts_raw(self, zone_id):
        sld, tld = self._split_zone(zone_id)
        root = await self._request_xml('namecheap.domains.dns.getHosts', {'SLD': sld, 'TLD': tld})
        hosts = []
        result = root.find('CommandResponse/DomainDNSGetHostsResult')
        if result is not None:
            for host in result.findall('host'):
                try:
                    ttl = int(host.get('TTL') or 300)
                except ValueError:
                    ttl = 300
                hosts.append({'name': str(host.get('Name') or '@'), 'type': str(host.get('Type') or ''), 'address': str(host.get('Address') or ''), 'ttl': ttl, 'mxpref': host.get('MXPref')})
        return hosts

    async def list_records(self, zone_id) -> list[DNSRecord]:
        hosts = await self._get_hosts_raw(zone_id)
        return [DNSRecord(type=h['type'], name=self._fqdn(h['name'], str(zone_id)), content=h['address'], ttl=h['ttl'], proxied=False, id=None, comment=None) for h in hosts]

    async def create_record(self, zone_id, record) -> DNSRecord:
        # setHosts replaces ALL host records of the domain and can reset email settings, and this adapter has no
        # ownership marker and was never run against the real API. Writes stay disabled until that is fixed and verified.
        raise ProviderError('Namecheap writes are disabled: setHosts replaces every record and is unverified')
        hosts = await self._get_hosts_raw(zone_id)
        rel = self._relative(record.name, str(zone_id))
        hosts.append({'name': rel, 'type': record.type, 'address': record.content, 'ttl': record.ttl, 'mxpref': '10' if record.type == 'MX' else None})
        sld, tld = self._split_zone(zone_id)
        params = {'SLD': sld, 'TLD': tld}
        for i, host in enumerate(hosts, start=1):
            params['HostName' + str(i)] = host['name']
            params['RecordType' + str(i)] = host['type']
            params['Address' + str(i)] = host['address']
            params['TTL' + str(i)] = str(host['ttl'])
            if host.get('mxpref'):
                params['MXPref' + str(i)] = str(host['mxpref'])
        await self._request_xml('namecheap.domains.dns.setHosts', params)
        return DNSRecord(type=record.type, name=record.name, content=record.content, ttl=record.ttl, proxied=False, id=None, comment=None)

    async def update_record(self, zone_id, record_id, record) -> DNSRecord:
        raise ProviderError('not supported safely for Namecheap')

    async def delete_record(self, zone_id, record_id) -> None:
        raise ProviderError('not supported safely for Namecheap')

    async def verify_record(self, zone_id, record) -> bool:
        records = await self.list_records(zone_id)
        return any(r.type == record.type and r.name == record.name and r.content == record.content for r in records)
