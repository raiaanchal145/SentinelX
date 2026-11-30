"""
SQL injection attack scenario:
HTTP/API requests sending SQL injection syntax into query parameters,
producing application / API errors and security alerts.
Triggers:
- SQL injection attempt (High)
"""

from __future__ import annotations

import random
from attacks import attack
from attacks.generators import (
    random_ipv4,
    random_recent_timestamp,
    random_sqli_payload,
    random_user_agent,
)


@attack("sql_injection", description="Web application SQL injection attack probes")
def generate_sql_injection(count: int = 30) -> list[dict]:
    attacker_ip = random_ipv4(private=False)
    ua = random_user_agent()
    endpoints = [
        "/api/v1/products?id=",
        "/api/v1/users/search?q=",
        "/api/auth/login?username=",
        "/api/v1/orders/view?ref=",
        "/api/v1/reports?date=",
    ]

    events = []
    for i in range(count):
        payload = random_sqli_payload()
        ep = random.choice(endpoints)
        url = f"{ep}{payload}"
        events.append({
            "timestamp": random_recent_timestamp(minutes_back=10, index=i, total=count),
            "source_type": "application",
            "event_type": "api_error",
            "message": f"SQL syntax error in query from {attacker_ip} on {url}: union select or 1=1 detected",
            "ip": attacker_ip,
            "host": "web-gateway-01",
            "severity_hint": "high",
            "raw": {
                "source": "simulator",
                "attack": "sql_injection",
                "method": "GET",
                "uri": url,
                "payload": payload,
                "user_agent": ua,
                "http_status": 500,
            },
        })

    return events
