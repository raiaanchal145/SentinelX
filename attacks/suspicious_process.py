"""
Suspicious process from a user-writable path (S7).

Triggers the real "Suspicious process from a user-writable path" rule
(builtin_id "suspicious-process-path"): event_type == "process_create"
AND raw.process_name matches (temp|downloads|appdata) as a path
segment, EXCLUDING any process_name ending in "msedge.exe" (the
org's own browser updater routinely relaunches from AppData and is
explicitly carved out).

Two generators:
- generate_suspicious_process: malicious -- a dropper-looking exe from
  Temp/Downloads/AppData.
- generate_suspicious_process_benign: a genuine exercise of the
  rule's own exclude clause (msedge.exe from AppData -- matches the
  path pattern but is excluded) plus an ordinary Program Files launch
  (never matches the path pattern at all). Both are correctly TN.
"""

from __future__ import annotations

import random

from attacks import attack
from attacks.generators import random_ipv4, random_recent_timestamp, random_username

_DROPPER_PATHS = [
    r"C:\Users\{user}\AppData\Local\Temp\update_{tok}.exe",
    r"C:\Users\{user}\Downloads\invoice_{tok}.exe",
    r"C:\Users\{user}\AppData\Roaming\svchost_helper.exe",
]


@attack("suspicious_process", description="A process launches from a user-writable path (dropper/LOLBin)")
def generate_suspicious_process(count: int = 1) -> list[dict]:
    user = random_username()
    host = f"wks-{user[:4]}-{random.randint(1, 20):02d}"
    tok = "".join(random.choices("0123456789abcdef", k=4))
    path = random.choice(_DROPPER_PATHS).format(user=user, tok=tok)

    return [
        {
            "timestamp": random_recent_timestamp(minutes_back=4, index=0, total=1),
            "source_type": "windows",
            "event_type": "process_create",
            "message": f"A new process has been created: {path} (event 4688)",
            "user": user,
            "ip": random_ipv4(private=True),
            "host": host,
            "severity_hint": "high",
            "raw": {
                "source": "simulator",
                "attack": "suspicious_process",
                "process_name": path,
            },
        }
    ]


@attack(
    "suspicious_process_benign",
    description="Hard benign: a process_create that exercises the rule's own exclude clause or never matches its path pattern",
)
def generate_suspicious_process_benign(count: int = 1) -> list[dict]:
    user = random_username()
    host = f"wks-{user[:4]}-{random.randint(1, 20):02d}"
    # Matches the AppData path pattern, but excluded by name -- the
    # organization's own browser updater legitimately relaunches here.
    edge_path = rf"C:\Users\{user}\AppData\Local\Microsoft\Edge\Application\msedge.exe"
    # Never matches the path pattern at all.
    program_files_path = r"C:\Program Files\Acme Suite\acme-agent.exe"
    path = random.choice([edge_path, program_files_path])

    return [
        {
            "timestamp": random_recent_timestamp(minutes_back=4, index=0, total=1),
            "source_type": "windows",
            "event_type": "process_create",
            "message": f"A new process has been created: {path} (event 4688)",
            "user": user,
            "ip": random_ipv4(private=True),
            "host": host,
            "severity_hint": "info",
            "raw": {
                "source": "simulator",
                "attack": "suspicious_process_benign",
                "process_name": path,
            },
        }
    ]
