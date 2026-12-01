"""
Remediation playbooks (S6 Part B1): a data-driven registry mapping a
rule name / MITRE ATT&CK technique to an ordered list of response
steps, so an incident's "Recommended response" is available even when
AI is off -- this module never calls a model and never touches app.ai
beyond reading its tool names.

Every `tool` named below is an EXISTING entry in the app.ai.tools
registry (see app/ai/tools/{low,high}_tools.py for the executors and
app/ai/tools/base.py for ToolSpec/register()) -- nothing here invents
a new one. Where no tool exists for the right containment action, the
step's `tool` is None and it is a manual task for a human to carry
out by hand (the step is still returned and still copyable to a
ticket as a Task row -- it just has no "Request approval" button,
since there is nothing to request approval FOR).

Risk uses the same three values as ApprovalRiskLevel (app/models.py)
-- "read_only" | "low" | "high" -- there is no "medium" tier in this
schema, so every step's risk is one of those three, matching whatever
tool (if any) it names: a null tool is a plain task (risk "low" by
convention, since it's a request made of a human, not an
investigation), a read tool is "read_only", a low tool is "low", a
high tool is "high".
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.tools.base import get_tool
from app.models import Alert, DetectionRule, Incident, IncidentAlert


@dataclass(frozen=True)
class PlaybookStep:
    order: int
    title: str
    description: str
    owner_role: str  # "soc_analyst" | "security_manager" | "it_developer"
    risk: str  # "read_only" | "low" | "high" -- ApprovalRiskLevel's own values
    requires_approval: bool
    tool: str | None  # an app.ai.tools registry name, or None (manual task)

    def to_dict(self) -> dict:
        return {
            "order": self.order,
            "title": self.title,
            "description": self.description,
            "owner_role": self.owner_role,
            "risk": self.risk,
            "requires_approval": self.requires_approval,
            "tool": self.tool,
        }


def _steps(*rows: tuple[str, str, str, str, bool, str | None]) -> list[PlaybookStep]:
    return [
        PlaybookStep(order=i, title=title, description=desc, owner_role=role, risk=risk, requires_approval=approval, tool=tool)
        for i, (title, desc, role, risk, approval, tool) in enumerate(rows, start=1)
    ]


# ---------------------------------------------------------------------------
# The registry. Scenario keys are internal (not shown to the user) --
# resolve_scenario() below is what maps a rule name / MITRE technique to
# one of these.
# ---------------------------------------------------------------------------

PLAYBOOKS: dict[str, list[PlaybookStep]] = {
    "brute_force": _steps(  # T1110
        (
            "Notify the account owner and SOC",
            "Tell the targeted user and the SOC that repeated (and possibly successful) logon attempts were seen on this account.",
            "soc_analyst", "low", False, "user.notify",
        ),
        (
            "Disable the targeted account",
            "Disable the account until the owner confirms the login was theirs -- stops further use of a possibly-stolen password immediately.",
            "security_manager", "high", True, "account.disable",
        ),
        (
            "Block the source IP at the perimeter",
            "Block the attacking IP so repeat attempts from the same source stop reaching the login endpoint.",
            "security_manager", "high", True, "ip.block",
        ),
        (
            "Force a password reset",
            "Once contained, have the user reset their password through the normal self-service/helpdesk flow -- no executable tool for this.",
            "it_developer", "low", False, None,
        ),
        (
            "Review for lateral movement",
            "Check the account's recent activity for signs it was used beyond the login itself before containment.",
            "soc_analyst", "read_only", False, "events.search",
        ),
    ),
    "phishing": _steps(  # T1566 / T1566.001
        (
            "Add incident context for the analyst",
            "Record the analysis signals (spoofed domain, bad URL, risky attachment, etc.) on the incident for whoever picks it up next.",
            "soc_analyst", "low", False, "incident.add_comment",
        ),
        (
            "Warn the recipient (and anyone who may have forwarded it)",
            "Notify the mailbox owner, and for a widely-sent lure the wider team, not to click links or open attachments from this message.",
            "soc_analyst", "low", False, "user.notify",
        ),
        (
            "Quarantine any downloaded attachment",
            "If the attachment was saved to a host, quarantine the file there before anyone opens it.",
            "security_manager", "high", True, "file.quarantine",
        ),
        (
            "Block the phishing domain/IP at the perimeter",
            "Block the sender's look-alike domain or the linked IP so later copies of the same lure can't reach users.",
            "security_manager", "high", True, "ip.block",
        ),
        (
            "Have the mailbox owner reset their password if a link was clicked",
            "A clicked credential-harvesting link may already have captured the password -- reset it as a precaution (helpdesk action, no executable tool).",
            "it_developer", "low", False, None,
        ),
    ),
    "port_scan": _steps(  # T1046
        (
            "Record the scanning source",
            "Note the source IP and the ports it probed on the incident for the record.",
            "soc_analyst", "low", False, "incident.add_comment",
        ),
        (
            "Block the scanning IP at the perimeter",
            "A sweep across many ports/hosts from one source is reconnaissance -- block it before it finds something open.",
            "security_manager", "high", True, "ip.block",
        ),
        (
            "Confirm no scanned service accepted a connection",
            "Check whether any of the probed ports actually responded or logged a follow-up connection attempt.",
            "soc_analyst", "read_only", False, "events.search",
        ),
    ),
    "web_attack": _steps(  # T1190 (SQLi/XSS)
        (
            "Record the payload and targeted endpoint",
            "Keep the injection string and the URL/parameter it targeted on the incident.",
            "soc_analyst", "low", False, "incident.add_comment",
        ),
        (
            "Check whether the payload reached the database or page",
            "Search surrounding events/logs for an error, a data dump, or a reflected script actually firing -- this decides how serious the incident is.",
            "soc_analyst", "read_only", False, "events.search",
        ),
        (
            "Block the source IP at the perimeter",
            "Stop further injection attempts from the same source while the application team patches the endpoint.",
            "security_manager", "high", True, "ip.block",
        ),
        (
            "File a fix with the application owner",
            "A detection rule isn't a patch -- this becomes a ticket task for the vulnerable endpoint to be fixed, not an executable tool.",
            "it_developer", "low", False, None,
        ),
    ),
    "audit_log_cleared": _steps(  # T1070.001
        (
            "Treat this as active cover-up, not noise",
            "A cleared security log almost always means something just before it was deliberately hidden -- escalate priority.",
            "soc_analyst", "low", False, "incident.adjust_priority",
        ),
        (
            "Identify who cleared it and from where",
            "Check the clearing event's user/host/IP and look for related privileged activity right before the gap.",
            "soc_analyst", "read_only", False, "events.search",
        ),
        (
            "Disable the account that cleared it, pending review",
            "If the clearing account isn't an expected admin/service account, disable it until reviewed.",
            "security_manager", "high", True, "account.disable",
        ),
    ),
    "new_user": _steps(  # T1136
        (
            "Confirm the account was requested",
            "Check with the asset owner/HR change process whether this new account was planned.",
            "soc_analyst", "low", False, "incident.add_comment",
        ),
        (
            "Disable the account if it was not requested",
            "An unplanned new account is a classic persistence mechanism -- disable it until confirmed legitimate.",
            "security_manager", "high", True, "account.disable",
        ),
        (
            "Review what the account did since creation",
            "Check for any activity under the new account before it was (or wasn't) disabled.",
            "soc_analyst", "read_only", False, "events.search",
        ),
    ),
    "service_installed": _steps(  # T1543.003
        (
            "Identify the service and its binary path",
            "A planted service survives reboots with SYSTEM rights -- find exactly what was installed and from where.",
            "soc_analyst", "read_only", False, "events.search",
        ),
        (
            "Isolate the host pending review",
            "Take the host off the network while the service is reviewed, unless it's a known, change-controlled install.",
            "security_manager", "high", True, "host.isolate",
        ),
        (
            "Quarantine the service binary if confirmed malicious",
            "Once confirmed unwanted, quarantine the binary itself.",
            "security_manager", "high", True, "file.quarantine",
        ),
    ),
    "suspicious_download": _steps(  # T1105 / T1204
        (
            "Record the file and its source",
            "Keep the filename, hash and the process/URL that pulled it down on the incident.",
            "soc_analyst", "low", False, "incident.add_comment",
        ),
        (
            "Quarantine the downloaded file",
            "Quarantine it on the host before anyone opens or runs it.",
            "security_manager", "high", True, "file.quarantine",
        ),
        (
            "Isolate the host if execution is suspected",
            "If anything suggests the download was run (not just saved), isolate the host pending review.",
            "security_manager", "high", True, "host.isolate",
        ),
        (
            "Block the source domain/IP",
            "Stop the same host (or others) pulling the same payload again.",
            "security_manager", "high", True, "ip.block",
        ),
    ),
}

# MITRE technique -> scenario. Exact match first, falling back to the
# part before a sub-technique dot (resolve_scenario below).
_MITRE_SCENARIO: dict[str, str] = {
    "T1110": "brute_force",
    "T1566": "phishing",
    "T1046": "port_scan",
    "T1190": "web_attack",
    "T1059.007": "web_attack",  # the simulator's XSS rule uses this technique
    "T1070.001": "audit_log_cleared",
    "T1136": "new_user",
    "T1543.003": "service_installed",
    "T1105": "suspicious_download",
    "T1204": "suspicious_download",
}

# Rule-name keyword fallback, for a rule with no (or an unlisted) MITRE id.
_KEYWORD_SCENARIO: list[tuple[re.Pattern, str]] = [
    (re.compile(r"brute|password spray|failed logins|repeated failed", re.I), "brute_force"),
    (re.compile(r"phishing|suspicious email", re.I), "phishing"),
    (re.compile(r"port scan", re.I), "port_scan"),
    (re.compile(r"sql injection|cross-site scripting|\bxss\b", re.I), "web_attack"),
    (re.compile(r"audit log cleared|log cleared", re.I), "audit_log_cleared"),
    (re.compile(r"new local user|new user|user created", re.I), "new_user"),
    (re.compile(r"service installed", re.I), "service_installed"),
    (re.compile(r"suspicious download|malicious download|dropper", re.I), "suspicious_download"),
]


def resolve_scenario(*, rule_name: str | None = None, mitre_technique: str | None = None) -> str | None:
    """Pure matching: MITRE technique first (exact, then the part
    before a sub-technique dot), then a rule-name keyword fallback.
    Returns a PLAYBOOKS key, or None when nothing matches."""
    if mitre_technique:
        technique = mitre_technique.strip().upper()
        if technique in _MITRE_SCENARIO:
            return _MITRE_SCENARIO[technique]
        base = technique.split(".")[0]
        if base in _MITRE_SCENARIO:
            return _MITRE_SCENARIO[base]
    if rule_name:
        for pattern, scenario in _KEYWORD_SCENARIO:
            if pattern.search(rule_name):
                return scenario
    return None


def get_playbook(*, rule_name: str | None = None, mitre_technique: str | None = None) -> list[dict]:
    """The ordered step list (as plain dicts) for whichever scenario
    matches `rule_name`/`mitre_technique`, or [] when nothing does."""
    scenario = resolve_scenario(rule_name=rule_name, mitre_technique=mitre_technique)
    if scenario is None:
        return []
    return [step.to_dict() for step in PLAYBOOKS[scenario]]


async def get_recommended_response_for_incident(db: AsyncSession, incident: Incident) -> list[dict]:
    """The incident's recommended_response (B2): deterministic, no AI
    involved -- safe to call even when the organization has AI off or
    disabled entirely. Tries each linked alert's rule name / MITRE
    technique, oldest first, until one resolves to a known scenario;
    returns [] when nothing on the incident matches a covered one."""
    rows = (
        await db.execute(
            select(Alert.rule_name, DetectionRule.mitre_technique)
            .join(IncidentAlert, IncidentAlert.alert_id == Alert.id)
            .outerjoin(DetectionRule, DetectionRule.id == Alert.detection_rule_id)
            .where(IncidentAlert.incident_id == incident.id, Alert.organization_id == incident.organization_id)
            .order_by(Alert.first_seen_at)
        )
    ).all()
    for rule_name, mitre_technique in rows:
        steps = get_playbook(rule_name=rule_name, mitre_technique=mitre_technique)
        if steps:
            return steps
    return []


def _all_known_tool_names() -> set[str]:
    names: set[str] = set()
    for steps in PLAYBOOKS.values():
        for step in steps:
            if step.tool is not None:
                names.add(step.tool)
    return names


# Fails at import time if a step ever names a tool that isn't in the
# real registry -- "do NOT invent executable tools" enforced structurally,
# not just by a test someone could forget to run.
for _name in _all_known_tool_names():
    if get_tool(_name) is None:
        raise RuntimeError(f"app.playbooks step names tool '{_name}', which is not in the app.ai.tools registry")
