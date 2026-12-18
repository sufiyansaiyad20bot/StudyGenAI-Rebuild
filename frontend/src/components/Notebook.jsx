import React, { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { go } from "../nav.js";
import { ErrorBox, Spinner } from "../ui.jsx";
import { Robot, useCompanion } from "../companion.jsx";
import { useStudyTimer } from "../study.js";
import SourcesTab from "./SourcesTab.jsx";
import ChatTab from "./ChatTab.jsx";
import QuizTab from "./QuizTab.jsx";
import RevisionTab from "./RevisionTab.jsx";

const TABS = [
  ["sources", "Sources"],
  ["ask", "Ask AI"],
  ["quizzes", "Quizzes"],
  ["revision", "Revision"],
];

export default function Notebook({ id, tab }) {
  const [nb, setNb] = useState(null);
  const [error, setError] = useState("");
  const [srcData, setSrcData] = useState(null);
  const [selected, setSelected] = useState(() => {
    try { return JSON.parse(localStorage.getItem(`sg_sel_${id}`) || "null"); } catch { return null; }
  });
  const alive = useRef(true);
  const bot = useCompanion();
  useStudyTimer(id, tab, bot.achievements);

  const loadSources = useCallback(async () => {
    try {
      const d = await api(`/notebooks/${id}/sources`);
      if (alive.current) setSrcData(d);
    } catch (e) {
      if (alive.current && e.status === 404) setError(e.message);
    }
  }, [id]);

  useEffect(() => {
    alive.current = true;
    (async () => {
      try {
        const r = await api(`/notebooks/${id}`);
        if (alive.current) setNb(r.notebook);
      } catch (e) { if (alive.current) setError(e.message); }
    })();
    loadSources();
    return () => { alive.current = false; };
  }, [id, loadSources]);

  // Poll while any file is still being processed (stops by itself when all are done).
  const anyProcessing = srcData && srcData.sources.some((s) => s.status === "processing");
  useEffect(() => {
    if (!anyProcessing) return undefined;
    const t = setInterval(loadSources, 1500);
    return () => clearInterval(t);
  }, [anyProcessing, loadSources]);

  const sources = srcData ? srcData.sources : [];
  const ready = sources.filter((s) => s.status === "ready");
  // Selection defaults to "all ready sources" until the student changes it.
  const selectedIds = selected === null ? ready.map((s) => s.id) : selected.filter((sid) => ready.some((s) => s.id === sid));
  const setSel = (ids) => {
    setSelected(ids);
    try { localStorage.setItem(`sg_sel_${id}`, JSON.stringify(ids)); } catch { /* ignore */ }
  };

  if (error) return (
    <div className="page"><div className="center-screen">
      <ErrorBox message={error} /><button className="btn primary" onClick={() => go("/")}>Back to notebooks</button>
    </div></div>
  );
  if (!nb) return <div className="center-screen"><Spinner label="Opening notebook…" /></div>;

  const shared = { bot, nid: id, sources, ready, selectedIds, setSel, reloadSources: loadSources, srcData };
  return (
    <div className="page nb-page">
      <header className="topbar">
        <button className="back" onClick={() => go("/")} aria-label="Back to all notebooks">← Notebooks</button>
        <h1 className="nb-title" title={nb.title}>{nb.title}</h1>
        <div className="topbar-right">
          <Robot size={40} bubble="below" />
          <button className="avatar-btn" onClick={() => go("/profile")} aria-label="Open your profile"><span className="avatar">Me</span></button>
        </div>
      </header>
      <nav className="tabs" role="tablist" aria-label="Notebook sections">
        {TABS.map(([key, label]) => (
          <button key={key} role="tab" aria-selected={tab === key} className={tab === key ? "tab active" : "tab"}
            onClick={() => go(`/nb/${id}/${key}`)}>{label}</button>
        ))}
      </nav>
      <main className="nb-body">
        {tab === "sources" && <SourcesTab {...shared} />}
        {tab === "ask" && <ChatTab {...shared} />}
        {tab === "quizzes" && <QuizTab {...shared} />}
        {tab === "revision" && <RevisionTab {...shared} />}
      </main>
    </div>
  );
}
