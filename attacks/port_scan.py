"""
Port scan attack scenario:
A single source IP sweeps across dozens of distinct ports.
Triggers:
- Port scan detected (Medium)
"""

from __future__ import annotations

import random
from attacks import attack
from attacks.generators import (
    COMMON_PORTS,
    random_ipv4,
    random_recent_timestamp,
)


@attack("port_scan", description="Reconnaissance port scan across multiple destination ports")
def generate_port_scan(count: int = 30) -> list[dict]:
    attacker_ip = random_ipv4(private=False)
    target_ip = random_ipv4(private=True)
    target_host = "edge-firewall-01"

    # Pick ports with replacement or sequentially
    ports = list(COMMON_PORTS)
    while len(ports) < count:
        ports.append(random.randint(1024, 65535))

    events = []
    for i in range(count):
        port = ports[i % len(ports)]
        events.append({
            "timestamp": random_recent_timestamp(minutes_back=8, index=i, total=count),
            "source_type": "network",
            "event_type": "port_scan",
            "message": f"Port scan detected: {attacker_ip} probe to {target_ip}:{port} (SYN packets flagged)",
            "ip": attacker_ip,
            "host": target_host,
            "severity_hint": "medium",
            "raw": {
                "source": "simulator",
                "attack": "port_scan",
                "src_ip": attacker_ip,
                "dst_ip": target_ip,
                "dst_port": port,
                "proto": "TCP",
                "flags": "SYN",
            },
        })

    return events
