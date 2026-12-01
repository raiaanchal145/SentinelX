import Sidebar from "../../../components/Sidebar"
import Topbar from "../../../components/Topbar"
import AssignmentRulesPage from "../../assignment-rules/AssignmentRulesPage"

function OwnerAssignmentRules() {
  return (
    <div className="flex min-h-screen bg-canvas text-white">
      <Sidebar />
      <main className="min-w-0 flex-1">
        <Topbar />
        <AssignmentRulesPage />
      </main>
    </div>
  )
}

export default OwnerAssignmentRules
