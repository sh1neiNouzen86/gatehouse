from __future__ import annotations

import httpx


def send_heartbeat(base_url: str, token: str, node_name: str, services: list[dict], transport=None, tailscale_ip: str | None = None) -> dict:
    url = base_url.rstrip('/') + '/api/v1/agent/heartbeat'
    payload_services = []
    for service in services:
        payload_services.append({'name': service['name'], 'port': service['port'], 'protocol': service['protocol'], 'source': service['source']})
    payload = {'node_name': node_name, 'services': payload_services}
    if tailscale_ip:
        payload['tailscale_ip'] = tailscale_ip
    headers = {'Authorization': 'Bearer ' + token}
    with httpx.Client(timeout=10.0, transport=transport) as client:
        response = client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        return response.json()
