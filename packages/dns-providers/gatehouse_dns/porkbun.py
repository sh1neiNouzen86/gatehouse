from __future__ import annotations

from gatehouse_shared.models import DNSRecord, OWNER_MARKER, Zone

from .base import DNSProvider, ProviderError


class PorkbunProvider(DNSProvider):
    def __init__(self, credential, transport=None):
        super().__init__(credential, transport=transport)
        parts = str(credential).split(':', 1)
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise ProviderError('invalid Porkbun credential format')
        self._apikey = parts[0]
        self._secret = parts[1]
        self._base = 'https://api.porkbun.com/api/json/v3'

    def _body(self, extra=None):
        body = {'apikey': self._apikey, 'secretapikey': self._secret}
        if extra:
            body.update(extra)
        return body

    async def _post(self, path, extra=None):
        return await self._request_json('POST', self._base + path, json=self._body(extra))

    def _check(self, data, action):
        if data.get('status') != 'SUCCESS':
            raise ProviderError('Porkbun ' + action + ' failed')

    async def validate_credentials(self) -> bool:
        try:
            data = await self._post('/ping')
        except ProviderError:
            return False
        return data.get('status') == 'SUCCESS'

    async def list_zones(self) -> list[Zone]:
        data = await self._post('/domain/listAll')
        self._check(data, 'list zones')
        return [Zone(id=str(d.get('domain')), name=str(d.get('domain'))) for d in data.get('domains') or []]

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

    async def _retrieve_raw(self, zone_id):
        data = await self._post('/dns/retrieve/' + str(zone_id))
        self._check(data, 'list records')
        return data.get('records') or []

    async def list_records(self, zone_id) -> list[DNSRecord]:
        raw_records = await self._retrieve_raw(zone_id)
        owned = set()
        for raw in raw_records:
            if raw.get('type') == 'TXT' and OWNER_MARKER in str(raw.get('content') or ''):
                companion_fqdn = self._fqdn(str(raw.get('name')), str(zone_id))
                if companion_fqdn.startswith('_gatehouse.'):
                    owned.add(companion_fqdn[len('_gatehouse.'):])
        out = []
        for raw in raw_records:
            fqdn = self._fqdn(str(raw.get('name')), str(zone_id))
            if fqdn.startswith('_gatehouse.'):
                continue
            out.append(DNSRecord(type=str(raw.get('type')), name=fqdn, content=str(raw.get('content')), ttl=int(raw.get('ttl') or 300), proxied=False, id=str(raw.get('id')) if raw.get('id') is not None else None, comment=OWNER_MARKER if fqdn in owned else None))
        return out

    async def create_record(self, zone_id, record) -> DNSRecord:
        rel = self._relative(record.name, str(zone_id))
        data = await self._post('/dns/create/' + str(zone_id), {'name': rel, 'type': record.type, 'content': record.content, 'ttl': record.ttl})
        self._check(data, 'create record')
        companion_rel = '_gatehouse.' + rel if rel != '@' else '_gatehouse'
        companion = await self._post('/dns/create/' + str(zone_id), {'name': companion_rel, 'type': 'TXT', 'content': OWNER_MARKER, 'ttl': 300})
        self._check(companion, 'create ownership record')
        new_id = data.get('id')
        return DNSRecord(type=record.type, name=record.name, content=record.content, ttl=record.ttl, proxied=False, id=str(new_id) if new_id is not None else None, comment=OWNER_MARKER)

    async def _find_raw(self, zone_id, record_id):
        raw_records = await self._retrieve_raw(zone_id)
        owned = set()
        for raw in raw_records:
            if raw.get('type') == 'TXT' and OWNER_MARKER in str(raw.get('content') or ''):
                companion_fqdn = self._fqdn(str(raw.get('name')), str(zone_id))
                if companion_fqdn.startswith('_gatehouse.'):
                    owned.add(companion_fqdn[len('_gatehouse.'):])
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
        data = await self._post('/dns/edit/' + str(zone_id) + '/' + str(record_id), {'name': rel, 'type': record.type, 'content': record.content, 'ttl': record.ttl})
        self._check(data, 'update record')
        return DNSRecord(type=record.type, name=record.name, content=record.content, ttl=record.ttl, proxied=False, id=str(record_id), comment=OWNER_MARKER)

    async def delete_record(self, zone_id, record_id) -> None:
        raw, fqdn = await self._require_owned(zone_id, record_id)
        data = await self._post('/dns/delete/' + str(zone_id) + '/' + str(record_id))
        self._check(data, 'delete record')
        try:
            raw_records = await self._retrieve_raw(zone_id)
            companion_fqdn = '_gatehouse.' + fqdn
            for companion in raw_records:
                if self._fqdn(str(companion.get('name')), str(zone_id)) == companion_fqdn:
                    await self._post('/dns/delete/' + str(zone_id) + '/' + str(companion.get('id')))
        except ProviderError:
            pass

    async def verify_record(self, zone_id, record) -> bool:
        records = await self.list_records(zone_id)
        return any(r.type == record.type and r.name == record.name and r.content == record.content for r in records)
