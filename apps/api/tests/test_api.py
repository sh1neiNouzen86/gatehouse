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
