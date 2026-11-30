import Sidebar from "../../../components/Sidebar"
import Topbar from "../../../components/Topbar"
import SocEvents from "../../soc/pages/SocEvents"

export default function AdminEvents() {
  return (
    <div className="flex min-h-screen bg-canvas text-white">
      <Sidebar />
      <main className="min-w-0 flex-1">
        <Topbar />
        <div className="p-6 lg:p-8">
          <SocEvents />
        </div>
      </main>
    </div>
  )
}
