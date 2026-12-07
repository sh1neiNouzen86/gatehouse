from __future__ import annotations

from gatehouse_shared.models import DNSRecord, OWNER_MARKER, Zone

from .base import DNSProvider, ProviderError


def _record_from_cf(raw):
    return DNSRecord(type=str(raw.get('type')), name=str(raw.get('name')), content=str(raw.get('content')), ttl=int(raw.get('ttl') or 300), proxied=bool(raw.get('proxied') or False), id=str(raw.get('id')) if raw.get('id') is not None else None, comment=raw.get('comment'))


_MAX_PAGES = 100


class CloudflareProvider(DNSProvider):
    def __init__(self, credential, transport=None):
        super().__init__(credential, transport=transport)
        self._base = 'https://api.cloudflare.com/client/v4'

    def _headers(self):
        return {'Authorization': 'Bearer ' + self._credential, 'Content-Type': 'application/json'}

    def _check(self, data, action):
        if data.get('success') is False:
            raise ProviderError('Cloudflare ' + action + ' failed')

    async def validate_credentials(self) -> bool:
        try:
            data = await self._request_json('GET', self._base + '/user/tokens/verify', headers=self._headers())
        except ProviderError as exc:
            # /user/tokens/verify only accepts API tokens: an OAuth access
            # token gets 401/403 here even when it is valid. Fall back to a
            # cheap zones list, which accepts OAuth bearer tokens.
            if 'status 401' not in str(exc) and 'status 403' not in str(exc):
                return False
            try:
                await self.list_zones()
            except ProviderError:
                return False
            return True
        if not data.get('success'):
            return False
        result = data.get('result') or {}
        if isinstance(result, dict) and result.get('status'):
            return result.get('status') == 'active'
        return True

    async def _get_all(self, path, action, per_page):
        """Every page of a list endpoint. Cloudflare returns 20 zones or 100 records per call unless asked, and silently stops there."""
        out = []
        for page in range(1, _MAX_PAGES + 1):
            data = await self._request_json('GET', self._base + path + '?page=' + str(page) + '&per_page=' + str(per_page), headers=self._headers())
            self._check(data, action)
            out.extend(data.get('result') or [])
            info = data.get('result_info')
            total = info.get('total_pages') if isinstance(info, dict) else None
            if not isinstance(total, int) or page >= total:
                return out
        raise ProviderError('Cloudflare ' + action + ' failed: too many pages')

    async def list_zones(self) -> list[Zone]:
        return [Zone(id=str(z.get('id')), name=str(z.get('name'))) for z in await self._get_all('/zones', 'list zones', 50)]

    async def list_records(self, zone_id) -> list[DNSRecord]:
        return [_record_from_cf(r) for r in await self._get_all('/zones/' + str(zone_id) + '/dns_records', 'list records', 100)]

    async def create_record(self, zone_id, record) -> DNSRecord:
        payload = {'type': record.type, 'name': record.name, 'content': record.content, 'ttl': record.ttl, 'proxied': record.proxied, 'comment': OWNER_MARKER}
        data = await self._request_json('POST', self._base + '/zones/' + str(zone_id) + '/dns_records', headers=self._headers(), json=payload)
        self._check(data, 'create record')
        result = data.get('result') or {}
        if result:
            return _record_from_cf(result)
        return DNSRecord(type=record.type, name=record.name, content=record.content, ttl=record.ttl, proxied=record.proxied, comment=OWNER_MARKER)

    async def _get_record(self, zone_id, record_id):
        data = await self._request_json('GET', self._base + '/zones/' + str(zone_id) + '/dns_records/' + str(record_id), headers=self._headers())
        self._check(data, 'get record')
        result = data.get('result') or {}
        if not result:
            raise ProviderError('record not found')
        return _record_from_cf(result)

    async def _require_owned(self, zone_id, record_id):
        existing = await self._get_record(zone_id, record_id)
        if OWNER_MARKER not in (existing.comment or ''):
            raise ProviderError('refusing to modify record not owned by Gatehouse')
        return existing

    async def update_record(self, zone_id, record_id, record) -> DNSRecord:
        await self._require_owned(zone_id, record_id)
        payload = {'type': record.type, 'name': record.name, 'content': record.content, 'ttl': record.ttl, 'proxied': record.proxied, 'comment': OWNER_MARKER}
        data = await self._request_json('PUT', self._base + '/zones/' + str(zone_id) + '/dns_records/' + str(record_id), headers=self._headers(), json=payload)
        self._check(data, 'update record')
        result = data.get('result') or {}
        if result:
            return _record_from_cf(result)
        return DNSRecord(type=record.type, name=record.name, content=record.content, ttl=record.ttl, proxied=record.proxied, id=str(record_id), comment=OWNER_MARKER)

    async def delete_record(self, zone_id, record_id) -> None:
        await self._require_owned(zone_id, record_id)
        data = await self._request_json('DELETE', self._base + '/zones/' + str(zone_id) + '/dns_records/' + str(record_id), headers=self._headers())
        self._check(data, 'delete record')

    async def verify_record(self, zone_id, record) -> bool:
        records = await self.list_records(zone_id)
        return any(r.type == record.type and r.name == record.name and r.content == record.content for r in records)
