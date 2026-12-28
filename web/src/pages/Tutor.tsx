import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  ArrowUp, BookOpen, Check, CircleHelp, GraduationCap, History, MessageSquarePlus, RotateCcw, Target, Trash2, X, Zap,
} from "lucide-react";
import { backend, type Assessment, type TutorReply, type TutorTopic } from "../lib/backend";
import { renderMarkdown } from "../lib/markdown";
import { ago } from "../lib/format";
import { uuid } from "../lib/events";
import { Html } from "../components/Html";
import { useResource } from "../lib/sync";

// Sessions live in this browser only; the server is stateless (the full history is sent each turn).
const KEY = "tutor-sessions";
const MAX_SESSIONS = 30;

interface Msg {
  role: "user" | "assistant";
  content: string;
  assessment?: Assessment;
  cards?: TutorReply["cards"];
}
interface Session { id: string; title: string; focus: string; created: number; updated: number; messages: Msg[] }

function load(): Session[] {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(raw) ? raw : [];
  } catch {
    return [];
  }
}
function save(sessions: Session[]) {
  localStorage.setItem(KEY, JSON.stringify(sessions.slice(0, MAX_SESSIONS)));
}

const ASSESS: Record<Exclude<Assessment, "none">, { label: string; icon: React.ReactNode }> = {
  correct: { label: "Correct", icon: <Check size={13} /> },
  partial: { label: "Partly", icon: <CircleHelp size={13} /> },
  incorrect: { label: "Not quite", icon: <X size={13} /> },
};

interface Starter { title: string; focus: string; message: string; icon: React.ReactNode; hint: string }
const STARTERS: Starter[] = [
  { title: "My weak spots", focus: "", icon: <Target size={18} />, hint: "Cards you find hardest",
    message: "Let's work on the cards I find hardest." },
  { title: "Recent mistakes", focus: "recent mistakes (reviews rated Again/Hard in the last two weeks)", icon: <RotateCcw size={18} />,
    hint: "What tripped you up lately", message: "Quiz me on what I've been getting wrong lately." },
  { title: "Quick warm-up", focus: "a quick warm-up: 3 short questions across different topics", icon: <Zap size={18} />,
    hint: "Three quick questions", message: "Give me a quick warm-up — three short questions." },
];

