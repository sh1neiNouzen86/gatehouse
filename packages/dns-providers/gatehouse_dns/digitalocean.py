"""DigitalOcean adapter. Written from the public API docs and NOT verified against the live API."""
from __future__ import annotations

import httpx

from gatehouse_shared.models import DNSRecord, OWNER_MARKER, Zone

from .base import DNSProvider, ProviderError


_MAX_PAGES = 100


class DigitalOceanProvider(DNSProvider):
    def __init__(self, credential, transport=None):
        super().__init__(credential, transport=transport)
        if not credential or not str(credential).strip():
            raise ProviderError('invalid DigitalOcean credential format')
        self._base = 'https://api.digitalocean.com/v2'

    def _headers(self):
        return {'Authorization': 'Bearer ' + str(self._credential), 'Content-Type': 'application/json'}

    async def _delete(self, url):
        async with httpx.AsyncClient(transport=self._transport, timeout=30.0) as client:
            try:
                resp = await client.request('DELETE', url, headers=self._headers())
            except httpx.HTTPError as exc:
                raise ProviderError('request failed: ' + type(exc).__name__) from exc
        if resp.status_code >= 400:
            raise ProviderError('request to ' + url + ' failed with status ' + str(resp.status_code))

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

    async def _get_all(self, path, key):
        """Every page of a list endpoint. DigitalOcean returns 20 items per call unless asked, and `links.pages.next` says whether more follow."""
        out = []
        for page in range(1, _MAX_PAGES + 1):
            data = await self._request_json('GET', self._base + path + '?page=' + str(page) + '&per_page=200', headers=self._headers())
            out.extend(data.get(key) or [])
            links = data.get('links')
            pages = links.get('pages') if isinstance(links, dict) else None
            if not isinstance(pages, dict) or not pages.get('next'):
                return out
        raise ProviderError('request failed: too many pages')

    async def _retrieve_raw(self, zone_id):
        return await self._get_all('/domains/' + str(zone_id) + '/records', 'domain_records')

    def _owned_fqdns(self, raw_records, zone_id):
        owned = set()
        for raw in raw_records:
            if raw.get('type') == 'TXT' and OWNER_MARKER in str(raw.get('data') or ''):
                companion_fqdn = self._fqdn(str(raw.get('name')), str(zone_id))
                if companion_fqdn.startswith('_gatehouse.'):
                    owned.add(companion_fqdn[len('_gatehouse.'):])
        return owned

    async def validate_credentials(self) -> bool:
        try:
            data = await self._request_json('GET', self._base + '/account', headers=self._headers())
        except ProviderError as exc:
            # An OAuth token without account scope gets 401/403 on /account
            # even when it can manage domains. Fall back to a domains list,
            # which accepts OAuth bearer tokens.
            if 'status 401' not in str(exc) and 'status 403' not in str(exc):
                return False
            try:
                await self.list_zones()
            except ProviderError:
                return False
            return True
        return isinstance(data.get('account'), dict)

    async def list_zones(self) -> list[Zone]:
        return [Zone(id=str(d.get('name')), name=str(d.get('name'))) for d in await self._get_all('/domains', 'domains')]

    async def list_records(self, zone_id) -> list[DNSRecord]:
        raw_records = await self._retrieve_raw(zone_id)
        owned = self._owned_fqdns(raw_records, zone_id)
        out = []
        for raw in raw_records:
            fqdn = self._fqdn(str(raw.get('name')), str(zone_id))
            if fqdn.startswith('_gatehouse.'):
                continue
            out.append(DNSRecord(type=str(raw.get('type')), name=fqdn, content=str(raw.get('data')), ttl=int(raw.get('ttl') or 300), proxied=False, id=str(raw.get('id')) if raw.get('id') is not None else None, comment=OWNER_MARKER if fqdn in owned else None))
        return out

    async def create_record(self, zone_id, record) -> DNSRecord:
        rel = self._relative(record.name, str(zone_id))
        url = self._base + '/domains/' + str(zone_id) + '/records'
        data = await self._request_json('POST', url, headers=self._headers(), json={'type': record.type, 'name': rel, 'data': record.content, 'ttl': record.ttl})
        result = data.get('domain_record') or {}
        companion_rel = '_gatehouse.' + rel if rel != '@' else '_gatehouse'
        await self._request_json('POST', url, headers=self._headers(), json={'type': 'TXT', 'name': companion_rel, 'data': OWNER_MARKER, 'ttl': 300})
        new_id = result.get('id')
        return DNSRecord(type=record.type, name=record.name, content=record.content, ttl=record.ttl, proxied=False, id=str(new_id) if new_id is not None else None, comment=OWNER_MARKER)

    async def _find_raw(self, zone_id, record_id):
        raw_records = await self._retrieve_raw(zone_id)
        owned = self._owned_fqdns(raw_records, zone_id)
        for raw in raw_records:
            if str(raw.get('id')) == str(record_id):
                fqdn = self._fqdn(str(raw.get('name')), str(zone_id))
                return raw, fqdn, fqdn in owned
        return None, None, False

    async def _require_owned(self, zone_id, record_id):
        raw, fqdn, owned = await self._find_raw(zone_id, record_id)
        if raw is None:
            raise ProviderError('record not found')
        if not owned:
            raise ProviderError('refusing to modify record not owned by Gatehouse')
        return raw, fqdn

    async def update_record(self, zone_id, record_id, record) -> DNSRecord:
        await self._require_owned(zone_id, record_id)
        rel = self._relative(record.name, str(zone_id))
        data = await self._request_json('PUT', self._base + '/domains/' + str(zone_id) + '/records/' + str(record_id), headers=self._headers(), json={'type': record.type, 'name': rel, 'data': record.content, 'ttl': record.ttl})
        result = data.get('domain_record') or {}
        if result:
            return DNSRecord(type=str(result.get('type')), name=self._fqdn(str(result.get('name')), str(zone_id)), content=str(result.get('data')), ttl=int(result.get('ttl') or record.ttl), proxied=False, id=str(result.get('id')) if result.get('id') is not None else str(record_id), comment=OWNER_MARKER)
        return DNSRecord(type=record.type, name=record.name, content=record.content, ttl=record.ttl, proxied=False, id=str(record_id), comment=OWNER_MARKER)

    async def delete_record(self, zone_id, record_id) -> None:
        raw, fqdn = await self._require_owned(zone_id, record_id)
        url = self._base + '/domains/' + str(zone_id) + '/records'
        await self._delete(url + '/' + str(record_id))
        try:
            raw_records = await self._retrieve_raw(zone_id)
            companion_fqdn = '_gatehouse.' + fqdn
            for companion in raw_records:
                if self._fqdn(str(companion.get('name')), str(zone_id)) == companion_fqdn:
                    await self._delete(url + '/' + str(companion.get('id')))
        except ProviderError:
            pass

    async def verify_record(self, zone_id, record) -> bool:
        records = await self.list_records(zone_id)
        return any(r.type == record.type and r.name == record.name and r.content == record.content for r in records)
