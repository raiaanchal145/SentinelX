"""
Phishing email attack scenario:
A user receives or clicks a simulated malicious phishing link / credential harvest page.
Triggers:
- Phishing activity detected (Low)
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


@attack("phishing_email", description="Phishing email click and credential harvesting simulation")
def generate_phishing_email(count: int = 30) -> list[dict]:
    mail_servers = ["mail-gw-01", "exchange-01", "cloud-mail-proxy"]
    phishing_domains = ["secure-login-verify.com", "account-update-portal.net", "payroll-docs-shared.org"]

    events = []
    for i in range(count):
        user = random_username()
        client_ip = random_ipv4(private=True)
        domain = random.choice(phishing_domains)
        ua = random_user_agent()
        events.append({
            "timestamp": random_recent_timestamp(minutes_back=15, index=i, total=count),
            "source_type": "network",
            "event_type": "ids_alert",
            "message": f"Phishing activity detected: User {user} clicked suspicious email link to http://{domain}/login (credential harvest lure)",
            "user": user,
            "ip": client_ip,
            "host": random.choice(mail_servers),
            "severity_hint": "low",
            "raw": {
                "source": "simulator",
                "attack": "phishing_email",
                "simulated": True,
                "domain": domain,
                "user_agent": ua,
            },
        })

    return events
