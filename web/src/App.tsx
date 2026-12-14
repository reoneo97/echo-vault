import { lazy, Suspense } from "react";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import { GraduationCap, Layers, LayoutDashboard, Play, Sparkles, Wand2 } from "lucide-react";
import { Link } from "react-router-dom";
import { SyncProvider, useSync } from "./lib/sync";
import { SyncPanel, SyncPill } from "./components/SyncStatus";
import { ThemeButton, ThemeSwitch } from "./components/ThemeToggle";
import { Skeleton, ToastProvider } from "./components/ui";
import Dashboard from "./pages/Dashboard";

const Review = lazy(() => import("./pages/Review"));
const Triage = lazy(() => import("./pages/Triage"));
const Cards = lazy(() => import("./pages/Cards"));
const Generate = lazy(() => import("./pages/Generate"));
const Tutor = lazy(() => import("./pages/Tutor"));

function Nav({ mobile = false }: { mobile?: boolean }) {
  const { stats } = useSync();
  const items = [
    { to: "/", label: "Dashboard", short: "Home", icon: LayoutDashboard, count: 0 },
    { to: "/review", label: "Review", short: "Review", icon: Play, count: stats?.due_count ?? 0 },
    { to: "/triage", label: "Triage", short: "Triage", icon: Sparkles, count: stats?.staged_count ?? 0 },
    { to: "/tutor", label: "Tutor", short: "Tutor", icon: GraduationCap, count: 0 },
    { to: "/cards", label: "Cards", short: "Cards", icon: Layers, count: 0 },
    { to: "/generate", label: "Generate", short: "Generate", icon: Wand2, count: 0 },
  ];
  if (mobile) {
    // Five tabs fit a phone; Generate lives in the top bar there
    return (
      <nav className="tabbar" aria-label="Main">
        {items.filter((i) => i.to !== "/generate").map(({ to, short, icon: Icon, count }) => (
          <NavLink key={to} to={to} end={to === "/"} className={({ isActive }) => `tab${isActive ? " active" : ""}`}>
            <Icon size={22} />
            {short}
            {count > 0 && <span className="dot">{count > 99 ? "99+" : count}</span>}
          </NavLink>
        ))}
      </nav>
    );
  }
  return (
    <aside className="sidebar">
      <div className="brand"><img src="/icon.svg" alt="" /> EchoVault</div>
      {items.map(({ to, label, icon: Icon, count }) => (
        <NavLink key={to} to={to} end={to === "/"} className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}>
          <Icon size={18} /> {label}
          {count > 0 && <span className="count">{count}</span>}
        </NavLink>
      ))}
      <div className="sidebar-foot"><ThemeSwitch /><SyncPanel /></div>
    </aside>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <SyncProvider>
        <ToastProvider>
          <div className="shell">
            <Nav />
            <header className="topbar">
              <div className="brand"><img src="/icon.svg" alt="" /> EchoVault</div>
              <div className="topbar-actions">
                <Link to="/generate" className="icon-btn" aria-label="Generate cards"><Wand2 size={18} /></Link>
                <ThemeButton />
                <SyncPill />
              </div>
            </header>
            <main className="main">
              <Suspense fallback={<div className="page"><Skeleton h={320} /></div>}>
                <Routes>
                  <Route path="/" element={<Dashboard />} />
                  <Route path="/review" element={<Review />} />
                  <Route path="/triage" element={<Triage />} />
                  <Route path="/cards" element={<Cards />} />
                  <Route path="/generate" element={<Generate />} />
                  <Route path="/tutor" element={<Tutor />} />
                  <Route path="*" element={<Dashboard />} />
                </Routes>
              </Suspense>
            </main>
            <Nav mobile />
          </div>
        </ToastProvider>
      </SyncProvider>
    </BrowserRouter>
  );
}
