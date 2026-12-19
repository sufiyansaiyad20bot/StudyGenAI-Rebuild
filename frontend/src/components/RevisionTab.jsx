import React, { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { ErrorBox, Spinner, useToast } from "../ui.jsx";

function Sticky({ item, i, onGenerate, onReviewed, busy, fresh, reviewed }) {
  const n = item.note;
  const generating = item.status === "generating";
  return (
    <article className={`sticky ${fresh ? "fresh" : ""}`}>
      <header>
        <h3 title={item.filename}>{n ? n.title : item.filename}</h3>
        {n && <span className="muted small">from {item.filename}</span>}
      </header>
      {generating && <Spinner label={n ? "Updating notes…" : "Writing notes…"} />}
      {item.status === "failed" && <p className="source-error" role="alert">{item.error}</p>}
      {n && (
        <div className="note-body">
          <p>{n.summary}</p>
          {n.definitions.length > 0 && (<><h4>Definitions</h4><dl>{n.definitions.map((d, k) => <React.Fragment key={k}><dt>{d.term}</dt><dd>{d.meaning}</dd></React.Fragment>)}</dl></>)}
          {n.key_concepts.length > 0 && (<><h4>Key concepts</h4><ul>{n.key_concepts.map((c, k) => <li key={k}>{c}</li>)}</ul></>)}
          {n.important_facts.length > 0 && (<><h4>Important facts</h4><ul>{n.important_facts.map((c, k) => <li key={k}>{c}</li>)}</ul></>)}
        </div>
      )}
      {!n && !generating && item.source_status === "ready" && <p className="muted">No notes yet for this document.</p>}
      {item.source_status !== "ready" && <p className="muted">This source isn't ready, so notes can't be made yet.</p>}
          {item.source_status === "ready" && !generating && (
        <div className="row">
          <button className="btn small" disabled={busy} onClick={() => onGenerate(item.source_id)}>{n ? "Regenerate notes" : "Create notes"}</button>
          {n && (reviewed
            ? <span className="reviewed">✓ Reviewed today</span>
            : <button className="btn small ghost" onClick={() => onReviewed(item.source_id)}>Mark as reviewed</button>)}
          {n && <button className="btn small ghost" onClick={() => downloadNote(item.source_id, n.title || item.filename)}>Download</button>}
        </div>
      )}
    </article>
  );
}

export default function RevisionTab({ bot, nid, sources }) {
  const toast = useToast();
  const [items, setItems] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [fresh, setFresh] = useState({});      // source ids whose note just finished
  const [reviewed, setReviewed] = useState({}); // source ids reviewed in this visit
  const prev = useRef({});

  const load = useCallback(async () => {
    try {
      const notes = (await api(`/notebooks/${nid}/notes`)).notes;
      const done = notes.filter((x) => prev.current[x.source_id] === "generating" && x.status === "ready").map((x) => x.source_id);
      if (done.length) {  // a note finished while we were watching: subtle completion moment
        setFresh((f) => ({ ...f, ...Object.fromEntries(done.map((id) => [id, true])) }));
        bot.celebrate("Notes ready!");
      }
      prev.current = Object.fromEntries(notes.map((x) => [x.source_id, x.status]));
      setItems(notes); setError("");
    }
    catch (e) { setError(e.message); }
  }, [nid]);
  useEffect(() => { load(); }, [load, sources.length]);

  const anyGen = items && items.some((x) => x.status === "generating");
  useEffect(() => {
    if (!anyGen) return undefined;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [anyGen, load]);

  const generate = async (sid) => {
    if (busy) return;
    setBusy(true);
    try { await api(`/sources/${sid}/note`, { method: "POST" }); setFresh((f) => ({ ...f, [sid]: false })); await load(); }
    catch (e) { toast(e.message, "error"); }
    finally { setBusy(false); }
  };

  const markReviewed = async (sid) => {
    try {
      const r = await api(`/sources/${sid}/note/reviewed`, { method: "POST" });
      setReviewed((x) => ({ ...x, [sid]: true }));
      bot.nod();
      bot.achievements(r.new_achievements);
    } catch (e) { toast(e.message, "error"); }
  };

  const downloadNote = async (sid, title) => {
    try {
      const r = await api(`/sources/${sid}/note/export`, { timeout: 30000 });
      const blob = new Blob([r.content], { type: "text/markdown" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = r.filename || `notes-${title.replace(/\s+/g, "_")}.md`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      toast("Notes downloaded.");
    } catch (e) { toast(e.message, "error"); }
  };

  const generateAll = async () => {
    const todo = items.filter((x) => x.source_status === "ready" && !x.note && x.status !== "generating");
    for (const x of todo) { // sequential, so provider rate limits are respected
      // eslint-disable-next-line no-await-in-loop
      await generate(x.source_id);
    }
  };

  if (error) return <ErrorBox message={error} onRetry={load} />;
  if (!items) return <Spinner label="Loading revision notes…" />;
  if (items.length === 0)
    return <div className="empty-lite"><p className="display">Nothing to revise yet</p><p className="muted">Add a source and its revision note will appear here as a sticky note.</p></div>;
  const missing = items.filter((x) => x.source_status === "ready" && !x.note && x.status !== "generating").length;
  return (
    <div className="revision">
      <div className="row between">
        <p className="muted">One note per document. Regenerating updates the same note — it never creates a duplicate.</p>
        {missing > 1 && <button className="btn" onClick={generateAll} disabled={busy}>Create notes for all ({missing})</button>}
      </div>
      <div className="stickies">
        {items.map((it, i) => <Sticky key={it.source_id} item={it} i={i} onGenerate={generate} onReviewed={markReviewed} busy={busy} fresh={!!fresh[it.source_id]} reviewed={!!reviewed[it.source_id]} />)}
      </div>
    </div>
  );
}
