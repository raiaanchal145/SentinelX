"""
Email threat analysis (S6 Part A1): a pure, deterministic function that
scores an inbound email for phishing/malicious indicators.

analyze_email(record, org_domains) -> dict with score/verdict/severity/
signals. No network calls, no file access: every URL and attachment is
inspected as a STRING only (never fetched or opened), per the prompt's
own safety rules. Every field is treated as untrusted collector input --
wrong types are coerced to "" / [] rather than raising, and every
string is length-capped before any regex runs against it, so a hostile
payload can't make this function slow or crash the ingestion worker.

Privacy (A2, see docs/DECISIONS.md "S6 email privacy"): this module
never stores anything itself -- the caller (app/worker/parsers.py)
decides what of the input and this result reaches security_events.raw_data,
and the email BODY is never part of that. `body` is read here ONLY to
look for urgency language; it is not referenced anywhere in the
returned dict.

org_domains: there is no organization.domain column in this schema
(adding one is a migration, which this milestone forbids), so callers
derive "the org's domains" from the email's own recipient address(es)
-- see parse_custom_json's email.received branch. Passing an empty
list simply disables the domain-mismatch/lookalike/spoof signals.
"""

from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------------------
# Input caps -- "cap input sizes" / "treat all fields as untrusted".
# ---------------------------------------------------------------------------

MAX_FIELD_LENGTH = 2000
SUBJECT_MAX_LENGTH = 200
MAX_URLS = 25
MAX_ATTACHMENTS = 25
MAX_DOMAIN_LENGTH = 253

# ---------------------------------------------------------------------------
# Static reference data (no dependency needed for any of this).
# ---------------------------------------------------------------------------

_ARCHIVE_EXTS = {"zip", "rar", "7z", "ace"}
_EXECUTABLE_EXTS = {"exe", "scr", "bat", "cmd", "com", "iso", "hta", "msi", "jar", "ps1", "vbs", "wsf", "vbe"}
_SCRIPT_MACRO_EXTS = {"js", "docm", "xlsm", "pptm", "dotm", "xlsb", "xlam"}
_URL_SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "buff.ly", "rebrand.ly", "cutt.ly"}
_CREDENTIAL_PATH_RE = re.compile(r"/(login|verify|update-password|signin|account|secure|confirm)\b", re.I)
_IPV4_RE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$")
# Bounded repetition, no nested quantifiers -- safe against catastrophic
# backtracking even though this is developer-authored, not user input.
_DOUBLE_EXT_RE = re.compile(r"\.[a-z0-9]{1,8}\.(exe|scr|bat|cmd|com|iso|hta|msi|jar|ps1|vbs|wsf|js)$", re.I)
_URGENCY_KEYWORDS = (
    "urgent",
    "immediate action required",
    "password expired",
    "account suspended",
    "verify your account",
    "act now",
    "final notice",
    "your account will be locked",
)
_ADDR_ANGLE_RE = re.compile(r"<([^<>]+)>")
_DISPLAY_NAME_RE = re.compile(r'^\s*"?([^"<]{0,200}?)"?\s*<')

# Signals in this set are each, alone, a confident "malicious" call --
# they don't need to be corroborated by anything else to decide the
# verdict (unlike urgency language, which the prompt explicitly says
# may NEVER alone decide a verdict).
_STRONG_MALICIOUS_CODES = {
    "attachment_double_extension",
    "attachment_executable",
    "lookalike_domain",
    "lookalike_domain_punycode",
    "url_userinfo_trick",
}


def _s(value: Any, limit: int = MAX_FIELD_LENGTH) -> str:
    """Coerce to a length-capped string; anything not already a string
    (an attacker-controlled payload could send a list/dict/int here)
    becomes "" rather than raising."""
    if not isinstance(value, str):
        return ""
    return value.strip()[:limit]


def _domain_of(address: str) -> str | None:
    """The domain half of an email address, accepting both a bare
    address and a display-name form ('"Name" <user@domain>')."""
    address = _s(address, 320)
    if not address:
        return None
    m = _ADDR_ANGLE_RE.search(address)
    candidate = m.group(1) if m else address
    if "@" not in candidate:
        return None
    domain = candidate.rsplit("@", 1)[-1].strip().lower().rstrip(".,;")
    if not domain or len(domain) > MAX_DOMAIN_LENGTH:
        return None
    return domain


