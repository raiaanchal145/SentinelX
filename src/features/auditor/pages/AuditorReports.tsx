import ReportsWorkspace from "../../reports/ReportsWorkspace"

function AuditorReports() {
  return (
    <ReportsWorkspace
      title="Audit reports"
      subtitle="Audit activity and security posture evidence for compliance reviews."
      defaultReportType="audit"
    />
  )
}

export default AuditorReports
