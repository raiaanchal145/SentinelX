"""
Audit log cleared (S7): a single log_cleared event (Windows 1102).

Triggers the real "Audit log cleared" rule (builtin_id
"audit-log-cleared") -- a pure eq match on event_type, no exclude.
No benign variant is possible for this event type under the current
rule; this generator only produces malicious scenarios. See
docs/DECISIONS.md "S7 Detection quality".
"""

from __future__ import annotations

from attacks import attack
from attacks.generators import random_ipv4, random_recent_timestamp, random_username


@attack("audit_log_cleared", description="The security event log is cleared (anti-forensics)")
def generate_audit_log_cleared(count: int = 1) -> list[dict]:
    actor = random_username()
    host = f"dc-{random_username()[:4]}-01"

    return [
        {
            "timestamp": random_recent_timestamp(minutes_back=3, index=0, total=1),
            "source_type": "windows",
            "event_type": "log_cleared",
            "message": f"The audit log was cleared (event 1102) by {actor}",
            "user": actor,
            "ip": random_ipv4(private=True),
            "host": host,
            "severity_hint": "critical",
            "raw": {
                "source": "simulator",
                "attack": "audit_log_cleared",
            },
        }
    ]