def extract_domains(value: Any) -> list[str]:
    """Every distinct domain found in a (possibly comma/semicolon
    separated) address string. Used by callers to derive "org domains"
    from a recipient field with no DB lookup involved."""
    text = _s(value, MAX_FIELD_LENGTH)
    domains: list[str] = []
    for part in re.split(r"[,;]", text):
        domain = _domain_of(part)
        if domain and domain not in domains:
            domains.append(domain)
    return domains


def _levenshtein(a: str, b: str, max_len: int = 64) -> int:
    """Bounded edit distance (both inputs capped to max_len first, so
    this is always O(max_len^2) at worst -- no attacker-controlled
    blowup)."""
    a, b = a[:max_len], b[:max_len]
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    return prev[-1]


def _lookalike_match(domain: str, org_domains: list[str]) -> str | None:
    """The org domain `domain` looks like (edit distance <= 2), or None."""
    for od in org_domains:
        if domain == od:
            continue
        if _levenshtein(domain, od) <= 2:
            return od
    return None


def _url_host(url: str) -> tuple[str | None, str | None]:
    """(userinfo, host) from a URL string, or (None, None) if it
    doesn't look like one. Never resolves/fetches anything."""
    m = re.match(r"^[a-z][a-z0-9+.\-]{0,15}://(?:([^@/]{0,200})@)?([^/:?#]{1,253})", url, re.I)
    if not m:
        return None, None
    return m.group(1), m.group(2).lower()


