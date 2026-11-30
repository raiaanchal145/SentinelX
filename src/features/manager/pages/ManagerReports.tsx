import ReportsWorkspace from "../../reports/ReportsWorkspace"

function ManagerReports() {
  return (
    <ReportsWorkspace
      title="Management reports"
      subtitle="Team performance, SLA compliance and remediation workload."
      defaultReportType="management"
    />
  )
}

export default ManagerReports