function MessageView({ m }: { m: Msg }) {
  const html = useMemo(() => (m.role === "assistant" ? renderMarkdown(m.content) : ""), [m]);
  if (m.role === "user") return <div className="msg user"><div className="bubble">{m.content}</div></div>;
  const a = m.assessment && m.assessment !== "none" ? ASSESS[m.assessment] : null;
  return (
    <div className="msg assistant">
      <div className="avatar"><GraduationCap size={16} /></div>
      <div className="msg-body">
        {a && <span className={`assess ${m.assessment}`}>{a.icon} {a.label}</span>}
        <Html html={html} className="prose tutor-prose" />
        {m.cards && m.cards.length > 0 && (
          <div className="msg-cards">
            {m.cards.map((c) => (
              <Link key={c.id} to={`/cards?card=${encodeURIComponent(c.id)}`} className="card-chip" title={c.question}>
                <BookOpen size={13} /> <span className="truncate">{c.question}</span>
              </Link>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export default function Tutor() {
  const [sessions, setSessions] = useState<Session[]>(load);
  const [activeId, setActiveId] = useState<string | null>(() => load()[0]?.id ?? null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const topics = useResource(() => backend.tutorTopics(), [], { live: false });
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const active = sessions.find((s) => s.id === activeId) ?? null;
  useEffect(() => save(sessions), [sessions]);
  // Scroll only the message list (scrollIntoView would also scroll the page on phones)
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [active?.messages.length, busy, error]);
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  }, [draft]);

  const update = (id: string, f: (s: Session) => Session) =>
    setSessions((all) => {
      const next = all.map((s) => (s.id === id ? f(s) : s));
      return next.sort((a, b) => b.updated - a.updated);
    });

  const send = async (session: Session, text: string) => {
    const history = session.messages.map(({ role, content }) => ({ role, content }));
    const withUser: Session = { ...session, updated: Date.now(), messages: [...session.messages, { role: "user", content: text }] };
    setSessions((all) => [withUser, ...all.filter((s) => s.id !== session.id)]);
    setActiveId(session.id);
    setBusy(true);
    setError(null);
    try {
      const r = await backend.tutorChat({ session_id: session.id, message: text, history, focus: session.focus });
      update(session.id, (s) => ({
        ...s,
        title: s.messages.length <= 1 && r.topic ? r.topic : s.title,
        updated: Date.now(),
        messages: [...s.messages, { role: "assistant", content: r.reply, assessment: r.assessment, cards: r.cards }],
      }));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
      inputRef.current?.focus();
    }
  };

  const startSession = (title: string, focus: string, message: string) => {
    const s: Session = { id: uuid(), title, focus, created: Date.now(), updated: Date.now(), messages: [] };
    setShowHistory(false);
    void send(s, message);
  };

  const submit = () => {
    const text = draft.trim();
    if (!text || busy) return;
    setDraft("");
    if (active) void send(active, text);
    else startSession(text.slice(0, 60), "", text);
  };

  const retry = () => {
    if (!active) return;
    const last = active.messages[active.messages.length - 1];
    if (last?.role !== "user") return;
    const trimmed = { ...active, messages: active.messages.slice(0, -1) };
    void send(trimmed, last.content);
  };

  const remove = (id: string) => {
    setSessions((all) => all.filter((s) => s.id !== id));
    if (activeId === id) setActiveId(null);
  };

  const newSession = () => { setActiveId(null); setError(null); setShowHistory(false); setDraft(""); inputRef.current?.focus(); };

  const history = (
    <div className="tutor-history">
      <button className="btn btn-primary" style={{ width: "100%" }} onClick={newSession}>
        <MessageSquarePlus size={16} /> New session
      </button>
      <div className="th-list">
        {sessions.length === 0 && <p className="faint small" style={{ padding: "8px 4px" }}>Past sessions appear here.</p>}
        {sessions.map((s) => (
          <div key={s.id} className={`th-item${s.id === activeId ? " active" : ""}`}>
            <button className="th-open" onClick={() => { setActiveId(s.id); setShowHistory(false); setError(null); }}>
              <span className="truncate">{s.title || "Session"}</span>
              <span className="faint small">{ago(s.updated)} · {s.messages.filter((m) => m.role === "user").length} turns</span>
            </button>
            <button className="th-del" aria-label="Delete session" onClick={() => remove(s.id)}><Trash2 size={14} /></button>
          </div>
        ))}
      </div>
    </div>
  );

  // Weakest first: lowest predicted retention among reviewed topics, then unreviewed ones
  const weakest = (topics.data?.topics ?? []).slice().sort((a, b) =>
    (a.retention === null ? 2 : a.retention) - (b.retention === null ? 2 : b.retention));

  return (
    <div className="tutor-shell">
      <aside className="tutor-side">{history}</aside>

      <section className="tutor-main">
        <header className="tutor-head">
          <div style={{ minWidth: 0 }}>
            <div className="tutor-title truncate">{active ? active.title || "Session" : "Tutor"}</div>
            <div className="faint small">{active ? `Started ${ago(active.created)}` : "A Socratic coach that knows your cards and review history"}</div>
          </div>
          <span className="spacer" />
          <button className="btn btn-sm tutor-history-btn" onClick={() => setShowHistory(true)}><History size={14} /> Sessions</button>
          {active && <button className="btn btn-sm" onClick={newSession}><MessageSquarePlus size={14} /> New</button>}
        </header>

        <div className="tutor-scroll" ref={scrollRef}>
          {!active ? (
            <div className="tutor-welcome">
              <div className="tw-icon"><GraduationCap size={28} /></div>
              <h2>What should we work on?</h2>
              <p className="muted">The tutor reads your cards and review history, asks questions, and pushes on the "why".</p>
              <div className="starters">
                {STARTERS.map((s) => (
                  <button key={s.title} className="starter" disabled={busy} onClick={() => startSession(s.title, s.focus, s.message)}>
                    <span className="starter-icon">{s.icon}</span>
                    <span><b>{s.title}</b><span className="faint small">{s.hint}</span></span>
                  </button>
                ))}
              </div>
              {weakest.length > 0 && (
                <>
                  <div className="label" style={{ marginTop: 22, marginBottom: 8 }}>Or pick a topic</div>
                  <div className="row row-wrap" style={{ justifyContent: "center" }}>
                    {weakest.slice(0, 12).map((t: TutorTopic) => (
                      <button key={t.topic} className="chip" disabled={busy}
                        onClick={() => startSession(t.topic, `topic: ${t.topic}`, `Let's go through ${t.topic}.`)}>
                        {t.topic} <span className="faint">{t.cards}</span>
                      </button>
                    ))}
                  </div>
                </>
              )}
            </div>
          ) : (
            <div className="messages">
              {active.messages.map((m, i) => <MessageView key={i} m={m} />)}
              {busy && (
                <div className="msg assistant">
                  <div className="avatar"><GraduationCap size={16} /></div>
                  <div className="typing"><span /><span /><span /></div>
                </div>
              )}
              {error && !busy && (
                <div className="error-box row" style={{ marginLeft: 44 }}>
                  <span>The tutor didn't answer — {error}</span>
                  <span className="spacer" />
                  <button className="btn btn-sm" onClick={retry}>Retry</button>
                </div>
              )}
            </div>
          )}
        </div>

        <div className="composer-wrap">
          <div className="composer">
            <textarea ref={inputRef} rows={1} value={draft} placeholder={active ? "Your answer…" : "Ask about anything in your cards…"}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  submit();
                }
              }} />
            <button className="send" disabled={!draft.trim() || busy} onClick={submit} aria-label="Send"><ArrowUp size={18} /></button>
          </div>
          <div className="faint small composer-hint">Enter to send · Shift+Enter for a new line · sessions stay in this browser</div>
        </div>
      </section>

      {showHistory && (
        <>
          <div className="overlay" onClick={() => setShowHistory(false)} />
          <div className="drawer history-drawer">
            <div className="drawer-head"><b>Sessions</b><span className="spacer" />
              <button className="btn btn-ghost btn-icon btn-sm" onClick={() => setShowHistory(false)} aria-label="Close"><X size={16} /></button>
            </div>
            <div className="drawer-body">{history}</div>
          </div>
        </>
      )}
    </div>
  );
}
