import { BrowserRouter, Routes, Route, Link } from "react-router-dom";
import Dashboard from "./pages/Dashboard";
import AlertDetail from "./pages/AlertDetail";
import GravitationalWaves from "./pages/GravitationalWaves";
import FollowUpPlanner from "./pages/FollowUpPlanner";
import LiveSky from "./pages/LiveSky";
import LiveAlertDetail from "./pages/LiveAlertDetail";
import Privacy from "./pages/Privacy";
import Header from "./components/Header";
import AskWidget from "./components/AskWidget";

function NotFound() {
  return (
    <div className="text-center py-24 space-y-3">
      <h1 className="text-2xl font-semibold text-white/85">Page not found</h1>
      <Link to="/" className="inline-block text-sm text-cosmos-400 hover:text-cosmos-300 underline underline-offset-2">
        Go to the dashboard
      </Link>
    </div>
  );
}

function SiteFooter() {
  return (
    <footer className="border-t border-white/[0.06] mt-8 py-4 text-center text-[11px] text-white/30">
      <Link to="/privacy" className="hover:text-white/60 transition-colors">
        Privacy
      </Link>
    </footer>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <div className="min-h-screen bg-cosmos-950">
        <Header />
        <main className="max-w-[1600px] mx-auto px-4 py-6">
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/alert/:oid" element={<AlertDetail />} />
            <Route path="/live-sky" element={<LiveSky />} />
            <Route path="/live-sky/:externalId" element={<LiveAlertDetail />} />
            <Route path="/gravitational-waves" element={<GravitationalWaves />} />
            <Route path="/followup" element={<FollowUpPlanner />} />
            <Route path="/privacy" element={<Privacy />} />
            <Route path="*" element={<NotFound />} />
          </Routes>
        </main>
        <SiteFooter />
        <AskWidget />
      </div>
    </BrowserRouter>
  );
}
