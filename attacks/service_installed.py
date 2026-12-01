"""
Service installed (S7): a single service_install event (Windows 7045).

Triggers the real "Service installed" rule (builtin_id
"service-installed") -- a pure eq match on event_type, no exclude.
Like new_user, there is no benign variant of this event type as far
as the rule is concerned; this generator only produces malicious
scenarios. See docs/DECISIONS.md "S7 Detection quality".
"""

from __future__ import annotations

from attacks import attack
from attacks.generators import random_ipv4, random_recent_timestamp, random_username


@attack("service_installed", description="A new Windows service is installed (persistence)")
def generate_service_installed(count: int = 1) -> list[dict]:
    actor = random_username()
    host = f"srv-{random_username()[:4]}-02"
    service_name = f"Wincache{random_username()[:3].capitalize()}Svc"

    return [
        {
            "timestamp": random_recent_timestamp(minutes_back=5, index=0, total=1),
            "source_type": "windows",
            "event_type": "service_install",
            "message": f"A service was installed in the system: {service_name} (event 7045)",
            "user": actor,
            "ip": random_ipv4(private=True),
            "host": host,
            "severity_hint": "high",
            "raw": {
                "source": "simulator",
                "attack": "service_installed",
                "service_name": service_name,
                "image_path": f"C:\\Windows\\Temp\\{service_name}.exe",
            },
        }
    ]
