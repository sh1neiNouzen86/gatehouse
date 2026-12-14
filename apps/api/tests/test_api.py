"""Behavior tests for the riskiest API guarantees. Everything runs against a temp data dir."""
import logging
import os

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

TOKEN = "test-api-token"
SECRET = "SUPERSECRETCREDENTIAL1234"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # keep a developer's .env out of the test
    monkeypatch.setenv("GATEHOUSE_API_TOKEN", TOKEN)
    monkeypatch.setenv("GATEHOUSE_AGENT_TOKEN", "test-agent-token")
    monkeypatch.setenv("GATEHOUSE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GATEHOUSE_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setenv("GATEHOUSE_TRAEFIK_DYNAMIC_DIR", str(tmp_path / "dynamic"))
    monkeypatch.setenv("GATEHOUSE_LIVE_DNS", "0")
    monkeypatch.setenv("GATEHOUSE_PROXY_ADDRESS", "100.64.0.1")
    monkeypatch.setenv("GATEHOUSE_HEALTH_INTERVAL", "0")  # no background probing in tests
    with TestClient(create_app(), headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        yield c


def seed(c, port=8080, protocol="http", name="whoami"):
    node = c.post("/api/v1/nodes", json={"name": "n1", "os": "linux", "address": "127.0.0.1", "kind": "agent"})
    node_id = node.json()["id"] if node.status_code == 201 else c.get("/api/v1/nodes").json()[0]["id"]
    svc = c.post("/api/v1/services", json={"name": name, "node_id": node_id, "port": port, "protocol": protocol, "source": "manual"})
    dns = c.post("/api/v1/dns-connections", json={"provider": "cloudflare", "label": "t", "credential": SECRET})
    dom = c.post("/api/v1/domains", json={"zone": "example.com", "dns_connection_id": dns.json()["id"]})
    return svc.json(), dom.json(), dns


def deploy(c, svc, dom, sub, access="private", ingress="tailscale"):
    return c.post("/api/v1/deployments", json={"service_id": svc["id"], "domain_id": dom["id"], "subdomain": sub, "ingress": ingress, "access": access})


def test_auth_is_required_and_health_is_open(client):
    anonymous = TestClient(client.app)
    assert anonymous.get("/health").json() == {"status": "ok"}
    assert anonymous.get("/api/v1/overview").status_code == 401
    assert anonymous.get("/api/v1/overview", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/v1/overview").status_code == 200
    # Username and password: set with the API token, then a session token works and ends on sign-out.
    assert anonymous.get("/api/v1/auth/state").json()["account"] is False
    assert anonymous.post("/api/v1/auth/account", json={"username": "owner", "password": "x" * 12}).status_code == 401
    assert client.post("/api/v1/auth/account", json={"username": "owner", "password": "correct horse battery"}).status_code == 200
    assert anonymous.post("/api/v1/auth/login", json={"username": "owner", "password": "wrong password!"}).status_code == 401
    session = anonymous.post("/api/v1/auth/login", json={"username": "owner", "password": "correct horse battery"}).json()["token"]
    as_owner = {"Authorization": f"Bearer {session}"}
    assert anonymous.get("/api/v1/overview", headers=as_owner).status_code == 200
    assert anonymous.post("/api/v1/auth/account", headers=as_owner, json={"username": "owner", "password": "another long one", "current_password": "nope"}).status_code == 403
    # OAuth: the client secret never comes back; a callback with an unknown state goes nowhere.
    added = client.post("/api/v1/auth/providers", json={"kind": "github", "label": "GitHub", "client_id": "cid", "client_secret": "canary-secret-value"})
    assert added.status_code == 201 and "canary-secret-value" not in client.get("/api/v1/auth/me").text
    back = anonymous.get("/api/v1/auth/oauth/callback?state=nope&code=abc", follow_redirects=False)
    assert back.status_code == 303 and back.headers["location"] == "/#oauth_error=expired"
    assert anonymous.post("/api/v1/auth/logout", headers=as_owner).json() == {"signed_out": True}
    assert anonymous.get("/api/v1/overview", headers=as_owner).status_code == 401


def test_new_services_are_private_and_sensitive_ones_are_never_published_publicly(client):
    svc, dom, _ = seed(client)
    assert svc["exposure"] == "private" and svc["classification"] == "safe"
    pg = client.post("/api/v1/services", json={"name": "db", "node_id": svc["node_id"], "port": 5432, "protocol": "tcp", "source": "manual"}).json()
    assert pg["classification"] == "sensitive" and pg["exposure"] == "private"
    refused = deploy(client, pg, dom, "db", access="public", ingress="direct")
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "validation_error"


def test_deployment_needs_approval_and_only_writes_owned_files(client, tmp_path):
    svc, dom, _ = seed(client)
    dep = deploy(client, svc, dom, "whoami").json()
    path = tmp_path / "dynamic" / f"gh-{dep['id']}.yml"
    assert client.post(f"/api/v1/deployments/{dep['id']}/apply").status_code == 409  # DRAFT
    assert client.post(f"/api/v1/deployments/{dep['id']}/validate").json()["state"] == "READY_FOR_APPROVAL"
    assert client.post(f"/api/v1/deployments/{dep['id']}/apply").status_code == 409  # not approved
    assert not path.exists()
    assert client.post(f"/api/v1/deployments/{dep['id']}/approve", json={"approved_by": "owner"}).json()["state"] == "APPROVED"
    assert client.post(f"/api/v1/deployments/{dep['id']}/apply").json()["state"] == "ACTIVE"
    assert path.read_text().startswith("# managed-by=gatehouse")
    assert "gh-private-only" in path.read_text()  # private routes carry the Tailscale allow-list
    # One live deployment per hostname: a published one blocks a second, a stale draft gives way to a new one.
    assert deploy(client, svc, dom, "whoami").status_code == 409
    other = deploy(client, svc, dom, "other").json()
    newer = deploy(client, svc, dom, "other").json()
    assert client.get(f"/api/v1/deployments/{other['id']}").json()["state"] == "CANCELLED" and newer["state"] == "DRAFT"
    assert client.post(f"/api/v1/deployments/{dep['id']}/disable").json()["state"] == "DISABLED"
    assert not path.exists()
    assert deploy(client, svc, dom, "whoami").status_code == 201  # free again once disabled


def test_domain_switch_moves_every_active_route_make_before_break(client, tmp_path):
    svc, dom, dns = seed(client)
    other = client.post("/api/v1/domains", json={"zone": "example.net", "dns_connection_id": dns.json()["id"]}).json()
    dep = deploy(client, svc, dom, "app").json()
    client.post(f"/api/v1/deployments/{dep['id']}/validate")
    client.post(f"/api/v1/deployments/{dep['id']}/approve", json={"approved_by": "owner"})
    assert client.post(f"/api/v1/deployments/{dep['id']}/apply").json()["state"] == "ACTIVE"
    body = {"to_domain_id": other["id"], "approved_by": "owner", "confirm_zone": "example.com"}
    assert client.post(f"/api/v1/domains/{dom['id']}/switch", json=body).status_code == 422  # wrong zone typed
    result = client.post(f"/api/v1/domains/{dom['id']}/switch", json={**body, "confirm_zone": "example.net"}).json()
    assert [(m["from"], m["to"]) for m in result["moved"]] == [("app.example.com", "app.example.net")] and result["failed"] == []
    assert client.get(f"/api/v1/deployments/{dep['id']}").json()["state"] == "DISABLED"
    assert not (tmp_path / "dynamic" / f"gh-{dep['id']}.yml").exists()
    assert (tmp_path / "dynamic" / f"gh-{result['moved'][0]['new_id']}.yml").exists()
    assert [d["hostname"] for d in client.get(f"/api/v1/domains/{other['id']}/routes").json()] == ["app.example.net"]


def test_credentials_never_leak_in_responses_or_logs(client, caplog):
    with caplog.at_level(logging.DEBUG):
        _, _, dns = seed(client)
        everything = [dns.text, client.get("/api/v1/dns-connections").text, client.get("/api/v1/audit").text, client.get("/api/v1/domains").text]
    assert dns.json()["credential_hint"] == "****1234"
    assert all(SECRET not in text for text in everything)
    assert SECRET not in caplog.text


def test_emergency_disable_removes_public_routes_and_everything_is_audited(client, tmp_path):
    svc, dom, _ = seed(client)
    dep = deploy(client, svc, dom, "pub", access="public", ingress="direct").json()
    client.post(f"/api/v1/deployments/{dep['id']}/validate")
    assert client.post(f"/api/v1/deployments/{dep['id']}/approve", json={"approved_by": "owner"}).status_code == 422  # no hostname typed
    client.post(f"/api/v1/deployments/{dep['id']}/approve", json={"approved_by": "owner", "confirm_hostname": dep["hostname"]})
    assert client.post(f"/api/v1/deployments/{dep['id']}/apply").json()["state"] == "ACTIVE"
    assert os.listdir(tmp_path / "dynamic")
    assert client.post("/api/v1/emergency/disable-public").json() == {"disabled": 1}
    assert os.listdir(tmp_path / "dynamic") == []
    assert client.get(f"/api/v1/deployments/{dep['id']}").json()["state"] == "DISABLED"
    actions = {e["action"] for e in client.get("/api/v1/audit").json()}
    assert len(actions) >= 4


def test_monitoring_reports_probe_and_traffic_data_and_metrics_need_auth(client):
    from datetime import datetime, timedelta, timezone

    from sqlalchemy.orm import Session

    from app.db import get_engine
    from app.models import ProbeSample, TrafficBucket

    svc, _, _ = seed(client)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with Session(bind=get_engine()) as db:
        db.add(ProbeSample(service_id=svc["id"], at=now - timedelta(minutes=2), up=True, status_code=200, total_ms=10.0, connect_ms=2.0, ttfb_ms=7.0))
        db.add(ProbeSample(service_id=svc["id"], at=now - timedelta(minutes=1), up=False, status_code=None, error="timeout"))
        db.add(TrafficBucket(service_id=svc["id"], minute=now.replace(second=0, microsecond=0), requests=10, errors=1, duration_sum_ms=100.0, duration_max_ms=30.0))
        db.commit()
    row = client.get("/api/v1/monitor/services?window=1h").json()[0]
    assert row["uptime_pct"] == 50.0 and row["probes"] == 2 and row["requests"] == 10 and row["error_rate_pct"] == 10.0
    assert client.get("/api/v1/monitor/services?window=2d").status_code == 422
    anonymous = TestClient(client.app)
    assert anonymous.get("/metrics").status_code == 401
    text = client.get("/metrics").text
    assert 'gatehouse_service_up{service="whoami"' in text and 'gatehouse_service_requests_1h{service="whoami"} 10' in text


def _provider_http(monkeypatch, handler):
    """Route every DNS-OAuth provider request through handler; nothing leaves the process."""
    import httpx

    from app import dns_provider_oauth
    monkeypatch.setattr(dns_provider_oauth, '_client', lambda transport=None: httpx.Client(transport=transport or httpx.MockTransport(handler)))


def _live_dns(monkeypatch, *, fail_verification=False, lose_write_response=False):
    """Exercise the real Cloudflare adapter over an in-process HTTP transport."""
    import json

    import httpx
    from app import dns_records
    from gatehouse_dns.registry import get_provider

    records, writes = [], []
    failed = False

    def handler(request):
        nonlocal failed
        path = request.url.path
        if request.method == 'GET' and path.endswith('/zones'):
            result = [{'id': 'zone', 'name': 'example.com'}]
        elif request.method == 'GET' and path.endswith('/dns_records'):
            if fail_verification and writes and not failed:
                failed = True
                return httpx.Response(503, json={'success': False})
            result = list(records)
        elif request.method == 'POST' and path.endswith('/dns_records'):
            result = {'id': 'record', **json.loads(request.content)}
            records.append(result)
            writes.append(result)
            if lose_write_response:
                raise httpx.ReadTimeout('write acknowledgement lost', request=request)
        elif request.method == 'GET' and path.endswith('/dns_records/record'):
            result = records[0]
        elif request.method == 'DELETE' and path.endswith('/dns_records/record'):
            records.clear()
            result = {'id': 'record'}
        else:
            raise AssertionError(f'unexpected provider request: {request.method} {path}')
        return httpx.Response(200, json={'success': True, 'result': result})

    monkeypatch.setattr(dns_records, 'get_provider', lambda name, credential, transport=None:
                        get_provider(name, credential, transport=httpx.MockTransport(handler)))
    monkeypatch.setenv('GATEHOUSE_LIVE_DNS', '1')
    monkeypatch.setenv('GATEHOUSE_PRIVATE_DNS', '1')
    monkeypatch.setenv('GATEHOUSE_PUBLIC_ADDRESS', '8.8.4.4')
    return records, writes


@pytest.mark.parametrize('access,subdomain,address,proxied', [
    ('private', 'penpot.bourbon', '100.64.0.1', False),
    ('public', 'penpot', '8.8.4.4', True),
])
def test_live_publish_writes_nested_private_and_public_dns_only_after_approval(
        client, tmp_path, monkeypatch, access, subdomain, address, proxied):
    svc, dom, _ = seed(client)
    records, writes = _live_dns(monkeypatch)
    dep = deploy(client, svc, dom, subdomain, access=access,
                 ingress='tailscale' if access == 'private' else 'direct').json()
    base = f"/api/v1/deployments/{dep['id']}"
    assert client.post(base + '/apply').status_code == 409
    assert client.post(base + '/validate').json()['state'] == 'READY_FOR_APPROVAL'
    assert not writes
    assert client.post(base + '/approve', json={
        'approved_by': 'owner', 'confirm_hostname': dep['hostname'],
    }).json()['state'] == 'APPROVED'
    assert not writes
    assert client.post(base + '/apply').json()['state'] == 'ACTIVE'
    assert len(records) == 1
    assert records[0]['name'] == subdomain + '.example.com'
    assert records[0]['content'] == address and records[0]['proxied'] is proxied
    assert (tmp_path / 'dynamic' / f"gh-{dep['id']}.yml").exists()
    assert client.post(base + '/disable').json()['state'] == 'DISABLED'
    assert not records


def test_live_private_dns_requires_explicit_opt_in(client, monkeypatch):
    svc, dom, _ = seed(client)
    _, writes = _live_dns(monkeypatch)
    monkeypatch.setenv('GATEHOUSE_PRIVATE_DNS', '0')
    dep = deploy(client, svc, dom, 'penpot.bourbon').json()
    result = client.post(f"/api/v1/deployments/{dep['id']}/validate").json()
    assert result['state'] == 'VALIDATION_FAILED'
    assert 'GATEHOUSE_PRIVATE_DNS=1' in ' '.join(result['errors'])
    assert not writes


@pytest.mark.parametrize('failure', ['readback', 'write_ack'])
def test_failed_dns_readback_removes_the_written_record_and_route(client, tmp_path, monkeypatch, failure):
    svc, dom, _ = seed(client)
    records, writes = _live_dns(monkeypatch, fail_verification=failure == 'readback',
                               lose_write_response=failure == 'write_ack')
    dep = deploy(client, svc, dom, 'penpot.bourbon').json()
    base = f"/api/v1/deployments/{dep['id']}"
    client.post(base + '/validate')
    client.post(base + '/approve', json={'approved_by': 'owner'})
    result = client.post(base + '/apply').json()
    assert result['state'] == 'APPLY_FAILED'
    assert writes and not records
    assert not (tmp_path / 'dynamic' / f"gh-{dep['id']}.yml").exists()


def test_failed_dns_publication_preserves_an_unowned_record(client, tmp_path, monkeypatch):
    svc, dom, _ = seed(client)
    records, writes = _live_dns(monkeypatch)
    existing = {'id': 'record', 'type': 'A', 'name': 'penpot.bourbon.example.com',
                'content': '100.64.0.9', 'proxied': False, 'ttl': 300, 'comment': 'owner-managed'}
    records.append(existing)
    dep = deploy(client, svc, dom, 'penpot.bourbon').json()
    base = f"/api/v1/deployments/{dep['id']}"
    client.post(base + '/validate')
    client.post(base + '/approve', json={'approved_by': 'owner'})
    assert client.post(base + '/apply').json()['state'] == 'APPLY_FAILED'
    assert records == [existing] and not writes
    assert not (tmp_path / 'dynamic' / f"gh-{dep['id']}.yml").exists()
    assert not any(event['action'] == 'dns.record_write_started'
                   for event in client.get('/api/v1/audit').json())


@pytest.mark.parametrize('access', ['private', 'public'])
def test_cluster_publish_writes_route_tls_and_dns(client, monkeypatch, access):
    import json

    import httpx
    from app import publish_k8s

    _, dom, _ = seed(client)
    node = client.post('/api/v1/nodes', json={
        'name': 'cluster', 'os': 'linux', 'address': '10.43.10.20', 'kind': 'discovery_only',
    }).json()
    svc = client.post('/api/v1/services', json={
        'name': 'penpot', 'node_id': node['id'], 'port': 80, 'protocol': 'http', 'source': 'manual',
    }).json()
    records, _ = _live_dns(monkeypatch)
    monkeypatch.setenv('GATEHOUSE_PUBLISHER', 'cluster')
    monkeypatch.setenv('GATEHOUSE_PUBLIC_ENTRYPOINT', 'public')
    monkeypatch.setenv('GATEHOUSE_PUBLIC_CERT_RESOLVER', 'cloudflare')
    monkeypatch.setenv('GATEHOUSE_PRIVATE_TLS_OPTION', 'own')
    monkeypatch.setattr(publish_k8s, 'enabled', lambda: True)
    objects = {}

    def handler(request):
        path = request.url.path
        if request.method == 'PATCH':
            objects[path] = json.loads(request.content)
            return httpx.Response(201, json=objects[path])
        if request.method == 'GET':
            return httpx.Response(200, json=objects[path]) if path in objects else httpx.Response(404)
        if request.method == 'DELETE':
            objects.pop(path, None)
            return httpx.Response(200, json={})
        raise AssertionError(f'unexpected Kubernetes request: {request.method} {path}')

    monkeypatch.setattr(publish_k8s, '_client', lambda transport=None: httpx.Client(
        base_url='https://kubernetes.invalid', transport=httpx.MockTransport(handler)))
    dep = deploy(client, svc, dom, 'penpot.bourbon' if access == 'private' else 'penpot',
                 access=access, ingress='tailscale' if access == 'private' else 'direct').json()
    base = f"/api/v1/deployments/{dep['id']}"
    assert client.post(base + '/validate').json()['state'] == 'READY_FOR_APPROVAL'
    client.post(base + '/approve', json={'approved_by': 'owner', 'reviewed': True,
                                       'confirm_hostname': dep['hostname']})
    assert not objects and not records
    assert client.post(base + '/apply').json()['state'] == 'ACTIVE'
    route = next(obj['spec'] for obj in objects.values() if obj['kind'] == 'IngressRoute')
    assert route['entryPoints'] == ['websecure' if access == 'private' else 'public']
    assert route['tls']['certResolver'] == 'cloudflare'
    assert route['routes'][0]['match'] == 'Host(`' + dep['hostname'] + '`)'
    assert bool(route['routes'][0].get('middlewares')) is (access == 'private')
    assert records[0]['proxied'] is (access == 'public')
    assert client.post(base + '/disable').json()['state'] == 'DISABLED'
    assert not records
    assert all(obj['kind'] == 'TLSOption' for obj in objects.values())  # shared TLS options are retained


def test_dns_oauth_client_crud_never_leaks_secret(client, monkeypatch):
    anonymous = TestClient(client.app)
    assert anonymous.get('/api/v1/dns-connections/oauth/clients').status_code == 401
    secret = 'cf-secret-canary-9876'
    client_id = 'cf-client-1234'
    created = client.post('/api/v1/dns-connections/oauth/clients', json={'provider': 'cloudflare', 'label': 'CF', 'client_id': client_id, 'client_secret': secret, 'scopes': ['zone.read', 'dns.write']})
    assert created.status_code == 201
    body = created.json()
    assert body['provider'] == 'cloudflare'
    assert body['label'] == 'CF'
    assert body['client_id_hint'] == '***1234'
    assert body['has_secret'] is True
    assert body['scopes'] == ['zone.read', 'dns.write']
    assert secret not in created.text
    assert client_id not in created.text
    listed = client.get('/api/v1/dns-connections/oauth/clients')
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert secret not in listed.text
    assert client_id not in listed.text
    assert client.delete('/api/v1/dns-connections/oauth/clients/' + body['id']).json() == {'deleted': True}
    assert client.get('/api/v1/dns-connections/oauth/clients').json() == []
    assert client.delete('/api/v1/dns-connections/oauth/clients/' + body['id']).status_code == 404
    # DigitalOcean without a client id: Gatehouse registers a public client itself, and the registration token stays hidden.
    import httpx
    registered = []

    def register(request):
        registered.append(request.url.path)
        return httpx.Response(201, json={'client_id': 'do-registered-4242', 'registration_access_token': 'reg-canary-token'})
    _provider_http(monkeypatch, register)
    do = client.post('/api/v1/dns-connections/oauth/clients', json={'provider': 'digitalocean', 'label': 'DO', 'scopes': ['domain:read', 'domain:update']})
    assert do.status_code == 201 and registered == ['/v1/oauth/register']
    assert do.json()['client_id_hint'] == '***4242' and do.json()['has_secret'] is False
    audit_text = client.get('/api/v1/audit').text
    assert 'dns_oauth_client.create' in audit_text
    for canary in (secret, 'reg-canary-token'):
        assert canary not in audit_text and canary not in do.text


def test_dns_oauth_client_validation_and_token_refresh(client):
    assert client.post('/api/v1/dns-connections/oauth/clients', json={'provider': 'cloudflare', 'label': 'CF', 'scopes': ['zone.read']}).status_code == 400
    assert client.post('/api/v1/dns-connections/oauth/clients', json={'provider': 'cloudflare', 'label': 'CF', 'client_id': 'cf-client-1234', 'scopes': ['s' + str(n) for n in range(11)]}).status_code == 400
    assert client.post('/api/v1/dns-connections/oauth/clients', json={'provider': 'cloudflare', 'label': 'CF', 'client_id': 'cf-client-1234', 'scopes': ['x' * 129]}).status_code == 400
    assert client.get('/api/v1/dns-connections/oauth/clients').json() == []
    # An expired OAuth credential is refreshed once on use, then reused; a refused refresh fails closed.
    import json

    import httpx
    from sqlalchemy.orm import Session

    from app import dns_ops, dns_provider_oauth
    from app.db import get_engine
    from app.models import DnsConnection
    from app.security import encrypt_credential
    calls = []

    def refreshed(request):
        calls.append(request.url.path)
        assert 'old-refresh' in request.content.decode()
        return httpx.Response(200, json={'access_token': 'new-access', 'refresh_token': 'new-refresh', 'expires_in': 3600})

    def stored(status):
        envelope = dns_provider_oauth.make_envelope({'access_token': 'old-access', 'refresh_token': 'old-refresh', 'expires_in': 3600}, 'cloudflare', client_id='cf-client-1234')
        envelope['expires_at'] = 0
        return DnsConnection(provider='cloudflare', label='r', credential_encrypted=encrypt_credential(json.dumps(envelope)), status=status)
    with Session(get_engine()) as db:
        good, bad = stored('valid'), stored('valid')
        db.add_all([good, bad])
        db.commit()
        assert dns_ops.read_credential(good, transport=httpx.MockTransport(refreshed)) == 'new-access'
        assert dns_ops.read_credential(good, transport=httpx.MockTransport(refreshed)) == 'new-access'
        assert calls == ['/oauth2/token']
        with pytest.raises(dns_ops.CredentialUnreadable):
            dns_ops.read_credential(bad, transport=httpx.MockTransport(lambda request: httpx.Response(400, json={'error': 'invalid_grant'})))
        db.refresh(bad)
        assert bad.status == 'invalid'


def test_dns_oauth_one_click_sign_in_is_bound_to_the_browser(client, monkeypatch):
    created = client.post('/api/v1/dns-connections/oauth/clients', json={'provider': 'cloudflare', 'label': 'CF', 'client_id': 'cf-client-5678', 'client_secret': 'cf-secret-canary-5678', 'scopes': ['zone.read']})
    assert created.status_code == 201
    oauth_id = created.json()['id']
    key = 'b' * 32
    assert client.post('/api/v1/dns-connections/oauth/start', json={'oauth_client_id': 'no-such-client', 'label': 'CF', 'browser_key': key}).status_code == 404
    assert client.post('/api/v1/dns-connections/oauth/start', json={'oauth_client_id': oauth_id, 'label': 'CF', 'browser_key': 'short'}).status_code == 422
    started = client.post('/api/v1/dns-connections/oauth/start', json={'oauth_client_id': oauth_id, 'label': 'CF', 'browser_key': key})
    assert started.status_code == 200
    url = started.json()['url']
    assert url.startswith('https://')
    assert 'response_type=code' in url
    assert 'code_challenge_method=S256' in url
    assert 'cf-secret-canary-5678' not in started.text
    assert key not in url
    assert client.post('/api/v1/dns-connections/oauth/finish', json={'ticket': 'no-such-ticket', 'browser_key': key}).status_code == 401
    assert client.post('/api/v1/dns-connections/oauth/finish', json={'ticket': 'no-such-ticket', 'browser_key': 'short'}).status_code == 422
    # Full one-click round trip against a fake token endpoint: the ticket only works for the browser that started it.
    from urllib.parse import parse_qs, urlsplit

    import httpx

    def token(request):
        assert request.url.path == '/oauth2/token' and 'code=c1canary' in request.content.decode()
        return httpx.Response(200, json={'access_token': 'access-canary', 'refresh_token': 'refresh-canary', 'expires_in': 3600})
    _provider_http(monkeypatch, token)
    anonymous = TestClient(client.app)

    def sign_in():
        url = client.post('/api/v1/dns-connections/oauth/start', json={'oauth_client_id': oauth_id, 'label': 'CF', 'browser_key': key}).json()['url']
        state = parse_qs(urlsplit(url).query)['state'][0]
        back = anonymous.get('/api/v1/auth/oauth/callback/cloudflare', params={'state': state, 'code': 'c1canary'}, follow_redirects=False)
        location = back.headers['location']
        assert back.status_code == 303 and '#dns_oauth=' in location and 'c1canary' not in location
        return location.split('#dns_oauth=')[1]
    assert client.post('/api/v1/dns-connections/oauth/finish', json={'ticket': sign_in(), 'browser_key': 'c' * 32}).status_code == 401
    done = client.post('/api/v1/dns-connections/oauth/finish', json={'ticket': sign_in(), 'browser_key': key})
    assert done.status_code == 201 and done.json()['credential_hint'] == '****'
    seen = done.text + client.get('/api/v1/dns-connections').text + client.get('/api/v1/audit').text
    for canary in ('c1canary', 'access-canary', 'refresh-canary', 'cf-secret-canary-5678'):
        assert canary not in seen


TUNNEL_ID = '11111111-1111-4111-8111-111111111111'
TUNNEL_CANARY = 'tunnel-token-canary-77'


def _cloudflare_http(monkeypatch, handler):
    """Route every Cloudflare Outside request through handler; nothing leaves the process. Only cloudflare_outside
    is wrapped, so the DNS provider adapter keeps its own transport."""
    import httpx

    from app import cloudflare_outside
    real_call = cloudflare_outside._call

    async def call(method, path, token, *, body=None, transport=None):
        return await real_call(method, path, token, body=body, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(cloudflare_outside, '_call', call)


def _tunnel_cf(monkeypatch, existing=None, canary=TUNNEL_CANARY):
    """A Cloudflare stand-in for the tunnel API. Returns state to assert on."""
    import json

    import httpx
    state = {'posts': [], 'config': {'config': {'ingress': [{'service': 'http_status:404'}]}, 'source': 'cloudflare'},
             'tunnels': list(existing or []), 'canary': canary}

    def handler(request):
        path = request.url.path
        if request.method == 'GET' and path.endswith('/zones'):
            result = [{'id': 'zone-1', 'name': 'example.com', 'account': {'id': 'acct-1'}}]
        elif request.method == 'GET' and path.endswith('/token') and '/cfd_tunnel/' in path:
            result = canary
        elif request.method == 'GET' and '/configurations' in path:
            result = state['config']
        elif request.method == 'PUT' and '/configurations' in path:
            state['config'] = json.loads(request.content)
            result = {'config': state['config']['config'], 'source': 'cloudflare'}
        elif request.method == 'GET' and path.endswith('/cfd_tunnel'):
            result = state['tunnels']
        elif request.method == 'POST' and path.endswith('/cfd_tunnel'):
            state['posts'].append(json.loads(request.content))
            created = {'id': TUNNEL_ID, 'name': json.loads(request.content)['name'], 'config_src': 'cloudflare', 'remote_config': True}
            state['tunnels'].append(created)
            result = created
        else:
            raise AssertionError(f'unexpected Cloudflare request: {request.method} {path}')
        return httpx.Response(200, json={'success': True, 'result': result})

    _cloudflare_http(monkeypatch, handler)
    return state


def _cluster_objects(monkeypatch):
    import json

    import httpx
    from app import publish_k8s

    objects = {}

    def handler(request):
        path = request.url.path
        if request.method == 'PATCH':
            objects[path] = json.loads(request.content)
            return httpx.Response(201, json=objects[path])
        if request.method == 'GET':
            return httpx.Response(200, json=objects[path]) if path in objects else httpx.Response(404)
        if request.method == 'DELETE':
            objects.pop(path, None)
            return httpx.Response(200, json={})
        raise AssertionError(f'unexpected Kubernetes request: {request.method} {path}')

    monkeypatch.setattr(publish_k8s, '_client', lambda transport=None: httpx.Client(
        base_url='https://kubernetes.invalid', transport=httpx.MockTransport(handler)))
    return objects


def _tunnel_setup(client, monkeypatch):
    from app import publish_k8s

    _, dom, _ = seed(client)
    node = client.post('/api/v1/nodes', json={'name': 'bourbon', 'os': 'linux', 'address': '10.43.10.20', 'kind': 'discovery_only'}).json()
    svc = client.post('/api/v1/services', json={'name': 'penpot', 'node_id': node['id'], 'port': 80, 'protocol': 'http', 'source': 'manual'}).json()
    records, _ = _live_dns(monkeypatch)
    monkeypatch.setenv('GATEHOUSE_MANAGE_CLOUDFLARE', '1')
    monkeypatch.setenv('GATEHOUSE_TUNNEL_NAME', 'gatehouse-bourbon')
    monkeypatch.setenv('GATEHOUSE_TUNNEL_ORIGIN', 'https://10.43.10.20:443')
    monkeypatch.setenv('GATEHOUSE_PUBLISHER', 'cluster')
    monkeypatch.setattr(publish_k8s, 'enabled', lambda: True)
    objects = _cluster_objects(monkeypatch)
    dep = deploy(client, svc, dom, 'penpot', access='public', ingress='tunnel').json()
    base = f"/api/v1/deployments/{dep['id']}"
    assert client.post(base + '/validate').json()['state'] == 'READY_FOR_APPROVAL'
    client.post(base + '/approve', json={'approved_by': 'owner', 'reviewed': False, 'confirm_hostname': dep['hostname']})
    return records, objects, base


def test_tunnel_publish_creates_the_tunnel_connector_and_dns(client, monkeypatch):
    import json

    records, objects, base = _tunnel_setup(client, monkeypatch)
    cf = _tunnel_cf(monkeypatch)
    canary = cf['canary']
    applied = client.post(base + '/apply')
    assert applied.status_code == 200 and applied.json()['state'] == 'ACTIVE'
    assert cf['posts'] == [{'name': 'gatehouse-bourbon', 'config_src': 'cloudflare'}]
    secrets = [obj for obj in objects.values() if obj['kind'] == 'Secret']
    deployments = [obj for obj in objects.values() if obj['kind'] == 'Deployment']
    assert len(secrets) == 1 and len(deployments) == 1
    assert secrets[0]['metadata']['labels']['app.kubernetes.io/managed-by'] == 'gatehouse'
    assert secrets[0]['stringData']['tunnel-token'] == canary
    container = deployments[0]['spec']['template']['spec']['containers'][0]
    assert container['image'] == 'cloudflare/cloudflared:latest'
    assert container['args'] == ['tunnel', '--no-autoupdate', 'run', '--token', '$(TUNNEL_TOKEN)']
    assert container['env'][0]['valueFrom']['secretKeyRef'] == {'name': 'gatehouse-cloudflared-token', 'key': 'tunnel-token'}
    rules = cf['config']['config']['ingress']
    assert any(rule.get('hostname') == 'penpot.example.com' and rule.get('service') == 'https://10.43.10.20:443' for rule in rules)
    assert records and records[0]['type'] == 'CNAME' and records[0]['name'] == 'penpot.example.com'
    assert records[0]['content'] == TUNNEL_ID + '.cfargotunnel.com'
    # The token only lives in the cluster Secret: never in a response, an audit record, or a route object.
    assert canary not in applied.text + client.get('/api/v1/audit').text
    assert all(canary not in json.dumps(obj) for obj in objects.values() if obj['kind'] != 'Secret')


def test_tunnel_publish_reuses_an_existing_remote_tunnel(client, monkeypatch):
    records, objects, base = _tunnel_setup(client, monkeypatch)
    existing = [{'id': '22222222-2222-4222-8222-222222222222', 'name': 'gatehouse-bourbon', 'config_src': 'cloudflare'}]
    cf = _tunnel_cf(monkeypatch, existing=existing)
    applied = client.post(base + '/apply')
    assert applied.status_code == 200 and applied.json()['state'] == 'ACTIVE'
    assert cf['posts'] == []  # reused, not created
    assert records and records[0]['content'] == '22222222-2222-4222-8222-222222222222.cfargotunnel.com'
    assert any(obj['kind'] == 'Deployment' for obj in objects.values())


def test_tunnel_publish_refuses_a_machine_configured_tunnel(client, monkeypatch):
    records, objects, base = _tunnel_setup(client, monkeypatch)
    cf = _tunnel_cf(monkeypatch, existing=[{'id': '33333333-3333-4333-8333-333333333333', 'name': 'gatehouse-bourbon', 'config_src': 'local'}])
    applied = client.post(base + '/apply')
    assert applied.status_code == 200 and applied.json()['state'] == 'APPLY_FAILED'
    assert any('configured on a machine' in error for error in applied.json()['errors'])
    assert cf['posts'] == []
    assert not records
    assert all(obj['kind'] != 'Secret' and obj['kind'] != 'Deployment' for obj in objects.values())


def test_tunnel_connector_endpoint_reports_state(client, monkeypatch):
    import httpx

    from app import publish_k8s
    monkeypatch.setattr(publish_k8s, '_client', lambda transport=None: httpx.Client(
        base_url='https://kubernetes.invalid', transport=httpx.MockTransport(lambda request: httpx.Response(404))))
    anonymous = TestClient(client.app)
    assert anonymous.get('/api/v1/ingress/tunnel/connector').status_code == 401
    off = client.get('/api/v1/ingress/tunnel/connector').json()
    assert off == {'configured': False, 'name': 'gatehouse-cloudflared', 'present': False, 'ready': 0}
    monkeypatch.setenv('GATEHOUSE_TUNNEL_NAME', 'gatehouse-bourbon')
    on = client.get('/api/v1/ingress/tunnel/connector').json()
    assert on == {'configured': True, 'name': 'gatehouse-cloudflared', 'present': False, 'ready': 0}
