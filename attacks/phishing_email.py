"""
Phishing email attack scenario (S6 A4): realistic, labelled phishing
emails sent through the REAL ingest API (POST /api/v1/events, via
simulate.py's send_events_to_api -- same path every other attack
module uses). Each event is source_type "custom_json", event_type
"email.received", so it runs through the real app.email_analysis
analyzer (not a canned message string) and the real built-in rules
("Phishing email detected", "Suspicious email with risky attachment"
-- app/detection/builtin_rules.py).

Most generated emails are deliberately, unambiguously malicious (one
or more of: look-alike/punycode sender domain, display-name spoofing
the target org, a credential-harvesting URL with an IP host or a
shortener, a disguised-executable attachment) so a default run
reliably produces the "Phishing email detected" alert the milestone's
DONE WHEN criterion checks for. A smaller, labelled share are benign
-- same org, ordinary subject, no indicators -- so a run also
demonstrates the analyzer NOT flagging ordinary mail.
"""

from __future__ import annotations

import random

from attacks import attack
from attacks.generators import random_recent_timestamp, random_username

ORG_DOMAIN = "targetcorp.com"

_LOOKALIKE_DOMAINS = ["targetc0rp.com", "targetcorp-secure.com", "targetcorp.co", "xn--targetcrp-i2a.com"]
_SPOOF_DISPLAY_NAMES = ['"TargetCorp IT Support"', '"TargetCorp Payroll"', '"TargetCorp Helpdesk"']
_LURE_SUBJECTS = [
    "URGENT: Your account has been suspended",
    "Password expired - verify your account now",
    "Final notice: your account will be locked",
    "Immediate action required: unusual sign-in detected",
]
_LURE_BODIES = [
    "Your access will be revoked within 2 hours. Please verify your credentials immediately or your account will be locked.",
    "We detected unusual activity. Act now to confirm your identity and avoid suspension.",
    "This is your final notice. Verify your account immediately to prevent permanent lockout.",
]
_CREDENTIAL_PATHS = ["/login", "/verify", "/account/confirm", "/signin"]
_IP_HOSTS = ["192.168.1.50", "203.0.113.77", "198.51.100.23"]
_SHORTENERS = ["bit.ly", "tinyurl.com", "is.gd"]
_EXEC_ATTACHMENTS = ["Invoice_October_2026.pdf.exe", "Remittance_Advice.doc.scr", "Shipping_Label.pdf.exe"]

_BENIGN_SUBJECTS = [
    "Company Town Hall Meeting This Friday",
    "Q3 engineering sync notes",
    "Reminder: benefits enrollment closes Friday",
]
_BENIGN_BODIES = [
    "Join us on Friday at 3 PM in the auditorium for quarterly updates and team recognition.",
    "Notes from today's sync are attached. Nothing blocking, see you next week.",
    "Friendly reminder that open enrollment closes at the end of this week.",
]