def analyze_email(record: dict, org_domains: list[str]) -> dict:
    """Score one email record. Returns:
      {score: int 0..100, verdict: clean|suspicious|malicious,
       severity: info|low|medium|high|critical,
       signals: [{code, weight, evidence}], url_hosts: [str],
       attachment_names: [str], sender_domain: str|None}

    Deterministic and side-effect free: same input -> same output,
    every time, no I/O.
    """
    record = record if isinstance(record, dict) else {}
    org_domains = [d.lower() for d in (org_domains or []) if isinstance(d, str) and d][:20]

    sender = _s(record.get("sender"))
    reply_to = _s(record.get("reply_to"))
    return_path = _s(record.get("return_path"))
    subject = _s(record.get("subject"), SUBJECT_MAX_LENGTH)
    body = _s(record.get("body"), MAX_FIELD_LENGTH)
    headers = record.get("headers") if isinstance(record.get("headers"), dict) else {}
    raw_urls = record.get("urls") if isinstance(record.get("urls"), list) else []
    raw_attachments = record.get("attachments") if isinstance(record.get("attachments"), list) else []
    urls = raw_urls[:MAX_URLS]
    attachments = raw_attachments[:MAX_ATTACHMENTS]

    signals: list[dict] = []
    fired_codes: set[str] = set()

    def _add(code: str, weight: int, evidence: str) -> None:
        if code in fired_codes:
            return  # each signal code contributes once per email
        fired_codes.add(code)
        signals.append({"code": code, "weight": weight, "evidence": _s(evidence, 300)})

    # --- header authentication (SPF/DKIM/DMARC) -----------------------
    for header_key, code, weight in (("spf", "header_spf_fail", 15), ("dkim", "header_dkim_fail", 10), ("dmarc", "header_dmarc_fail", 15)):
        value = str(headers.get(header_key) or "").strip().lower()
        if value == "fail":
            _add(code, weight, f"{header_key.upper()}=fail")

    # --- From / Reply-To / Return-Path mismatch -----------------------
    sender_domain = _domain_of(sender)
    reply_domain = _domain_of(reply_to) if reply_to else None
    return_domain = _domain_of(return_path) if return_path else None
    if sender_domain and reply_domain and reply_domain != sender_domain:
        _add("from_reply_to_mismatch", 20, f"From={sender_domain} Reply-To={reply_domain}")
    if sender_domain and return_domain and return_domain != sender_domain:
        _add("from_return_path_mismatch", 15, f"From={sender_domain} Return-Path={return_domain}")

    # --- display-name spoofing of an org domain -----------------------
    display_match = _DISPLAY_NAME_RE.match(sender)
    display_name = display_match.group(1).strip() if display_match else ""
    if display_name and sender_domain:
        normalized_display = re.sub(r"[^a-z0-9]", "", display_name.lower())
        for od in org_domains:
            brand = re.sub(r"[^a-z0-9]", "", od.split(".")[0])
            if brand and len(brand) >= 3 and brand in normalized_display and sender_domain != od:
                _add("display_name_spoof", 25, f"display name '{display_name}' claims {od}, sender is {sender_domain}")
                break

    # --- look-alike / punycode domain ----------------------------------
    if sender_domain:
        if "xn--" in sender_domain:
            _add("lookalike_domain_punycode", 30, f"sender domain {sender_domain} uses punycode")
        else:
            lookalike_of = _lookalike_match(sender_domain, org_domains)
            if lookalike_of:
                _add("lookalike_domain", 30, f"sender domain {sender_domain} resembles org domain {lookalike_of}")

    # --- URLs: IP host, shortener, userinfo trick, anchor/href mismatch,
    #     credential-harvesting-style path -------------------------------
    url_hosts: list[str] = []
    for item in urls:
        if isinstance(item, dict):
            href = _s(item.get("href"), 500)
            anchor = _s(item.get("anchor_text"), 200)
        elif isinstance(item, str):
            href, anchor = _s(item, 500), ""
        else:
            continue
        if not href:
            continue
        userinfo, host = _url_host(href)
        if host is None:
            continue
        url_hosts.append(host)

        if userinfo:
            _add("url_userinfo_trick", 25, href[:120])
        if _IPV4_RE.match(host):
            _add("url_ip_host", 20, host)
        if host in _URL_SHORTENERS:
            _add("url_shortener", 15, host)
        if _CREDENTIAL_PATH_RE.search(href):
            _add("url_credential_path", 15, href[:120])

        if anchor:
            _, anchor_host = _url_host(anchor)
            if anchor_host is None and re.match(r"^[a-z0-9.\-]+\.[a-z]{2,}$", anchor.strip(), re.I):
                anchor_host = anchor.strip().lower()
            if anchor_host and anchor_host != host:
                _add("url_anchor_mismatch", 20, f"anchor '{anchor[:60]}' points elsewhere than {host}")

    # --- attachments: executable / script-macro / double extension -----
    attachment_names: list[str] = []
    archive_present = False
    for item in attachments:
        if isinstance(item, dict):
            name = _s(item.get("name"), 255)
        elif isinstance(item, str):
            name = _s(item, 255)
        else:
            continue
        if not name:
            continue
        attachment_names.append(name)
        lower = name.lower()
        ext = lower.rsplit(".", 1)[-1] if "." in lower else ""

        if _DOUBLE_EXT_RE.search(lower):
            _add("attachment_double_extension", 45, name)
        elif ext in _EXECUTABLE_EXTS:
            _add("attachment_executable", 40, name)
        if ext in _SCRIPT_MACRO_EXTS:
            _add("attachment_script_or_macro", 25, name)
        if ext in _ARCHIVE_EXTS:
            archive_present = True

    if archive_present:
        haystack = f"{subject} {body}".lower()
        if "password" in haystack or "protected" in haystack or any("password" in n.lower() for n in attachment_names):
            _add("attachment_password_protected_archive", 15, "password-protected archive hint")

    # --- urgency language: SMALL weight, can NEVER alone make a verdict -
    haystack = f"{subject} {body}".lower()
    if any(kw in haystack for kw in _URGENCY_KEYWORDS):
        _add("urgency_language", 5, "urgency language present in subject/body")

    # --- scoring / verdict ----------------------------------------------
    score = min(100, sum(s["weight"] for s in signals))
    non_urgency_score = min(100, sum(s["weight"] for s in signals if s["code"] != "urgency_language"))

    if fired_codes & _STRONG_MALICIOUS_CODES:
        verdict = "malicious"
        score = max(score, 70)
    elif non_urgency_score >= 70:
        verdict = "malicious"
    elif non_urgency_score >= 35:
        verdict = "suspicious"
    else:
        verdict = "clean"

    if score >= 85:
        severity = "critical"
    elif score >= 70:
        severity = "high"
    elif score >= 40:
        severity = "medium"
    elif score >= 15:
        severity = "low"
    else:
        severity = "info"

    return {
        "score": score,
        "verdict": verdict,
        "severity": severity,
        "signals": signals,
        "url_hosts": url_hosts,
        "attachment_names": attachment_names,
        "sender_domain": sender_domain,
    }
