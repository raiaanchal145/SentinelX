import Sidebar from "../../../components/Sidebar"
import Topbar from "../../../components/Topbar"
import DetectionRulesPage from "../../detection-rules/DetectionRulesPage"

/** Organization owner's detection rules: the shared page's own
 * useMe()-based role check (not this wrapper) decides whether the
 * create/edit/delete controls show -- see DetectionRulesPage.tsx. */
function OwnerDetectionRules() {
  return (
    <div className="flex min-h-screen bg-canvas text-white">
      <Sidebar />
      <main className="min-w-0 flex-1">
        <Topbar />
        <DetectionRulesPage />
      </main>
    </div>
  )
}

export default OwnerDetectionRules
