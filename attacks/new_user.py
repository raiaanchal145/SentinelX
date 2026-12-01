"""
New local user / account created (S7): a single account_created event.

Triggers the real "New local user created" rule (app/detection/
builtin_rules.py, builtin_id "new-local-user") -- a pure pattern match
on event_type alone (regex "user_add|account_created"), no exclude
clause. That means there is structurally no "benign" account_created
event as far as this rule is concerned: every such event matches, by
design. This generator only produces malicious-labelled scenarios for
that reason -- see docs/DECISIONS.md "S7 Detection quality".
"""

from __future__ import annotations

from attacks import attack
from attacks.generators import random_ipv4, random_recent_timestamp, random_username


@attack("new_user", description="A new local/domain user account is created (persistence)")
def generate_new_user(count: int = 1) -> list[dict]:
    attacker_ip = random_ipv4(private=False)
    actor = random_username()
    new_account = f"svc-{random_username()}"
    host = f"dc-{random_username()[:4]}-01"

    return [
        {
            "timestamp": random_recent_timestamp(minutes_back=5, index=0, total=1),
            "source_type": "windows",
            "event_type": "account_created",
            "message": f"A user account was created: {new_account} (event 4720), created by {actor}",
            "user": actor,
            "ip": attacker_ip,
            "host": host,
            "severity_hint": "medium",
            "raw": {
                "source": "simulator",
                "attack": "new_user",
                "new_account": new_account,
            },
        }
    ]
