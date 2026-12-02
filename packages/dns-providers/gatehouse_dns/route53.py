"""Route 53 adapter. AWS Signature V4 is implemented by hand. Its output matched the signature in AWS's published IAM example once, by an inline check on 2026-12-02; there is no saved test, and it has never signed a real Route 53 request."""
from __future__ import annotations

import hashlib
import hmac
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import quote
from xml.sax.saxutils import escape as _xml_escape

import httpx

from gatehouse_shared.models import DNSRecord, OWNER_MARKER, Zone

from .base import DNSProvider, ProviderError


def _hmac_sha256(key, msg):
    return hmac.new(key, msg.encode('utf-8'), hashlib.sha256).digest()


def _get_signature_key(secret, date_stamp, region, service):
    k_date = _hmac_sha256(('AWS4' + secret).encode('utf-8'), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    return _hmac_sha256(k_service, 'aws4_request')


def _canonical_query_string(query_params):
    parts = []
    for key in sorted(query_params.keys()):
        parts.append(quote(str(key), safe='-_.~') + '=' + quote(str(query_params[key]), safe='-_.~'))
    return '&'.join(parts)


def _signed_headers(method, path, query_params, body, access_key, secret, service='route53', region='us-east-1', host='route53.amazonaws.com', now=None, extra_headers=None):
    if now is None:
        now = datetime.now(timezone.utc)
    amz_date = now.strftime('%Y%m%dT%H%M%SZ')
    date_stamp = now.strftime('%Y%m%d')
    payload_hash = hashlib.sha256(body or b'').hexdigest()
    canonical_uri = quote(path, safe='/-_.~')
    canonical_query = _canonical_query_string(query_params or {})
    headers = {'host': host, 'x-amz-date': amz_date}
    if extra_headers:
        for k, v in extra_headers.items():
            headers[str(k).lower()] = v
    if body and 'content-type' not in headers:
        headers['content-type'] = 'application/xml'
    signed_header_names = ';'.join(sorted(headers.keys()))
    canonical_headers = ''.join(k + ':' + headers[k].strip() + chr(10) for k in sorted(headers.keys()))
    canonical_request = method + chr(10) + canonical_uri + chr(10) + canonical_query + chr(10) + canonical_headers + chr(10) + signed_header_names + chr(10) + payload_hash
    scope = date_stamp + '/' + region + '/' + service + '/aws4_request'
    string_to_sign = chr(10).join(['AWS4-HMAC-SHA256', amz_date, scope, hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()])
    signing_key = _get_signature_key(secret, date_stamp, region, service)
    signature = hmac.new(signing_key, string_to_sign.encode('utf-8'), hashlib.sha256).hexdigest()
    authorization = 'AWS4-HMAC-SHA256 Credential=' + access_key + '/' + scope + ', SignedHeaders=' + signed_header_names + ', Signature=' + signature
    out = {'X-Amz-Date': amz_date, 'Authorization': authorization}
    if 'content-type' in headers:
        out['Content-Type'] = headers['content-type']
    return out


def _local(tag):
    return tag.rsplit('}', 1)[-1] if '}' in tag else tag


def _child_text(el, name):
    for child in el:
        if _local(child.tag) == name:
            return child.text or ''
    return ''


_MAX_PAGES = 100


def _next_rrset_query(root):
    name = _child_text(root, 'NextRecordName')
    rtype = _child_text(root, 'NextRecordType')
    if not name or not rtype:
        return None
    query = {'name': name, 'type': rtype}
    identifier = _child_text(root, 'NextRecordIdentifier')
    if identifier:
        query['identifier'] = identifier
    return query


class Route53Provider(DNSProvider):
    def __init__(self, credential, transport=None):
        super().__init__(credential, transport=transport)
        parts = str(credential).split(':', 1)
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise ProviderError('invalid Route53 credential format')
        self._access_key = parts[0]
        self._secret = parts[1]
        self._host = 'route53.amazonaws.com'
        self._base = 'https://route53.amazonaws.com'

    async def _request(self, method, path, query=None, body=None):
        url = self._base + path
        if query:
            url = url + '?' + _canonical_query_string(query)
        headers = _signed_headers(method, path, query, body, self._access_key, self._secret, service='route53', region='us-east-1', host=self._host)
        async with httpx.AsyncClient(transport=self._transport, timeout=30.0) as client:
            try:
                resp = await client.request(method, url, headers=headers, content=body)
            except httpx.HTTPError as exc:
                raise ProviderError('request failed: ' + type(exc).__name__) from exc
        if resp.status_code >= 400:
            raise ProviderError('Route53 request failed with status ' + str(resp.status_code))
        if not resp.text.strip():
            return None
        try:
            return ET.fromstring(resp.text)
        except ET.ParseError:
            raise ProviderError('invalid XML response from Route53') from None

    async def _get_all(self, path, next_query):
        """Every page of a list response. Route 53 returns 100 items per call and sets IsTruncated; next_query turns the response into the query for the next page."""
        roots = []
        query = None
        for _ in range(_MAX_PAGES):
            root = await self._request('GET', path, query)
            if root is None:
                return roots
            roots.append(root)
            if _child_text(root, 'IsTruncated').lower() != 'true':
                return roots
            query = next_query(root)
            if not query:
                return roots
        raise ProviderError('Route53 request failed: too many pages')

    async def validate_credentials(self) -> bool:
        try:
            await self._request('GET', '/2013-04-01/hostedzone')
        except ProviderError:
            return False
        return True

    async def list_zones(self) -> list[Zone]:
        roots = await self._get_all('/2013-04-01/hostedzone', lambda root: {'marker': _child_text(root, 'NextMarker')} if _child_text(root, 'NextMarker') else None)
        zones = []
        for root in roots:
            for el in root.iter():
                if _local(el.tag) != 'HostedZone':
                    continue
                zone_id = _child_text(el, 'Id').replace('/hostedzone/', '')
                name = _child_text(el, 'Name').rstrip('.')
                if zone_id and name:
                    zones.append(Zone(id=str(zone_id), name=str(name)))
        return zones

    async def list_records(self, zone_id) -> list[DNSRecord]:
        roots = await self._get_all('/2013-04-01/hostedzone/' + str(zone_id) + '/rrset', _next_rrset_query)
        rrsets = [el for root in roots for el in root.iter() if _local(el.tag) == 'ResourceRecordSet']
        out = []
        owned = set()
        for el in rrsets:
            name = _child_text(el, 'Name').rstrip('.')
            if _child_text(el, 'Type') != 'TXT' or not name.startswith('_gatehouse.'):
                continue
            for sub in el.iter():
                if _local(sub.tag) != 'ResourceRecord':
                    continue
                content = _child_text(sub, 'Value')
                if len(content) >= 2 and content.startswith(chr(34)) and content.endswith(chr(34)):
                    content = content[1:-1]
                if OWNER_MARKER in content:
                    owned.add(name[len('_gatehouse.'):])
        for el in rrsets:
            name = _child_text(el, 'Name').rstrip('.')
            rtype = _child_text(el, 'Type')
            try:
                ttl = int(_child_text(el, 'TTL') or 300)
            except ValueError:
                ttl = 300
            for sub in el.iter():
                if _local(sub.tag) != 'ResourceRecord':
                    continue
                content = _child_text(sub, 'Value')
                if rtype == 'TXT' and len(content) >= 2 and content.startswith(chr(34)) and content.endswith(chr(34)):
                    content = content[1:-1]
                if name.startswith('_gatehouse.'):
                    continue
                out.append(DNSRecord(type=str(rtype), name=str(name), content=str(content), ttl=ttl, proxied=False, id=str(name) + '|' + str(rtype) + '|' + str(content), comment=OWNER_MARKER if name in owned else None))
        return out

    def _change_body(self, action, record):
        fqdn = record.name if record.name.endswith('.') else record.name + '.'
        if record.type == 'TXT':
            value = chr(34) + _xml_escape(record.content) + chr(34)
        else:
            value = _xml_escape(record.content)
        parts = []
        parts.append('<ChangeResourceRecordSetsRequest xmlns=' + chr(39) + 'https://route53.amazonaws.com/doc/2013-04-01/' + chr(39) + '>')
        parts.append('<ChangeBatch><Changes><Change><Action>' + action + '</Action>')
        parts.append('<ResourceRecordSet><Name>' + _xml_escape(fqdn) + '</Name><Type>' + _xml_escape(record.type) + '</Type><TTL>' + str(record.ttl) + '</TTL>')
        parts.append('<ResourceRecords><ResourceRecord><Value>' + value + '</Value></ResourceRecord></ResourceRecords>')
        parts.append('</ResourceRecordSet></Change></Changes></ChangeBatch></ChangeResourceRecordSetsRequest>')
        return ''.join(parts).encode('utf-8')

    async def _change(self, zone_id, action, record):
        body = self._change_body(action, record)
        await self._request('POST', '/2013-04-01/hostedzone/' + str(zone_id) + '/rrset', body=body)

    def _companion(self, record):
        return DNSRecord(type='TXT', name='_gatehouse.' + str(record.name).rstrip('.'), content=OWNER_MARKER, ttl=300, proxied=False, id=None, comment=OWNER_MARKER)

    def _resolve(self, records, record_id):
        for r in records:
            if r.id == str(record_id):
                return r
        for r in records:
            if r.name == str(record_id):
                return r
        return None

    async def _require_owned(self, zone_id, record_id, record=None):
        records = await self.list_records(zone_id)
        target = self._resolve(records, record_id)
        if target is None and record is not None:
            for r in records:
                if r.name == str(record.name).rstrip('.') and r.type == record.type:
                    target = r
                    break
        if target is None:
            raise ProviderError('record not found')
        if target.comment != OWNER_MARKER:
            raise ProviderError('refusing to modify record not owned by Gatehouse')
        return target

    async def create_record(self, zone_id, record) -> DNSRecord:
        records = await self.list_records(zone_id)
        for r in records:
            if r.name == str(record.name).rstrip('.') and r.type == record.type and r.comment != OWNER_MARKER:
                raise ProviderError('refusing to modify record not owned by Gatehouse')
        await self._change(zone_id, 'CREATE', record)
        await self._change(zone_id, 'CREATE', self._companion(record))
        return DNSRecord(type=record.type, name=record.name, content=record.content, ttl=record.ttl, proxied=False, id=str(record.name) + '|' + str(record.type) + '|' + str(record.content), comment=OWNER_MARKER)

    async def update_record(self, zone_id, record_id, record) -> DNSRecord:
        await self._require_owned(zone_id, record_id, record)
        await self._change(zone_id, 'UPSERT', record)
        return DNSRecord(type=record.type, name=record.name, content=record.content, ttl=record.ttl, proxied=False, id=str(record.name) + '|' + str(record.type) + '|' + str(record.content), comment=OWNER_MARKER)

    async def delete_record(self, zone_id, record_id) -> None:
        target = await self._require_owned(zone_id, record_id)
        await self._change(zone_id, 'DELETE', target)
        try:
            await self._change(zone_id, 'DELETE', self._companion(target))
        except ProviderError:
            pass

    async def verify_record(self, zone_id, record) -> bool:
        records = await self.list_records(zone_id)
        return any(r.type == record.type and r.name == record.name and r.content == record.content for r in records)
