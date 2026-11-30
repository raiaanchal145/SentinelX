"""
Brute force attack scenario:
Many failed logon attempts against a single target user from one source IP,
followed by a successful login, and a privileged command.
Triggers:
- Repeated failed logins (High)
- Successful login after many failures (Critical)
"""

from __future__ import annotations

from attacks import attack
from attacks.generators import (
    random_ipv4,
    random_recent_timestamp,
    random_user_agent,
    random_username,
)


@attack("brute_force", description="Brute force login attack (failures -> success -> privilege escalation)")
def generate_brute_force(count: int = 30) -> list[dict]:
    attacker_ip = random_ipv4(private=False)
    target_user = random_username()
    target_host = f"srv-{target_user[:4]}-01"
    ua = random_user_agent()

    events = []
    # Most events are failed logons
    fail_count = max(count - 2, 20)

    for i in range(fail_count):
        events.append({
            "timestamp": random_recent_timestamp(minutes_back=12, index=i, total=count),
            "source_type": "windows",
            "event_type": "logon_failure",
            "message": f"Logon failure for user {target_user} from {attacker_ip} (bad password, substatus 0xc000006a)",
            "user": target_user,
            "ip": attacker_ip,
            "host": target_host,
            "severity_hint": "low",
            "raw": {
                "source": "simulator",
                "attack": "brute_force",
                "user_agent": ua,
                "attempt": i + 1,
            },
        })

    # One successful login
    events.append({
        "timestamp": random_recent_timestamp(minutes_back=2, index=count - 2, total=count),
        "source_type": "windows",
        "event_type": "logon_success",
        "message": f"Successful logon for user {target_user} from {attacker_ip}",
        "user": target_user,
        "ip": attacker_ip,
        "host": target_host,
        "severity_hint": "info",
        "raw": {
            "source": "simulator",
            "attack": "brute_force",
            "user_agent": ua,
            "phase": "success",
        },
    })

    # Follow-up privileged command: group change
    events.append({
        "timestamp": random_recent_timestamp(minutes_back=1, index=count - 1, total=count),
        "source_type": "windows",
        "event_type": "group_change",
        "message": f"User {target_user} added account to group Domain Admins",
        "user": target_user,
        "ip": attacker_ip,
        "host": target_host,
        "severity_hint": "high",
        "raw": {
            "source": "simulator",
            "attack": "brute_force",
            "phase": "escalation",
        },
    })

    return events
