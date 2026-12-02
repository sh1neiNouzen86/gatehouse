"""Create and refresh Gatehouse services from Kubernetes Services (read-only discovery, everything stays private)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app import audit
from app.models import Node, Service
from gatehouse_discovery.kubernetes import K8sService, list_services
from gatehouse_shared.classify import classify

NODE_NAME = 'kubernetes'
MAX_SERVICES = 1000


def _service_name(item: K8sService, multiple_ports: bool) -> str:
    base = item.namespace + '/' + item.name
    return base + ':' + str(item.port) if multiple_ports else base


def sync_services(db: Session, items: list[K8sService]) -> dict:
    node = db.query(Node).filter(Node.name == NODE_NAME, Node.archived == False).first()  # noqa: E712
    if node is None:
        node = Node(name=NODE_NAME, os='other', address='', kind='discovery_only', status='online')
        db.add(node)
        db.flush()
    counts: dict[tuple[str, str], int] = {}
    for item in items:
        counts[(item.namespace, item.name)] = counts.get((item.namespace, item.name), 0) + 1
    existing = {s.name: s for s in db.query(Service).filter(Service.source == 'kubernetes').all()}
    seen: set[str] = set()
    created = updated = archived = 0
    for item in items[:MAX_SERVICES]:
        name = _service_name(item, counts[(item.namespace, item.name)] > 1)
        seen.add(name)
        row = existing.get(name)
        if row is None:
            classification, reason = classify(item.name, item.port, item.protocol)
            db.add(Service(name=name, node_id=node.id, node_name=node.name, address=item.cluster_ip, port=item.port, protocol=item.protocol, source='kubernetes', classification=classification, classification_reason=reason, health='unknown', exposure='private'))
            created += 1
        else:
            if row.archived or row.address != item.cluster_ip or row.port != item.port or row.protocol != item.protocol:
                updated += 1
            row.archived = False
            row.address = item.cluster_ip
            row.port = item.port
            row.protocol = item.protocol
    # A list cut off at MAX_SERVICES proves nothing about the services it left out: archive only from a complete list.
    complete = len(items) <= MAX_SERVICES
    for name, row in existing.items():
        if complete and name not in seen and not row.archived:
            row.archived = True  # gone from the cluster: hide it, keep the history
            archived += 1
    db.commit()
    result = {'created': created, 'updated': updated, 'archived': archived, 'seen': len(seen)}
    if created or updated or archived:
        audit.record(db, 'system', 'services.sync_kubernetes', 'service', '', result)
    return result


def sync_from_cluster(db: Session) -> dict:
    return sync_services(db, list_services())
