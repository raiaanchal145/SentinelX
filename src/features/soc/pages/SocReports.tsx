import ReportsWorkspace from "../../reports/ReportsWorkspace"

function SocReports() {
  return (
    <ReportsWorkspace
      title="Security reports"
      subtitle="Alert, incident and remediation trends for your organization."
      defaultReportType="incident"
    />
  )
}

export default SocReports
