import React, { useEffect, useRef, useState } from "react";
import { api, fmtDuration } from "../api.js";
import { go } from "../nav.js";
import { Robot, useCompanion } from "../companion.jsx";
import { Confirm, ErrorBox, Modal, Spinner, useAsync, useToast } from "../ui.jsx";

const QUOTES = [
  "Small steps every day add up to big results.",
  "Today's notes are tomorrow's confidence.",
  "Curiosity is the best study technique.",
  "Understanding beats memorising. Ask why.",
];

function greeting() {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

function BookCard({ nb, onRename, onDelete }) {
  const [menu, setMenu] = useState(false);
  const ref = useRef(null);
  useEffect(() => {
    if (!menu) return undefined;
    const close = (e) => ref.current && !ref.current.contains(e.target) && setMenu(false);
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [menu]);
  return (
    <div className={`book c${nb.color % 6}`} ref={ref}>
      <button className="book-open" onClick={() => go(`/nb/${nb.id}/sources`)} aria-label={`Open notebook ${nb.title}`}>
        <span className="spine" aria-hidden="true" />
        <span className="band" aria-hidden="true" />
        <span className="book-label">
          <span className="book-title">{nb.title}</span>
          <span className="book-sub">{nb.source_count ? `${nb.source_count} source${nb.source_count === 1 ? "" : "s"}` : "No sources yet"}</span>
        </span>
        <span className="book-stats">
          <span>{nb.question_count} question{nb.question_count === 1 ? "" : "s"} asked</span>
          <span>{nb.note_count} revision note{nb.note_count === 1 ? "" : "s"}</span>
        </span>
      </button>
      <button className="kebab" aria-label={`Options for ${nb.title}`} aria-haspopup="menu" onClick={() => setMenu(!menu)}>⋯</button>
      {menu && (
        <div className="menu" role="menu">
          <button role="menuitem" onClick={() => { setMenu(false); onRename(nb); }}>Rename</button>
          <button role="menuitem" className="danger-text" onClick={() => { setMenu(false); onDelete(nb); }}>Delete</button>
        </div>
      )}
    </div>
  );
}

export default function Dashboard({ user }) {
  const toast = useToast();
  const bot = useCompanion();
  const list = useAsync(() => api("/notebooks"), []);
  const health = useAsync(() => api("/health"), []);
  const [overview, setOverview] = useState(null);
  const [modal, setModal] = useState(null);
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const quote = useRef(QUOTES[Math.floor(Math.random() * QUOTES.length)]).current;
  const notebooks = list.data ? list.data.notebooks : [];

  useEffect(() => {
    api(`/profile/overview?tz_offset_minutes=${-new Date().getTimezoneOffset()}`)
      .then((o) => { setOverview(o.stats); bot.achievements(o.newly_unlocked); })
      .catch(() => {}); // the hero chips are optional; the shelf must still work
    // eslint-disable-next-line
  }, []);

  const save = async (e) => {
    e.preventDefault();
    if (busy || !title.trim()) return;
    setBusy(true);
    try {
      if (modal.type === "create") {
        const r = await api("/notebooks", { method: "POST", body: { title: title.trim(), color: notebooks.length % 6 } });
        bot.achievements(r.new_achievements);
        setModal(null);
        go(`/nb/${r.notebook.id}/sources`);
      } else {
        await api(`/notebooks/${modal.nb.id}`, { method: "PATCH", body: { title: title.trim() } });
        setModal(null); list.reload(); toast("Notebook renamed.");
      }
    } catch (err) { toast(err.message, "error"); } finally { setBusy(false); }
  };

  const h = health.data;
  return (
    <div className="page">
      <header className="topbar">
        <span className="brand small"><span className="mark">✦</span> Study Gen AI</span>
        <span />
        <div className="topbar-right">
          <button className="avatar-btn" onClick={() => go("/profile")} aria-label="Open your profile">
            <span className="avatar">{user.name.slice(0, 1).toUpperCase()}</span><span className="avatar-name">{user.name}</span>
          </button>
        </div>
      </header>
      <main className="dash">
        <section className="hero">
          <div>
            <p className="eyebrow">Study Gen AI</p>
            <h1>{greeting()}, {user.name.split(" ")[0]}</h1>
            <p className="quote">{quote}</p>
            {overview && (
              <div className="chips" aria-label="Your progress">
                <span className="chip-stat">{overview.current_streak}-day streak</span>
                <span className="chip-stat">{fmtDuration(overview.today_seconds)} studied today</span>
                <span className="chip-stat">Level {overview.level.level} · {overview.level.title}</span>
              </div>
            )}
          </div>
          <div className="hero-bot"><Robot size={96} bubble="left" /></div>
        </section>
        {h && !h.llm_configured && (
          <div className="notice warn">The AI key isn't set yet. Add <code>LLM_API_KEY</code> to <code>backend/.env</code> and restart the backend — until then you can create notebooks and upload files, but answers, quizzes and notes won't work.</div>
        )}
        {h && h.embedding_state === "unavailable" && (
          <div className="notice warn">The local search model could not load (probably the first download needs internet). Search is using keyword matching for now. Run <code>setup.bat</code> again while online, then press Retry on your sources.</div>
        )}
        <div className="dash-head">
          <h2>Your notebooks</h2>
          <button className="btn primary" onClick={() => { setTitle(""); setModal({ type: "create" }); }}>+ Create notebook</button>
        </div>
        {list.loading && !list.data && <Spinner label="Loading notebooks…" />}
        {list.error && <ErrorBox message={list.error} onRetry={list.reload} />}
        {list.data && notebooks.length === 0 && (
          <div className="empty card-paper">
            <p className="display">A fresh shelf, ready for your first notebook.</p>
            <p className="muted">Create one per subject, add your PDFs, then ask questions, take quizzes and build revision notes.</p>
            <button className="btn primary" onClick={() => { setTitle(""); setModal({ type: "create" }); }}>Create your first notebook</button>
          </div>
        )}
        <div className="shelf">
          {notebooks.map((nb) => (
            <BookCard key={nb.id} nb={nb}
              onRename={(n) => { setTitle(n.title); setModal({ type: "rename", nb: n }); }}
              onDelete={(n) => setModal({ type: "delete", nb: n })} />
          ))}
        </div>
        <div className="notice warn"><strong>Data persistence:</strong> on the free hosted version, uploads and study records reset when the service sleeps or redeploys. For data that persists across logins, run the app locally with <code>run-all.bat</code> (data stays in <code>backend/data/</code>) or upgrade to Render with a persistent disk.</div>
      </main>
      {modal && modal.type !== "delete" && (
        <Modal title={modal.type === "create" ? "New notebook" : "Rename notebook"} onClose={() => setModal(null)}>
          <form onSubmit={save}>
            <label>Notebook name
              <input autoFocus value={title} maxLength={80} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Operating Systems" />
            </label>
            <div className="row end">
              <button type="button" className="btn ghost" onClick={() => setModal(null)}>Cancel</button>
              <button className="btn primary" disabled={busy || !title.trim()}>{busy ? "Saving…" : modal.type === "create" ? "Create" : "Save"}</button>
            </div>
          </form>
        </Modal>
      )}
      {modal && modal.type === "delete" && (
        <Confirm title={`Delete “${modal.nb.title}”?`}
          text="This permanently removes the notebook with its sources, chat, quiz and revision notes. Your study time is kept in your totals. This cannot be undone."
          onClose={() => setModal(null)}
          onConfirm={async () => {
            try { await api(`/notebooks/${modal.nb.id}`, { method: "DELETE" }); setModal(null); list.reload(); toast("Notebook deleted."); }
            catch (e) { toast(e.message, "error"); }
          }} />
      )}
    </div>
  );
}
