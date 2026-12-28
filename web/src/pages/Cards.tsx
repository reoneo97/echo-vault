import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ArrowDown, ArrowUp, Layers, Plus, Search } from "lucide-react";
import { api } from "../lib/api";
import { makeEvent, newCardId, reviewDay } from "../lib/events";
import { useResource, useSync } from "../lib/sync";
import { dueLabel, noteTitle, noteTopic } from "../lib/format";
import type { CardFields, CardType, DeckCard } from "../lib/types";
import { CardDrawer } from "../components/CardDrawer";
import { CardEditor } from "../components/CardEditor";
import { Empty, ErrorBox, Skeleton, TypeBadge, useToast } from "../components/ui";
import { StarButton } from "../components/StarButton";
import { isImportant, toggleImportant } from "../lib/important";

type Status = "all" | "starred" | "due" | "new" | "learning" | "mature" | "struggling";
type SortKey = "due" | "created" | "lapses" | "interval";

const STATUS: { key: Status; label: string }[] = [
  { key: "all", label: "All" }, { key: "starred", label: "★ Starred" }, { key: "due", label: "Due" }, { key: "new", label: "New" },
  { key: "learning", label: "Learning" }, { key: "mature", label: "Mature" }, { key: "struggling", label: "Struggling" },
];

function statusOf(c: DeckCard): Exclude<Status, "all" | "starred" | "due" | "struggling"> {
  if (c.history.length === 0) return "new";
  return c.interval >= 21 ? "mature" : "learning";
}

const plain = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">");

/** Raw card fields -> the camelCase/HTML shape the list shows, for optimistic updates before the server re-renders. */
function applyLocal(c: DeckCard, f: Partial<CardFields>): DeckCard {
  const esc = (s: string) => `<p>${s.replace(/&/g, "&amp;").replace(/</g, "&lt;")}</p>`;
  return {
    ...c, pending: true,
    ...(f.type ? { type: f.type } : {}),
    ...(f.question !== undefined ? { question: f.question, question_html: esc(f.question) } : {}),
    ...(f.answer !== undefined ? { answer: f.answer, answer_html: esc(f.answer) } : {}),
    ...(f.choices ? { choices: f.choices } : {}),
    ...(f.correctIndex !== undefined ? { correct_index: f.correctIndex } : {}),
    ...(f.correctValue !== undefined ? { correct_value: f.correctValue } : {}),
    ...(f.explanation !== undefined ? { explanation: f.explanation, explanation_html: f.explanation ? esc(f.explanation) : undefined } : {}),
    ...(f.tags ? { tags: f.tags } : {}),
  };
}

