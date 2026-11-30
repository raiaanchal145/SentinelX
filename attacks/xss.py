"""
Cross-Site Scripting (XSS) attack scenario:
Client requests submitting script tags, event handlers, and javascript vectors.
Triggers:
- Cross-site scripting (XSS) attempt (Medium)
"""

from __future__ import annotations

import random
from attacks import attack
from attacks.generators import (
    random_ipv4,
    random_recent_timestamp,
    random_user_agent,
    random_username,
    random_xss_payload,
)


@attack("xss", description="Cross-Site Scripting (XSS) payload injection")
def generate_xss(count: int = 30) -> list[dict]:
    attacker_ip = random_ipv4(private=False)
    ua = random_user_agent()
    user = random_username()
    params = ["comment", "bio", "redirect_url", "search_term", "title"]

    events = []
    for i in range(count):
        payload = random_xss_payload()
        param = random.choice(params)
        events.append({
            "timestamp": random_recent_timestamp(minutes_back=10, index=i, total=count),
            "source_type": "application",
            "event_type": "api_request",
            "message": f"WAF detected suspicious payload in parameter '{param}': {payload} from {attacker_ip} onerror= <script>",
            "user": user,
            "ip": attacker_ip,
            "host": "app-api-01",
            "severity_hint": "medium",
            "raw": {
                "source": "simulator",
                "attack": "xss",
                "field": param,
                "payload": payload,
                "user_agent": ua,
            },
        })

    return events
