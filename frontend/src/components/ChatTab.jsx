import React, { useCallback, useEffect, useRef, useState } from "react";
import { api, streamPost } from "../api.js";
import { copyText, ErrorBox, Spinner, useToast } from "../ui.jsx";

/*
 * Each request owns its own state. Persisted messages (from the server) are never touched by a failure:
 *   local entries:  { local: true, reqKey, role: "user", content, state: "sending" | "failed" }
 *                   { local: true, reqKey, role: "assistant", state: "streaming" | "failed", text, evidence, error }
 * A failure only turns THAT request's entries into an inline error with Retry.
 */
let counter = 0;
const newKey = () => `req-${Date.now()}-${++counter}`;

function Evidence({ items, enough, provisional }) {
  if (!items || !items.length) return null;
  // Only show retrieved passages as evidence when the AI confirms they support the answer.
  // If enough_evidence is false (or unset), they are just "closest matches" — not relevant.
  const showPassages = enough === true;
  return (
    <section className="evidence" aria-label="Document evidence">
      <h4>Document evidence {provisional && <span className="chip">retrieved locally</span>}</h4>
      {enough === false && <p className="warn-line">The selected sources don't contain enough evidence to answer this from your documents. Try rephrasing or selecting more sources.</p>}
      {showPassages && items.map((e, i) => (
        <figure key={e.ref || i} className="quote-card">
          <figcaption>{e.ref ? `[${e.ref}] ` : ""}{e.filename}{e.page ? ` · page ${e.page}` : ""}</figcaption>
          <blockquote>{e.text}</blockquote>
        </figure>
      ))}
      {showPassages && !provisional && <p className="muted small">Passages above are copied directly from your files.</p>}
    </section>
  );
}

function UserBubble({ m, busy, onCopy, onDelete, onEdit, onRetry, onRestore }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(m.content);
  if (m.local) {
    return (
      <div className="msg user">
        <div className={`bubble ${m.state === "failed" ? "failed" : ""}`}>{m.content}</div>
        {m.state === "failed" && (
          <div className="msg-actions" style={{ opacity: 1 }}>
            <button onClick={() => onRetry(m.reqKey)} disabled={busy}>Retry</button>
            <button onClick={() => onRestore(m)} disabled={busy}>Edit in message box</button>
          </div>
        )}
      </div>
    );
  }
  return (
    <div className="msg user">
      {editing ? (
        <div className="edit-box">
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} maxLength={4000} aria-label="Edit your question" />
          <div className="row end">
            <button className="btn small ghost" onClick={() => { setEditing(false); setText(m.content); }}>Cancel</button>
            <button className="btn small primary" disabled={busy || !text.trim()} onClick={() => { onEdit(m, text); setEditing(false); }}>Resubmit</button>
          </div>
        </div>
      ) : <div className="bubble">{m.content}</div>}
      {!editing && (
        <div className="msg-actions">
          <button onClick={() => onCopy(m.content)}>Copy</button>
          <button onClick={() => { setText(m.content); setEditing(true); }} disabled={busy}>Edit</button>
          <button onClick={() => onDelete(m)} disabled={busy}>Delete</button>
        </div>
      )}
    </div>
  );
}

