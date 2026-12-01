from __future__ import annotations

import json

from gatehouse_discovery.listeners import parse_ss
from gatehouse_discovery.tailscale import parse_tailscale_status


def test_parse_ss_extracts_address_port_and_process():
    q = chr(34)
    nl = chr(10)
    line = 'LISTEN 0 4096 127.0.0.1:8787 0.0.0.0:* users:((' + q + 'python' + q + ',pid=123,fd=5))'
    other = 'LISTEN 0 4096 127.0.0.1:53 0.0.0.0:*'
    listeners = parse_ss(line + nl + other + nl + 'ESTAB 0 0 127.0.0.1:1 127.0.0.1:2')
    assert len(listeners) == 2
    assert listeners[0].address == '127.0.0.1'
    assert listeners[0].port == 8787
    assert listeners[0].process == 'python'
    assert listeners[1].port == 53
    assert listeners[1].process == 'unknown'


def test_parse_tailscale_status_parses_self_and_peers():
    payload = {'Self': {'HostName': 'devbox', 'TailscaleIPs': ['100.64.0.10'], 'OS': 'linux', 'Online': True, 'LastSeen': '2026-12-01T00:00:00Z'}, 'Peer': {'k1': {'HostName': 'prodhost', 'TailscaleIPs': ['100.64.0.20'], 'OS': 'windows', 'Online': True, 'LastSeen': '2026-12-01T00:00:00Z'}}}
    nodes = parse_tailscale_status(json.dumps(payload))
    assert len(nodes) == 2
    assert nodes[0].hostname == 'devbox'
    assert nodes[0].ips == ['100.64.0.10']
    assert nodes[0].online is True
    assert nodes[1].hostname == 'prodhost'
    assert nodes[1].os == 'windows'
