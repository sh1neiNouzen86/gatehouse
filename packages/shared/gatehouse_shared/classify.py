"""Service classification. Sensitive services can never be published through HTTP workflows."""
from __future__ import annotations

SENSITIVE_PORTS: dict[int, str] = {
    22: "ssh", 23: "telnet", 139: "smb", 445: "smb", 1883: "mqtt", 2375: "docker-api", 2376: "docker-api",
    3306: "mysql/mariadb", 3389: "rdp", 5432: "postgresql", 5672: "amqp", 5985: "winrm", 5986: "winrm",
    6379: "redis", 6443: "kubernetes-api", 8883: "mqtt-tls", 9200: "elasticsearch", 10250: "kubelet",
    11211: "memcached", 27017: "mongodb",
}
SENSITIVE_KEYWORDS = (
    "postgres", "mysql", "mariadb", "redis", "mongo", "mqtt", "ssh", "docker.sock", "kubelet",
    "kube-apiserver", "memcached", "elasticsearch", "vault", "secret",
)


def classify(name: str, port: int, protocol: str) -> tuple[str, str]:
    """Return (classification, reason). classification is "safe", "sensitive" or "unknown"."""
    if port in SENSITIVE_PORTS:
        return "sensitive", f"port {port} is {SENSITIVE_PORTS[port]}"
    lowered = name.lower()
    if lowered == 'ssh':
        return 'unknown', 'ssh client forward: review what it forwards'
    for word in SENSITIVE_KEYWORDS:
        if word in lowered:
            return "sensitive", f"name contains '{word}'"
    if protocol not in ("http", "https"):
        return "unknown", f"protocol '{protocol}' is not HTTP(S)"
    return "safe", "HTTP(S) service on a non-sensitive port"
