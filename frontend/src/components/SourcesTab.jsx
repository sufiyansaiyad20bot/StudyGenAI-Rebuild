import React, { useRef, useState } from "react";
import { api, fmtBytes } from "../api.js";
import { Confirm, useToast } from "../ui.jsx";

const STATUS = { processing: "Processing…", ready: "Ready", failed: "Failed" };

function SourceRow({ s, checked, onToggle, onChanged }) {
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);

  const toggleInfo = async () => {
    setOpen(!open);
    if (!open && !detail) {
      try { setDetail((await api(`/sources/${s.id}`)).source); } catch (e) { toast(e.message, "error"); }
    }
  };
  const retry = async () => {
    if (busy) return;
    setBusy(true);
    try { await api(`/sources/${s.id}/retry`, { method: "POST" }); await onChanged(); }
    catch (e) { toast(e.message, "error"); }
    finally { setBusy(false); }
  };

  return (
    <li className={`source ${s.status}`}>
      <div className="source-main">
        <input type="checkbox" checked={checked} disabled={s.status !== "ready"} onChange={onToggle}
          aria-label={`Use ${s.filename} for questions and quizzes`} />
        <span className={`ext ${s.ext}`}>{s.ext.toUpperCase()}</span>
        <div className="source-name">
          <strong title={s.filename}>{s.filename}</strong>
          <span className="muted small">
            {fmtBytes(s.size_bytes)}
            {s.status === "ready" && ` · ${s.page_count ? s.page_count + " pages · " : ""}${s.chunk_count} passages`}
          </span>
        </div>
        <span className={`pill ${s.status}`}>{s.status === "processing" && <span className="spinner tiny" />}{STATUS[s.status] || s.status}</span>
        <div className="source-actions">
          <button className="btn small ghost" onClick={toggleInfo} aria-expanded={open}>{open ? "Hide info" : "Info"}</button>
          {(s.status === "failed" || s.needs_reindex) && <button className="btn small" onClick={retry} disabled={busy}>Retry</button>}
          <button className="btn small ghost danger-text" onClick={() => setConfirm(true)}>Delete</button>
        </div>
      </div>
      {s.status === "failed" && <p className="source-error" role="alert">{s.error || "Processing failed."}</p>}
      {s.needs_reindex && <p className="source-error">The local search model is now available — press Retry to add smarter (meaning-based) search for this file.</p>}
      {open && (
        <div className="source-info">
          <dl>
            <dt>File type</dt><dd>{s.ext.toUpperCase()}</dd>
            <dt>Size</dt><dd>{fmtBytes(s.size_bytes)}</dd>
            <dt>Uploaded</dt><dd>{new Date(s.created_at).toLocaleString()}</dd>
            {s.status === "ready" && <><dt>Text length</dt><dd>{s.char_count.toLocaleString()} characters in {s.chunk_count} passages</dd></>}
          </dl>
          {detail && detail.preview && <><p className="muted small">Start of the extracted text:</p><pre className="preview">{detail.preview}</pre></>}
        </div>
      )}
      {confirm && (
        <Confirm title="Delete this source?" text={`“${s.filename}” will be removed along with its indexed passages and revision note.`}
          onClose={() => setConfirm(false)}
          onConfirm={async () => {
            try { await api(`/sources/${s.id}`, { method: "DELETE" }); setConfirm(false); await onChanged(); toast("Source deleted."); }
            catch (e) { toast(e.message, "error"); }
          }} />
      )}
    </li>
  );
}

export default function SourcesTab({ nid, sources, ready, selectedIds, setSel, reloadSources, srcData }) {
  const toast = useToast();
  const input = useRef(null);
  const [uploading, setUploading] = useState(false);
  const [drag, setDrag] = useState(false);
  const used = srcData ? srcData.used_bytes : 0;
  const limit = srcData ? srcData.limit_bytes : 1;
  const pct = Math.min(100, (used / limit) * 100);

  const upload = async (fileList) => {
    const files = Array.from(fileList || []);
    if (!files.length || uploading) return;
    setUploading(true);
    try {
      const form = new FormData();
      files.forEach((f) => form.append("files", f));
      const r = await api(`/notebooks/${nid}/sources`, { method: "POST", form, timeout: 300000 });
      r.results.forEach((x) => { if (!x.ok) toast(`${x.filename}: ${x.error}`, "error"); });
      if (r.results.some((x) => x.ok)) toast("Upload complete — processing your files…");
      await reloadSources();
    } catch (e) {
      toast(e.message, "error");
    } finally {
      setUploading(false);
      if (input.current) input.current.value = "";
    }
  };

  const toggle = (id) => setSel(selectedIds.includes(id) ? selectedIds.filter((x) => x !== id) : [...selectedIds, id]);

  return (
    <div className="sources-tab">
      <div className={`dropzone ${drag ? "drag" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files); }}>
        <p className="display">Add your study material</p>
        <p className="muted">Drop PDF, DOCX or TXT files here, or</p>
        <button className="btn primary" onClick={() => input.current && input.current.click()} disabled={uploading}>
          {uploading ? "Uploading…" : "Choose files"}
        </button>
        <input ref={input} type="file" multiple accept=".pdf,.docx,.txt" hidden onChange={(e) => upload(e.target.files)} />
        <p className="muted small">Text-based files only (scanned PDFs need OCR first). Up to {srcData ? fmtBytes(srcData.file_limit_bytes) : "20 MB"} per file.</p>
      </div>
      <div className="usage" aria-label="Notebook storage used">
        <div className="bar"><span style={{ width: `${pct}%` }} className={pct > 90 ? "hot" : ""} /></div>
        <span className="muted small">{fmtBytes(used)} of {fmtBytes(limit)} used</span>
      </div>
      {sources.length === 0 ? (
        <div className="empty-lite"><p className="display">No sources yet</p><p className="muted">Upload a file to start asking questions about it.</p></div>
      ) : (
        <>
          <div className="row between">
            <h2 className="h3">Sources <span className="muted small">({selectedIds.length} of {ready.length} selected for questions &amp; quizzes)</span></h2>
            <div className="row">
              <button className="btn small ghost" onClick={() => setSel(ready.map((s) => s.id))}>Select all</button>
              <button className="btn small ghost" onClick={() => setSel([])}>Clear</button>
            </div>
          </div>
          <ul className="source-list">
            {sources.map((s) => (
              <SourceRow key={s.id} s={s} checked={selectedIds.includes(s.id)} onToggle={() => toggle(s.id)} onChanged={reloadSources} />
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
