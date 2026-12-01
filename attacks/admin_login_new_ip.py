"""
Admin login from a new IP (S7).

Triggers the real "Admin login from a new IP" rule (builtin_id
"admin-login-new-ip"): a sequence of app_login -> sudo_command from
the SAME source ip within 30 minutes.

Two generators:
- generate_admin_login_new_ip: malicious -- the full sequence.
- generate_admin_login_new_ip_benign: hard benign -- "a legitimate
  admin login at night": a lone app_login with no follow-up
  privileged command, from the admin's own ordinary IP. There is no
  time-of-day signal in the current rule set (only the event
  sequence matters), so the "at night" framing is narrative context
  for the manifest, not something the pipeline evaluates on its own
  -- see docs/DECISIONS.md "S7 Detection quality".
"""

from __future__ import annotations

from attacks import attack
from attacks.generators import random_ipv4, random_recent_timestamp, random_username


@attack("admin_login_new_ip", description="Admin app login followed by a privileged sudo command from the same IP")
def generate_admin_login_new_ip(count: int = 1) -> list[dict]:
    admin = f"admin_{random_username()}"
    source_ip = random_ipv4(private=False)
    host = "admin-portal-01"

    return [
        {
            "timestamp": random_recent_timestamp(minutes_back=10, index=0, total=2),
            "source_type": "application",
            "event_type": "app_login",
            "message": f"Admin-level application login for {admin} from {source_ip}",
            "user": admin,
            "ip": source_ip,
            "host": host,
            "severity_hint": "info",
            "raw": {"source": "simulator", "attack": "admin_login_new_ip", "phase": "login"},
        },
        {
            "timestamp": random_recent_timestamp(minutes_back=2, index=1, total=2),
            "source_type": "linux_auth",
            "event_type": "sudo_command",
            "message": f"{admin} : TTY=pts/0 ; PWD=/root ; USER=root ; COMMAND=/usr/sbin/useradd backdoor",
            "user": admin,
            "ip": source_ip,
            "host": host,
            "severity_hint": "high",
            "raw": {"source": "simulator", "attack": "admin_login_new_ip", "phase": "privileged"},
        },
    ]


@attack(
    "admin_login_new_ip_benign",
    description="Hard benign: a legitimate admin login at night with no follow-up privileged command",
)
def generate_admin_login_new_ip_benign(count: int = 1) -> list[dict]:
    admin = f"admin_{random_username()}"
    source_ip = random_ipv4(private=False)

    return [
        {
            "timestamp": random_recent_timestamp(minutes_back=1, index=0, total=1),
            "source_type": "application",
            "event_type": "app_login",
            "message": f"Admin-level application login for {admin} from {source_ip} (scheduled off-hours maintenance window)",
            "user": admin,
            "ip": source_ip,
            "host": "admin-portal-01",
            "severity_hint": "info",
            "raw": {"source": "simulator", "attack": "admin_login_new_ip_benign", "note": "legitimate off-hours maintenance login, no privileged follow-up"},
        }
    ]
