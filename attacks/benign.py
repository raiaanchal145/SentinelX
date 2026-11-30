"""
Benign normal traffic scenario:
Legitimate user logins, standard API queries, regular DNS requests.
Does NOT trigger alerts (clean normal operations).
"""

from __future__ import annotations

import random
from attacks import attack
from attacks.generators import (
    random_ipv4,
    random_recent_timestamp,
    random_user_agent,
    random_username,
)


@attack("benign", description="Normal background traffic (logins, API calls, DNS queries)")
def generate_benign(count: int = 30) -> list[dict]:
    legit_actions = [
        ("windows", "logon_success", "User {user} successfully authenticated via Kerberos"),
        ("application", "api_request", "GET /api/v1/dashboard/metrics HTTP/1.1 200 OK"),
        ("network", "dns_query", "DNS query A record for api.internal.corp resolved"),
        ("application", "app_login", "Web portal session initialized for {user}"),
    ]

    events = []
    for i in range(count):
        user = random_username()
        ip = random_ipv4(private=True)
        source_type, event_type, msg_tmpl = random.choice(legit_actions)
        msg = msg_tmpl.format(user=user)
        events.append({
            "timestamp": random_recent_timestamp(minutes_back=15, index=i, total=count),
            "source_type": source_type,
            "event_type": event_type,
            "message": msg,
            "user": user,
            "ip": ip,
            "host": "corp-dc-01",
            "severity_hint": "info",
            "raw": {
                "source": "simulator",
                "attack": "benign",
                "user_agent": random_user_agent(),
                "status": "normal",
            },
        })

    return events
