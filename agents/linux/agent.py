from __future__ import annotations

import argparse
import os
import socket
import time

from common.client import send_heartbeat
from gatehouse_discovery.detect import detect_protocol
from gatehouse_discovery.docker import collect_docker
from gatehouse_discovery.inventory import build_inventory
from gatehouse_discovery.listeners import collect_listeners
from gatehouse_discovery.tailscale import self_tailnet_ip


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, '') or default)
    except ValueError:
        return default


def run_cycle(base_url: str, token: str, node_name: str) -> dict:
    listeners, listener_warning = collect_listeners()
    docker_services, docker_warning = collect_docker()
    inventory = build_inventory(listeners, docker_services, detect=detect_protocol)
    warnings = [w for w in (listener_warning, docker_warning) if w]
    accepted = None
    if token:
        try:
            result = send_heartbeat(base_url, token, node_name, inventory, tailscale_ip=self_tailnet_ip())
            accepted = result.get('accepted')
        except Exception as exc:
            warnings.append('heartbeat failed: ' + str(exc))
    else:
        warnings.append('no GATEHOUSE_AGENT_TOKEN set, heartbeat skipped')
    return {'services': inventory, 'accepted': accepted, 'warnings': warnings, 'listeners': len(listeners), 'docker_services': len(docker_services)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args(argv)
    interval = _env_int('GATEHOUSE_AGENT_INTERVAL', 30)
    max_cycles_raw = os.environ.get('GATEHOUSE_AGENT_MAX_CYCLES', '')
    max_cycles = None
    if max_cycles_raw:
        try:
            max_cycles = int(max_cycles_raw)
        except ValueError:
            max_cycles = None
    base_url = os.environ.get('GATEHOUSE_API_URL', 'http://127.0.0.1:8787')
    token = os.environ.get('GATEHOUSE_AGENT_TOKEN', '')
    node_name = os.environ.get('GATEHOUSE_NODE_NAME', '') or socket.gethostname()
    cycles = 0
    while True:
        result = run_cycle(base_url, token, node_name)
        cycles += 1
        print('cycle ' + str(cycles) + ': ' + str(len(result['services'])) + ' services from ' + str(result['listeners']) + ' listeners and ' + str(result['docker_services']) + ' docker services, accepted=' + str(result['accepted']))
        for warning in result['warnings']:
            print('warning: ' + warning)
        if args.once:
            break
        if max_cycles is not None and cycles >= max_cycles:
            break
        time.sleep(interval)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
