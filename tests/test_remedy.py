"""
SentinelX QA Test Suite: AI Remedy & Playbook Suggestions.

Module: REM
Owners: Ansh, Riteka Singh, Aanchal Rai

S6 Part B4: these tests now exercise the real product code
(app.playbooks) instead of a helper defined inside this file.
REM-01/02 keep their original IDs with assertions adapted to the
registry's real step shape; REM-03/04/05 are new, covering step
ordering, the approval-flag rule, and the no-invented-tool rule B4
asks for explicitly.
"""

from __future__ import annotations

from app.ai.tools.base import get_tool
from app.playbooks import PLAYBOOKS, get_playbook, resolve_scenario
from tc import tc


@tc(
    id="REM-01",
    module="Remedy",
    description="The playbook registry generates targeted containment steps for a brute-force/password-spray rule hit",
    preconditions="app.playbooks registry loaded",
    steps="Call get_playbook with MITRE technique T1110 (the brute-force/repeated-failed-logins builtin rule's technique)",
    expected="A playbook is returned with account.disable and ip.block among the steps",
    type="automated",
    owner="Riteka Singh",
)
def test_rem_01_brute_force_remedy_generation():
    steps = get_playbook(mitre_technique="T1110")
    tools = [s["tool"] for s in steps]

    assert steps, "expected a playbook for T1110 (brute force)"
    assert "account.disable" in tools
    assert "ip.block" in tools
    assert any(s["requires_approval"] for s in steps)
    # the rule-name fallback resolves the same scenario independent of MITRE
    assert resolve_scenario(rule_name="Repeated failed logins") == resolve_scenario(mitre_technique="T1110")


@tc(
    id="REM-02",
    module="Remedy",
    description="High-risk/high-impact playbook steps are flagged for human approval, never auto-executed",
    preconditions="app.playbooks registry loaded",
    steps="Call get_playbook for T1566 (phishing) and inspect the high-risk steps",
    expected="Every high-risk step requires approval and names a real tool (never executed directly)",
    type="automated",
    owner="Aanchal Rai",
)
def test_rem_02_remedy_approval_guard():
    steps = get_playbook(mitre_technique="T1566")
    high_risk_steps = [s for s in steps if s["risk"] == "high"]

    assert steps, "expected a playbook for T1566 (phishing)"
    assert high_risk_steps, "expected at least one high-risk containment step"
    assert all(s["requires_approval"] is True for s in high_risk_steps)
    assert all(s["tool"] is not None for s in high_risk_steps)
    # a non-high-risk step (e.g. "add a comment") must never itself claim
    # to need approval -- only the real containment actions do.
    low_or_manual = [s for s in steps if s["risk"] != "high"]
    assert any(s["requires_approval"] is False for s in low_or_manual)


@tc(
    id="REM-03",
    module="Remedy",
    description="Playbook steps are returned in a stable, ascending order starting at 1",
    preconditions="app.playbooks registry loaded",
    steps="Call get_playbook for every covered scenario and check each step's 'order' field",
    expected="Each playbook's steps are 1, 2, 3, ... with no gaps or repeats",
    type="automated",
    owner="Ansh",
)
def test_rem_03_step_ordering():
    for scenario, steps in PLAYBOOKS.items():
        orders = [s.order for s in steps]
        assert orders == list(range(1, len(steps) + 1)), f"{scenario} steps are not a clean 1..N sequence: {orders}"

    # get_playbook's dict form preserves the same ascending order.
    dict_orders = [s["order"] for s in get_playbook(mitre_technique="T1110")]
    assert dict_orders == sorted(dict_orders)
    assert dict_orders == list(range(1, len(dict_orders) + 1))


@tc(
    id="REM-04",
    module="Remedy",
    description="No playbook step ever names a tool that doesn't exist in the real app.ai.tools registry",
    preconditions="app.playbooks registry loaded; app.ai.tools registry loaded",
    steps="Walk every step of every playbook and check its tool name against app.ai.tools.base.get_tool",
    expected="Every non-null tool resolves to a real ToolSpec; a null tool is always a manual task",
    type="automated",
    owner="Ansh",
)
def test_rem_04_no_invented_tools():
    checked = 0
    for scenario, steps in PLAYBOOKS.items():
        for step in steps:
            if step.tool is None:
                continue
            checked += 1
            assert get_tool(step.tool) is not None, f"{scenario} step '{step.title}' names unknown tool '{step.tool}'"
    assert checked > 0, "expected at least one tool-bearing step across the registry"


@tc(
    id="REM-05",
    module="Remedy",
    description="An unrecognized rule name/MITRE technique returns an empty playbook rather than guessing",
    preconditions="app.playbooks registry loaded",
    steps="Call get_playbook with a rule name and MITRE technique that match nothing in the registry",
    expected="An empty list, not an error and not a fallback guess",
    type="automated",
    owner="Riteka Singh",
)
def test_rem_05_unknown_scenario_returns_empty():
    assert get_playbook(rule_name="Completely unrelated alert", mitre_technique="T9999") == []
    assert resolve_scenario(rule_name=None, mitre_technique=None) is None