export default function Cards() {
  const today = reviewDay();
  const res = useResource(() => api.cards(today), [today]);
  const { enqueue } = useSync();
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const [q, setQ] = useState("");
  const [type, setType] = useState<CardType | "all">("all");
  const [status, setStatus] = useState<Status>("all");
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "due", dir: 1 });
  const [selected, setSelected] = useState<string | null>(null);
  const [editing, setEditing] = useState<DeckCard | "new" | null>(null);
  const topic = params.get("topic") ?? "all";

  const all = res.data?.cards ?? [];
  // Deep link from the tutor: /cards?card=<id> opens that card
  const linked = params.get("card");
  useEffect(() => {
    if (linked && all.some((c) => c.id === linked)) {
      setSelected(linked);
      setParams((p) => { p.delete("card"); return p; }, { replace: true });
    }
  }, [linked, all, setParams]);
  const topics = useMemo(() => [...new Set(all.map((c) => noteTopic(c.source_note)))].sort(), [all]);

  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const out = all.filter((c) => {
      if (type !== "all" && c.type !== type) return false;
      if (topic !== "all" && noteTopic(c.source_note) !== topic) return false;
      if (status === "due" && !c.is_due) return false;
      if (status === "starred" && !isImportant(c.tags)) return false;
      if (status === "struggling" && c.lapses < 2) return false;
      if (["new", "learning", "mature"].includes(status) && statusOf(c) !== status) return false;
      if (needle) {
        const hay = `${c.question} ${c.answer} ${(c.choices ?? []).join(" ")} ${c.source_note} ${c.tags.join(" ")}`.toLowerCase();
        if (!hay.includes(needle)) return false;
      }
      return true;
    });
    const val = (c: DeckCard): number | string =>
      sort.key === "due" ? c.due : sort.key === "created" ? c.created_at ?? "" : sort.key === "lapses" ? c.lapses : c.interval;
    return out.sort((a, b) => (val(a) < val(b) ? -1 : val(a) > val(b) ? 1 : 0) * sort.dir);
  }, [all, q, type, status, topic, sort]);

  const card = all.find((c) => c.id === selected) ?? null;

  const patchLocal = (id: string, f: Partial<CardFields>) =>
    res.setData((d) => d && { cards: d.cards.map((c) => (c.id === id ? applyLocal(c, f) : c)) });

  const save = async (fields: Partial<CardFields>, full: CardFields) => {
    if (editing === "new") {
      const id = newCardId();
      setEditing(null);
      const ok = await enqueue(makeEvent("create", { card_id: id, card: full }));
      toast({ text: ok ? "Card created" : "Card saved offline — it'll sync when you're back online" });
      if (ok) { res.reload(); setSelected(id); }
      return;
    }
    if (!editing) return;
    const id = editing.id;
    setEditing(null);
    patchLocal(id, fields);
    const ok = await enqueue(makeEvent("edit", { card_id: id, fields }));
    toast({ text: ok ? "Changes saved" : "Saved offline — will sync when you're back online" });
    if (ok) res.reload();
  };

  const toggleStar = (c: DeckCard) => {
    const tags = toggleImportant(c.tags);
    patchLocal(c.id, { tags });
    void enqueue(makeEvent("edit", { card_id: c.id, fields: { tags } }));
  };

  const remove = async (id: string) => {
    setSelected(null);
    res.setData((d) => d && { cards: d.cards.filter((c) => c.id !== id) });
    const ok = await enqueue(makeEvent("delete", { card_id: id }));
    toast({ text: ok ? "Card deleted" : "Deleted offline — will sync when you're back online" });
  };

  const sortBy = (key: SortKey) => setSort((s) => ({ key, dir: s.key === key ? (-s.dir as 1 | -1) : key === "due" ? 1 : -1 }));
  const SortIcon = ({ k }: { k: SortKey }) => (sort.key === k ? sort.dir === 1 ? <ArrowUp size={12} /> : <ArrowDown size={12} /> : null);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Cards</h1>
          <div className="sub">{res.data ? `${all.length} cards · ${all.filter((c) => c.is_due).length} due` : "Loading…"}</div>
        </div>
        <button className="btn btn-primary" onClick={() => setEditing("new")}><Plus size={16} /> New card</button>
      </div>

      <div className="toolbar">
        <div className="search">
          <Search size={16} />
          <input className="input" placeholder="Search questions, answers, notes…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <select className="select" style={{ width: "auto" }} value={type} onChange={(e) => setType(e.target.value as CardType | "all")} aria-label="Type">
          <option value="all">All types</option><option value="mcq">Multiple choice</option><option value="tf">True / False</option><option value="qa">Q&A</option>
        </select>
        <select className="select" style={{ width: "auto", maxWidth: 220 }} value={topic} aria-label="Topic"
          onChange={(e) => setParams(e.target.value === "all" ? {} : { topic: e.target.value })}>
          <option value="all">All topics</option>
          {topics.map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
      </div>
      <div className="row row-wrap" style={{ gap: 8, marginBottom: 16 }}>
        {STATUS.map((s) => (
          <button key={s.key} className={`chip${status === s.key ? " on" : ""}`} onClick={() => setStatus(s.key)}>{s.label}</button>
        ))}
      </div>

      {res.error && <ErrorBox message={res.error} onRetry={res.reload} />}
      {!res.data && !res.error && <div className="panel panel-pad stack">{[...Array(6)].map((_, i) => <Skeleton key={i} h={36} />)}</div>}

      {res.data && rows.length === 0 && (
        <div className="panel"><Empty icon={<Layers size={24} />} title={all.length ? "No matching cards" : "No cards yet"}>
          {all.length ? "Try a different search or filter." : "Accept cards in Triage or create one."}
        </Empty></div>
      )}

      {rows.length > 0 && (
        <>
          <div className="panel table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th style={{ width: 36 }} aria-label="Starred" />
                  <th>Question</th>
                  <th>Type</th>
                  <th onClick={() => sortBy("due")}>Due <SortIcon k="due" /></th>
                  <th className="num" onClick={() => sortBy("interval")}>Interval <SortIcon k="interval" /></th>
                  <th className="num" onClick={() => sortBy("lapses")}>Lapses <SortIcon k="lapses" /></th>
                  <th onClick={() => sortBy("created")}>Added <SortIcon k="created" /></th>
                </tr>
              </thead>
              <tbody>
                {rows.map((c) => (
                  <tr key={c.id} className={c.id === selected ? "sel" : ""} onClick={() => setSelected(c.id)}>
                    <td><StarButton on={isImportant(c.tags)} onToggle={() => toggleStar(c)} size={15} /></td>
                    <td className="q-cell">
                      <div className="q">{plain(c.question_html)}</div>
                      <div className="n">{noteTitle(c.source_note)}{c.pending && " · saving…"}</div>
                    </td>
                    <td><TypeBadge type={c.type} /></td>
                    <td>{c.history.length === 0 ? <span className="badge badge-new">New</span> : c.is_due ? <span className="badge badge-due">{dueLabel(c.due, today)}</span> : <span className="muted small">{dueLabel(c.due, today)}</span>}</td>
                    <td className="num muted">{c.interval}d</td>
                    <td className="num muted">{c.lapses || "–"}</td>
                    <td className="muted small">{c.created_at ? new Date(c.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="card-list">
            {rows.map((c) => (
              <button key={c.id} className="panel card-row" style={{ textAlign: "left", cursor: "pointer", font: "inherit", color: "inherit" }} onClick={() => setSelected(c.id)}>
                <div className="row"><TypeBadge type={c.type} />{c.is_due && <span className="badge badge-due">due</span>}<span className="spacer" />{isImportant(c.tags) && <span className="star-mark" aria-label="Starred">★</span>}<span className="faint small">{dueLabel(c.due, today)}</span></div>
                <div className="q">{plain(c.question_html)}</div>
                <div className="faint small truncate">{noteTitle(c.source_note)}</div>
              </button>
            ))}
          </div>
        </>
      )}

      {card && !editing && (
        <CardDrawer card={card} today={today} onClose={() => setSelected(null)} onEdit={() => setEditing(card)} onDelete={() => void remove(card.id)} />
      )}
      {editing && <CardEditor card={editing === "new" ? undefined : editing} onCancel={() => setEditing(null)} onSave={(f, full) => void save(f, full)} />}
    </div>
  );
}
