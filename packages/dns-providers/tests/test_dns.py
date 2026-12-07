import json

import httpx
import pytest

from gatehouse_dns.base import ProviderError
from gatehouse_dns.registry import get_provider
from gatehouse_shared.models import DNSRecord, OWNER_MARKER


async def test_cloudflare_create_sets_marker_and_delete_unowned_raises():
    def handler(request):
        if request.method == 'POST' and request.url.path.endswith('/dns_records'):
            body = json.loads(request.content.decode())
            assert body['comment'] == OWNER_MARKER
            return httpx.Response(200, json={'success': True, 'result': {'id': 'r1', 'type': 'A', 'name': 'a.example.com', 'content': '1.2.3.4', 'ttl': 300, 'proxied': False, 'comment': OWNER_MARKER}})
        if request.method == 'GET' and request.url.path.endswith('/dns_records/r2'):
            return httpx.Response(200, json={'success': True, 'result': {'id': 'r2', 'type': 'A', 'name': 'b.example.com', 'content': '5.6.7.8', 'ttl': 300, 'proxied': False, 'comment': 'someone else'}})
        raise AssertionError('unexpected request ' + request.method + ' ' + str(request.url))
    provider = get_provider('cloudflare', 'cf-token-123', transport=httpx.MockTransport(handler))
    created = await provider.create_record('z1', DNSRecord(type='A', name='a.example.com', content='1.2.3.4'))
    assert created.id == 'r1'
    assert created.comment == OWNER_MARKER
    with pytest.raises(ProviderError):
        await provider.delete_record('z1', 'r2')


async def test_porkbun_list_parses_and_errors_hide_credentials():
    def handler(request):
        body = json.loads(request.content.decode()) if request.content else {}
        assert body.get('apikey') == 'api-key-123'
        assert body.get('secretapikey') == 'secret-key-123'
        if request.url.path.endswith('/dns/retrieve/example.com'):
            return httpx.Response(200, json={'status': 'SUCCESS', 'records': [{'id': '1', 'name': 'www', 'type': 'A', 'content': '1.2.3.4', 'ttl': 300}, {'id': '2', 'name': '_gatehouse.www', 'type': 'TXT', 'content': OWNER_MARKER, 'ttl': 300}]})
        raise AssertionError('unexpected request ' + request.method + ' ' + str(request.url))
    provider = get_provider('porkbun', 'api-key-123:secret-key-123', transport=httpx.MockTransport(handler))
    records = await provider.list_records('example.com')
    assert len(records) == 1
    assert records[0].name == 'www.example.com'
    assert records[0].content == '1.2.3.4'
    assert records[0].comment == OWNER_MARKER
    failing = get_provider('porkbun', 'api-key-123:secret-key-123', transport=httpx.MockTransport(lambda request: httpx.Response(500, json={'status': 'ERROR'})))
    with pytest.raises(ProviderError) as excinfo:
        await failing.list_zones()
    assert 'api-key-123' not in str(excinfo.value)
    assert 'secret-key-123' not in str(excinfo.value)