function AiBubble({ m, busy, isLast, onCopy, onDelete, onFollow, onRetry, onDismiss }) {
  if (m.local && m.state === "failed") {
    return (
      <div className="msg ai">
        <div className="paper-msg error" role="alert">
          <h4>Couldn't get an answer</h4>
          <p className="prewrap">{m.error}</p>
          <div className="row">
            <button className="btn small primary" onClick={() => onRetry(m.reqKey)} disabled={busy}>Retry</button>
            <button className="btn small ghost" onClick={() => onDismiss(m.reqKey)} disabled={busy}>Dismiss</button>
          </div>
        </div>
      </div>
    );
  }
  const streaming = m.local && m.state === "streaming";
  return (
    <div className="msg ai">
      <div className="paper-msg">
        <Evidence items={m.evidence} enough={m.enough_evidence} provisional={streaming} />
        <section className="explain" aria-label="AI explanation">
          <h4>AI explanation <span className="chip">written by AI, not a quote</span></h4>
          {streaming && !m.text
            ? <span className="typing" aria-label="Thinking"><i /><i /><i /></span>
            : <p className={`prewrap ${streaming ? "cursor" : ""}`}>{streaming ? m.text : m.content}</p>}
        </section>
      </div>
      {!streaming && (
        <div className="msg-actions">
          <button onClick={() => onCopy(m.content)}>Copy explanation</button>
          <button onClick={() => onDelete(m)} disabled={busy}>Delete</button>
        </div>
      )}
      {!streaming && isLast && m.follow_ups && m.follow_ups.length > 0 && (
        <div className="followups">
          {m.follow_ups.map((f, i) => <button key={i} className="chip-btn" disabled={busy} onClick={() => onFollow(f)}>{f}</button>)}
        </div>
      )}
    </div>
  );
}

