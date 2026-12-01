import Sidebar from "../../../components/Sidebar"
import Topbar from "../../../components/Topbar"
import SlaPoliciesPage from "../../sla-policies/SlaPoliciesPage"

function OwnerSlaPolicies() {
  return (
    <div className="flex min-h-screen bg-canvas text-white">
      <Sidebar />
      <main className="min-w-0 flex-1">
        <Topbar />
        <SlaPoliciesPage />
      </main>
    </div>
  )
}

export default OwnerSlaPolicies
