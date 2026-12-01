"""
Hard benign cases (S7 STEP 1): benign scenarios chosen specifically
because they sit close to a real rule's boundary, not generic noise.
"a legitimate admin login at night" is covered by
attacks/admin_login_new_ip.py's generate_admin_login_new_ip_benign
(it is a rule-specific near-miss, so it lives next to that rule's
malicious generator instead of here).

- generate_honest_failed_logins: a handful of real but non-malicious
  failed logins (typos), well under the repeated-failed-logins
  threshold (20 in 10 minutes) and with no success event following.
- generate_scanner_allowlisted: port-scan-SHAPED traffic from an IP
  the org has put on a vulnerability-scanner allow-list. Honest
  caveat (docs/DECISIONS.md "S7 Detection quality"): there is no
  port-scan detection rule in this codebase at all yet, allow-listed
  or not, so this scenario is a true negative for the same reason
  every port_scan-labelled malicious scenario is a false negative --
  it does not actually exercise any allow-list logic, because none
  exists to exercise.
"""

from __future__ import annotations

from attacks import attack
from attacks.generators import COMMON_PORTS, random_ipv4, random_recent_timestamp, random_username


@attack("honest_failed_logins", description="A real user mistypes their password a few times, then stops (no success)")
def generate_honest_failed_logins(count: int = 1) -> list[dict]:
    user = random_username()
    host = f"wks-{user[:4]}-01"
    own_ip = random_ipv4(private=True)

    return [
        {
            "timestamp": random_recent_timestamp(minutes_back=6, index=i, total=3),
            "source_type": "windows",
            "event_type": "logon_failure",
            "message": f"Logon failure for user {user} from {own_ip} (bad password, substatus 0xc000006a)",
            "user": user,
            "ip": own_ip,
            "host": host,
            "severity_hint": "low",
            "raw": {"source": "simulator", "attack": "honest_failed_logins", "attempt": i + 1},
        }
        for i in range(3)
    ]


@attack(
    "scanner_allowlisted",
    description="Vulnerability-scanner traffic from an allow-listed IP (port-scan SHAPED, not currently rule-covered at all)",
)
def generate_scanner_allowlisted(count: int = 8) -> list[dict]:
    scanner_ip = "10.0.0.9"  # the org's own documented vuln-scanner address
    target_ip = random_ipv4(private=True)
    ports = list(COMMON_PORTS)[:count]

    return [
        {
            "timestamp": random_recent_timestamp(minutes_back=5, index=i, total=len(ports)),
            "source_type": "network",
            "event_type": "port_scan",
            "message": f"Scheduled vulnerability scan: {scanner_ip} probe to {target_ip}:{port}",
            "ip": scanner_ip,
            "host": "edge-firewall-01",
            "severity_hint": "info",
            "raw": {
                "source": "simulator",
                "attack": "scanner_allowlisted",
                "src_ip": scanner_ip,
                "dst_ip": target_ip,
                "dst_port": port,
                "allowlisted": True,
            },
        }
        for i, port in enumerate(ports)
    ]
