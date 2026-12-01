import DetectionRulesPage from "../../detection-rules/DetectionRulesPage"

/** Security manager's detection rules: read + the existing
 * enable/disable toggle only -- create/edit/delete of custom rules is
 * owner-only (backend's require_custom_rule_write), which the shared
 * page itself hides for this role. UserLayout already supplies the
 * Sidebar/Topbar for this route. */
function ManagerDetectionRules() {
  return <DetectionRulesPage />
}

export default ManagerDetectionRules