export default function ChatTab({ bot, nid, sources, ready, selectedIds, setSel }) {
  const toast = useToast();
  const [msgs, setMsgs] = useState(null);
  const [loadErr, setLoadErr] = useState("");
  const [input, setInput] = useState("");
  const [panel, setPanel] = useState(() => window.innerWidth > 900);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const reqs = useRef({});          // reqKey -> { text, replaceFrom }
  const scroller = useRef(null);
  const stick = useRef(true);       // follow the stream only while the student is at the bottom

  const load = useCallback(async () => {
    try { setMsgs((await api(`/notebooks/${nid}/messages`)).messages); setLoadErr(""); }
    catch (e) { setLoadErr(e.message); }
  }, [nid]);
  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    const el = scroller.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [msgs]);
  const onScroll = (e) => { const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80; };

  const patch = (reqKey, role, change) =>
    setMsgs((prev) => (prev || []).map((m) => (m.local && m.reqKey === reqKey && m.role === role ? { ...m, ...change } : m)));

  /** Runs one request end to end. Only this request's entries can show an error. */
  const run = async (reqKey) => {
    const { text, replaceFrom } = reqs.current[reqKey];
    if (busyRef.current) return;
    busyRef.current = true; setBusy(true); bot.setThinking(true);
    patch(reqKey, "user", { state: "sending" });
    patch(reqKey, "assistant", { state: "streaming", text: "", evidence: [], error: "" });
    let acc = "", raf = 0, finished = false;
    stick.current = true;
    try {
      await streamPost(`/notebooks/${nid}/chat`, { message: text, source_ids: selectedIds, replace_from: replaceFrom || null }, (ev) => {
        if (ev.type === "evidence") patch(reqKey, "assistant", { evidence: ev.evidence });
        else if (ev.type === "token") {
          acc += ev.text;
          if (!raf) raf = requestAnimationFrame(() => { raf = 0; patch(reqKey, "assistant", { text: acc }); });
        } else if (ev.type === "done") {
          finished = true;
          delete reqs.current[reqKey];
          setMsgs((prev) => [...(prev || []).filter((m) => m.reqKey !== reqKey), ev.user_message, ev.assistant_message]);
          bot.nod();
          if (ev.new_achievements && ev.new_achievements.length) bot.achievements(ev.new_achievements);
        }
      });
      if (replaceFrom) await load(); // an edit replaces later messages on the server: resync once
    } catch (e) {
      if (!finished) {
        patch(reqKey, "user", { state: "failed" });
        patch(reqKey, "assistant", { state: "failed", error: e.message });
      }
    } finally {
      if (raf) cancelAnimationFrame(raf);
      busyRef.current = false; setBusy(false); bot.setThinking(false);
    }
  };

  const start = (text, replaceFrom = null) => {
    const q = text.trim();
    if (!q || busyRef.current) return false;
    if (selectedIds.length === 0) { toast("Select at least one ready source in the panel first.", "error"); return false; }
    const reqKey = newKey();
    reqs.current[reqKey] = { text: q, replaceFrom };
    setMsgs((prev) => {
      const base = replaceFrom ? (prev || []).filter((m) => m.local || m.id < replaceFrom) : (prev || []);
      return [...base, { local: true, reqKey, role: "user", content: q, state: "sending" },
        { local: true, reqKey, role: "assistant", state: "streaming", text: "", evidence: [] }];
    });
    run(reqKey);
    return true;
  };

  const send = () => { if (start(input)) setInput(""); };
  const onKeyDown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } };

  const retry = (reqKey) => { if (reqs.current[reqKey]) run(reqKey); };
  const dismiss = (reqKey) => { delete reqs.current[reqKey]; setMsgs((prev) => prev.filter((m) => m.reqKey !== reqKey)); };
  const restore = (m) => { setInput(m.content); dismiss(m.reqKey); };
  const del = async (m) => {
    try { await api(`/messages/${m.id}`, { method: "DELETE" }); await load(); } catch (e) { toast(e.message, "error"); }
  };
  const copy = async (t) => { const ok = await copyText(t); toast(ok ? "Copied." : "Couldn't copy to the clipboard.", ok ? "info" : "error"); };

  const noReady = ready.length === 0;
  const lastAi = msgs ? [...msgs].reverse().find((m) => m.role === "assistant" && !m.local) : null;
  const common = { busy, onCopy: copy, onDelete: del };

  return (
    <div className={`chat-layout ${panel ? "with-panel" : ""}`}>
      <section className="chat">
        <div className="chat-scroll" ref={scroller} onScroll={onScroll} aria-live="polite">
          {loadErr && <ErrorBox message={loadErr} onRetry={load} />}
          {!msgs && !loadErr && <Spinner label="Loading conversation…" />}
          {msgs && msgs.length === 0 && (
            <div className="empty-lite">
              <p className="display">Ask anything about your sources</p>
              <p className="muted">{noReady ? "Add a source first, then come back here." : "Every answer shows the exact passages it came from, separate from the AI's own explanation."}</p>
            </div>
          )}
          {msgs && msgs.map((m, i) => {
            const key = m.local ? `${m.reqKey}-${m.role}` : m.id;
            return m.role === "user"
              ? <UserBubble key={key} m={m} {...common} onEdit={(msg, t) => start(t, msg.id)} onRetry={retry} onRestore={restore} />
              : <AiBubble key={key} m={m} {...common} isLast={lastAi && m.id === lastAi.id} onFollow={(f) => start(f)} onRetry={retry} onDismiss={dismiss} />;
          })}
        </div>
        <div className="composer">
          <textarea value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={onKeyDown} rows={2} maxLength={4000}
            placeholder={noReady ? "Add a ready source to start asking…" : "Ask a question about your selected sources…  (Enter to send, Shift+Enter for a new line)"}
            disabled={noReady} aria-label="Your question" />
          <button className="btn primary" onClick={send} disabled={busy || !input.trim() || noReady}>{busy ? "Thinking…" : "Ask"}</button>
        </div>
      </section>
      <button className="panel-toggle" onClick={() => setPanel(!panel)} aria-expanded={panel} aria-controls="source-panel">
        {panel ? "Hide sources ›" : "‹ Sources"}
      </button>
      {panel && (
        <aside className="source-panel" id="source-panel" aria-label="Sources">
          <h3>Sources</h3>
          <p className="muted small">Answers use only the ticked files.</p>
          {sources.length === 0 && <p className="muted">No sources yet.</p>}
          <ul>
            {sources.map((s) => (
              <li key={s.id}>
                <label className={s.status !== "ready" ? "dim" : ""}>
                  <input type="checkbox" disabled={s.status !== "ready"} checked={selectedIds.includes(s.id)}
                    onChange={() => setSel(selectedIds.includes(s.id) ? selectedIds.filter((x) => x !== s.id) : [...selectedIds, s.id])} />
                  <span title={s.filename}>{s.filename}</span>
                </label>
                {s.status !== "ready" && <span className={`pill ${s.status}`}>{s.status}</span>}
              </li>
            ))}
          </ul>
        </aside>
      )}
    </div>
  );
}
