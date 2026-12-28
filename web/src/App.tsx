import { lazy, Suspense } from "react";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import { BarChart3, BookOpen, FlaskConical, GraduationCap, Layers, LayoutDashboard, Play, Sparkles, Wand2 } from "lucide-react";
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
const Stats = lazy(() => import("./pages/Stats"));
const Guide = lazy(() => import("./pages/Guide"));
const Experiments = lazy(() => import("./pages/Experiments"));
const Comparison = lazy(() => import("./pages/Comparison"));

function Nav({ mobile = false }: { mobile?: boolean }) {
  const { stats } = useSync();
  const items = [
    { to: "/", label: "Dashboard", short: "Home", icon: LayoutDashboard, count: 0 },
    { to: "/review", label: "Review", short: "Review", icon: Play, count: stats?.due_count ?? 0 },
    { to: "/triage", label: "Triage", short: "Triage", icon: Sparkles, count: stats?.staged_count ?? 0 },
    { to: "/tutor", label: "Tutor", short: "Tutor", icon: GraduationCap, count: 0 },
    { to: "/cards", label: "Cards", short: "Cards", icon: Layers, count: 0 },
    { to: "/stats", label: "Stats", short: "Stats", icon: BarChart3, count: 0 },
    { to: "/generate", label: "Generate", short: "Generate", icon: Wand2, count: 0 },
    { to: "/experiments", label: "Experiments", short: "Lab", icon: FlaskConical, count: 0 },
    { to: "/guide", label: "Guide", short: "Guide", icon: BookOpen, count: 0 },
  ];
  if (mobile) {
    // Five tabs fit a phone; Generate and Guide live in the top bar and Stats is linked from the dashboard
    return (
      <nav className="tabbar" aria-label="Main">
        {items.filter((i) => !["/generate", "/stats", "/guide", "/experiments"].includes(i.to)).map(({ to, short, icon: Icon, count }) => (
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
              <Link to="/" className="brand" aria-label="EchoVault home"><img src="/icon.svg" alt="" /> EchoVault</Link>
              <div className="topbar-actions">
                <Link to="/guide" className="icon-btn" aria-label="Guide"><BookOpen size={18} /></Link>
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
                  <Route path="/stats" element={<Stats />} />
                  <Route path="/guide" element={<Guide />} />
                  <Route path="/experiments" element={<Experiments />} />
                  <Route path="/experiments/compare/:id" element={<Comparison />} />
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