def _malicious_email(i: int) -> dict:
    target_user = random_username()
    recipient = f"{target_user}@{ORG_DOMAIN}"
    technique = random.choice(["lookalike_sender", "ip_credential_url", "shortener_url", "exec_attachment"])

    raw: dict = {"recipient": recipient, "subject": random.choice(_LURE_SUBJECTS), "body": random.choice(_LURE_BODIES)}

    if technique == "lookalike_sender":
        domain = random.choice(_LOOKALIKE_DOMAINS)
        raw["sender"] = f'{random.choice(_SPOOF_DISPLAY_NAMES)} <support@{domain}>'
        raw["headers"] = {"spf": "fail", "dkim": "fail", "dmarc": "fail"}
        raw["urls"] = [{"href": f"http://{domain}{random.choice(_CREDENTIAL_PATHS)}", "anchor_text": "Verify Account"}]
    elif technique == "ip_credential_url":
        raw["sender"] = f"security-alert@{random.choice(_LOOKALIKE_DOMAINS)}"
        raw["headers"] = {"spf": "fail", "dkim": "fail"}
        raw["urls"] = [{"href": f"http://{random.choice(_IP_HOSTS)}{random.choice(_CREDENTIAL_PATHS)}", "anchor_text": "Sign in"}]
    elif technique == "shortener_url":
        raw["sender"] = f"no-reply@{random.choice(_LOOKALIKE_DOMAINS)}"
        raw["reply_to"] = f"replies@mail-{random.randint(100, 999)}.net"
        raw["urls"] = [{"href": f"http://{random.choice(_SHORTENERS)}/{random.randint(1000,9999)}", "anchor_text": f"https://{ORG_DOMAIN}/verify"}]
    else:  # exec_attachment
        raw["sender"] = f"accounts-billing@external-vendor-{random.randint(1,99)}.com"
        raw["subject"] = "Overdue invoice for review"
        raw["body"] = "Please find attached the past due balance statement."
        raw["attachments"] = [{"name": random.choice(_EXEC_ATTACHMENTS)}]

    return {
        "timestamp": random_recent_timestamp(minutes_back=20, index=i, total=30),
        "source_type": "custom_json",
        "event_type": "email.received",
        "message": f"Email received: '{raw['subject']}' from {raw['sender']} to {recipient}",
        "user": recipient,
        "raw": raw,
    }


def _benign_email(i: int) -> dict:
    target_user = random_username()
    recipient = f"{target_user}@{ORG_DOMAIN}"
    raw = {
        "sender": f"internal-communications@{ORG_DOMAIN}",
        "recipient": recipient,
        "subject": random.choice(_BENIGN_SUBJECTS),
        "body": random.choice(_BENIGN_BODIES),
        "headers": {"spf": "pass", "dkim": "pass", "dmarc": "pass"},
        "attachments": [{"name": "Meeting_Notes.pdf"}],
    }
    return {
        "timestamp": random_recent_timestamp(minutes_back=20, index=i, total=30),
        "source_type": "custom_json",
        "event_type": "email.received",
        "message": f"Email received: '{raw['subject']}' from {raw['sender']} to {recipient}",
        "user": recipient,
        "raw": raw,
    }


@attack(
    "newsletter_many_links",
    description="Hard benign: an internal newsletter with many ordinary links to the org's own domain",
)
def generate_newsletter_many_links(count: int = 1) -> list[dict]:
    recipient = f"{random_username()}@{ORG_DOMAIN}"
    sections = ["engineering", "product", "hr", "security", "facilities", "events", "wellness", "it-helpdesk"]
    urls = [
        {"href": f"https://intranet.{ORG_DOMAIN}/{section}", "anchor_text": f"Read more: {section}"}
        for section in sections
    ]
    raw = {
        "sender": f"internal-communications@{ORG_DOMAIN}",
        "recipient": recipient,
        "subject": "SentinelX Monthly Newsletter - Many Updates Inside",
        "body": "This month's newsletter rounds up updates across the company -- follow any of the links below for the full story.",
        "headers": {"spf": "pass", "dkim": "pass", "dmarc": "pass"},
        "urls": urls,
        "attachments": [],
    }
    return [
        {
            "timestamp": random_recent_timestamp(minutes_back=20, index=0, total=1),
            "source_type": "custom_json",
            "event_type": "email.received",
            "message": f"Email received: '{raw['subject']}' from {raw['sender']} to {recipient}",
            "user": recipient,
            "raw": raw,
        }
    ]


@attack("phishing_email", description="Realistic phishing emails (and a benign minority) through the real email analyzer")
def generate_phishing_email(count: int = 30) -> list[dict]:
    events: list[dict] = []
    for i in range(count):
        # ~80% malicious, ~20% benign -- demonstrates both the alert
        # firing and the analyzer correctly staying quiet on ordinary mail.
        if i % 5 == 0:
            events.append(_benign_email(i))
        else:
            events.append(_malicious_email(i))
    return events
