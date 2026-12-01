import IncidentOversightView from "../../soc/components/IncidentOversightView"

/** The auditor's incident oversight (module `incidents` read, S4). Read-
 * only in every soc mode: the backend's _require_incident_write refuses
 * every write for this role with no carve-out (unlike security_manager's
 * one ESCALATED-request exception), so this page offers no write
 * controls at all. */
function AuditorIncidents() {
  return (
    <IncidentOversightView
      basePath="/auditor/incidents"
      intro="Read-only oversight of this organization's incident lifecycle, for compliance review."
    />
  )
}

export default AuditorIncidents
