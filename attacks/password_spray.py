"""
Password spray attack scenario:
A single source IP attempts a common password against dozens of DIFFERENT users.
Triggers:
- Password spray attack (High)
"""

from __future__ import annotations

from attacks import attack
from attacks.generators import (
    random_ipv4,
    random_recent_timestamp,
    random_user_agent,
    random_username,
)


@attack("password_spray", description="Password spray against multiple distinct users from one source IP")
def generate_password_spray(count: int = 30) -> list[dict]:
    attacker_ip = random_ipv4(private=False)
    ua = random_user_agent()
    target_host = "auth-server-01"

    # Distinct usernames targeted
    users = set()
    while len(users) < count:
        users.add(random_username())
    # S7: sorted(), not list() -- a plain set's iteration order is
    # randomized per-process (PYTHONHASHSEED) even under a fixed
    # random.seed(), which silently broke build_detection_eval_manifest.py's
    # "same seed, same file" reproducibility requirement. Sorting fixes the
    # order without changing which usernames get picked.
    user_list = sorted(users)

    events = []
    for i in range(count):
        user = user_list[i]
        events.append({
            "timestamp": random_recent_timestamp(minutes_back=9, index=i, total=count),
            "source_type": "windows",
            "event_type": "logon_failure",
            "message": f"Logon failure for user {user} from {attacker_ip} (password spray attempt)",
            "user": user,
            "ip": attacker_ip,
            "host": target_host,
            "severity_hint": "high",
            "raw": {
                "source": "simulator",
                "attack": "password_spray",
                "attempt": i + 1,
                "user_agent": ua,
            },
        })

    return events
