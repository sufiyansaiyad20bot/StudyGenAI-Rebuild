import React, { useEffect, useState } from "react";
import { api, fmtDuration } from "../api.js";
import { go } from "../nav.js";
import { BarChart, HBars, LineChart } from "../charts.jsx";
import { Robot, useCompanion } from "../companion.jsx";
import { ErrorBox, Spinner, useAsync, useToast } from "../ui.jsx";
import { useTheme } from "../theme.jsx";

const weekday = (d) => new Date(d + "T00:00:00").toLocaleDateString(undefined, { weekday: "short" });
const shortDate = (d) => new Date(d + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short" });
const minutes = (s) => Math.round(s / 60);

export default function Profile({ user, onUser, onSignOut }) {
  const toast = useToast();
  const bot = useCompanion();
  const { theme, toggle } = useTheme();
  const tz = -new Date().getTimezoneOffset();
  const data = useAsync(() => api(`/profile/overview?tz_offset_minutes=${tz}`), []);
  const [name, setName] = useState(user.name);
  const [level, setLevel] = useState(user.level);
  const [robotMode, setRobotMode] = useState(user.robot_mode);
  const [busy, setBusy] = useState(false);
const [exporting, setExporting] = useState(false);
  const dirty = name.trim() !== user.name || level !== user.level || robotMode !== user.robot_mode;

  useEffect(() => { if (data.data) bot.achievements(data.data.newly_unlocked); /* eslint-disable-next-line */ }, [data.data]);

  const save = async (e) => {
    e.preventDefault();
    if (busy || !dirty || !name.trim()) return;
    setBusy(true);
    try {
      const r = await api("/auth/profile", { method: "PUT", body: { name: name.trim(), level, robot_mode: robotMode } });
      onUser(r.user);
      toast("Profile saved.");
    } catch (err) { toast(err.message, "error"); } finally { setBusy(false); }
  };

  const exportData = async () => {
    setExporting(true);
    try {
      const r = await api("/export", { timeout: 120000 });
      const blob = new Blob([JSON.stringify(r, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `studygen-export-${user.email}.json`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      toast("Your data has been downloaded as a JSON file.");
    } catch (e) { toast(e.message, "error"); } finally { setExporting(false); }
  };

  const s = data.data ? data.data.stats : null;
  const lv = s ? s.level : null;
  return (
    <div className="page">
      <header className="topbar">
        <button className="back" onClick={() => go("/")}>← Notebooks</button>
        <h1 className="nb-title">Your study profile</h1>
        <div className="topbar-right"><Robot size={40} bubble="below" /></div>
      </header>
      <main className="profile">
        {data.loading && !s && <Spinner label="Loading your study profile…" />}
        {data.error && <ErrorBox message={data.error} onRetry={data.reload} />}
        {s && (
          <>
            <section className="level-card" aria-label="Level and progress">
              <div className="level-badge" aria-label={`Level ${lv.level}`}>{lv.level}</div>
              <div>
                <p className="eyebrow">{lv.title}</p>
                <h1>{user.name}</h1>
                <div className="xp-track" role="progressbar" aria-valuemin={0} aria-valuemax={lv.next_level_xp} aria-valuenow={lv.xp} aria-label="Experience points">
                  <div className="xp-fill" style={{ width: `${Math.round(lv.progress * 100)}%` }} />
                </div>
                <span className="small" style={{ opacity: 0.85 }}>{lv.xp} XP · {lv.next_level_xp - lv.xp} XP to level {lv.level + 1}</span>
              </div>
            </section>

            <section aria-label="Study time">
              <div className="stat-grid">
                <div className="stat"><b>{fmtDuration(s.today_seconds)}</b><span>studied today</span></div>
                <div className="stat"><b>{fmtDuration(s.week_seconds)}</b><span>last 7 days</span></div>
                <div className="stat"><b>{fmtDuration(s.total_seconds)}</b><span>total active study time</span></div>
                <div className="stat"><b>{s.current_streak}</b><span>day streak (best {s.longest_streak})</span></div>
                <div className="stat"><b>{s.sessions}</b><span>study sessions</span></div>
                <div className="stat"><b>{s.notebooks}</b><span>notebooks</span></div>
                <div className="stat"><b>{s.documents_studied}</b><span>documents studied</span></div>
                <div className="stat"><b>{s.questions_asked}</b><span>AI questions asked</span></div>
                <div className="stat"><b>{s.quizzes_taken}</b><span>quizzes completed</span></div>
                <div className="stat"><b>{s.average_quiz_percent === null ? "—" : `${s.average_quiz_percent}%`}</b><span>average quiz accuracy</span></div>
                <div className="stat"><b>{s.notes_reviewed}</b><span>revision notes reviewed</span></div>
                <div className="stat"><b>{s.notes_generated}</b><span>notes created</span></div>
              </div>
              <p className="muted small" style={{ marginTop: ".6rem" }}>Study time counts only moments when you're actively working in a notebook with this tab open. Idle time isn't counted.</p>
            </section>

            <div className="grid-2">
              <section className="card-paper">
                <h2 className="h3">This week</h2>
                <BarChart caption="Minutes studied per day over the last 7 days" unit="min"
                  data={s.last_7_days.map((d) => ({ label: weekday(d.date), value: minutes(d.seconds) }))} />
              </section>
              <section className="card-paper">
                <h2 className="h3">Study time trend</h2>
                <LineChart caption="Minutes studied per day over the last 14 days" unit="min"
                  data={s.last_14_days.map((d) => ({ label: shortDate(d.date), value: minutes(d.seconds) }))} labelEvery={3} />
              </section>
              <section className="card-paper">
                <h2 className="h3">Quiz performance</h2>
                {s.recent_quizzes.length === 0
                  ? <p className="muted">Complete a quiz and your scores will appear here.</p>
                  : <BarChart caption="Percent score of your most recent quizzes" unit="%" color="var(--rose)"
                      data={s.recent_quizzes.map((q, i) => ({ label: `#${i + 1}`, value: Math.round(q.percent) }))} />}
              </section>
              <section className="card-paper">
                <h2 className="h3">By notebook</h2>
                {s.by_notebook.length === 0
                  ? <p className="muted">No notebooks yet.</p>
                  : <HBars caption="Study time per notebook" rows={s.by_notebook.map((n) => ({ label: n.title, value: n.study_seconds, text: fmtDuration(n.study_seconds) }))} />}
                {s.by_notebook.length > 0 && (
                  <p className="muted small" style={{ marginTop: ".8rem" }}>
                    {s.by_notebook.map((n) => `${n.title}: ${n.questions} questions, ${n.quizzes} quizzes`).join(" · ")}
                  </p>
                )}
              </section>
            </div>

            <section className="card-paper" aria-label="Achievements">
              <h2 className="h3">Achievements <span className="muted small">({data.data.achievements.filter((a) => a.unlocked).length} of {data.data.achievements.length})</span></h2>
              <div className="ach-grid">
                {data.data.achievements.map((a) => (
                  <div key={a.key} className={`ach ${a.unlocked ? "" : "locked"}`}>
                    <span className="ach-icon" aria-hidden="true">{a.unlocked ? "✓" : "·"}</span>
                    <div><b>{a.title}</b><span>{a.description}</span>
                      {a.unlocked && <span className="small" style={{ display: "block" }}>Unlocked {new Date(a.unlocked_at).toLocaleDateString()}</span>}
                      {!a.unlocked && <span className="small" style={{ display: "block" }}>Locked</span>}</div>
                  </div>
                ))}
              </div>
            </section>

            <section className="card-paper" aria-label="Recent sessions">
              <h2 className="h3">Recent study sessions</h2>
              {s.recent_sessions.length === 0
                ? <p className="muted">Sessions longer than 30 seconds will show up here.</p>
                : <ul className="sess">{s.recent_sessions.map((r, i) => (
                    <li key={i}><span><b>{r.notebook}</b> <span className="muted">· {r.section}</span></span>
                      <span className="muted">{new Date(r.started_at).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })} · {fmtDuration(r.seconds)}</span></li>
                  ))}</ul>}
            </section>
          </>
        )}

        <form className="card-paper" onSubmit={save} aria-label="Account and settings">
          <h2 className="h3">Account &amp; settings</h2>
          <div className="grid-2">
            <div>
              <label>Name<input value={name} maxLength={60} onChange={(e) => setName(e.target.value)} /></label>
              <label>Email<input value={user.email} disabled /></label>
              <label>Learning level
                <select value={level} onChange={(e) => setLevel(e.target.value)}>
                  <option value="beginner">Beginner: explain simply</option>
                  <option value="intermediate">Intermediate</option>
                  <option value="advanced">Advanced: be precise</option>
                </select>
              </label>
            </div>
            <fieldset style={{ border: 0, padding: 0, margin: 0 }}>
              <legend style={{ fontWeight: 600, fontSize: ".88rem", marginBottom: ".4rem" }}>Study companion (robot)</legend>
              <div className="seg" role="radiogroup" aria-label="Study companion">
                {[["full", "Animations + messages"], ["quiet", "Animations only"], ["off", "Hidden"]].map(([v, label]) => (
                  <label key={v}><input type="radio" name="robot" value={v} checked={robotMode === v} onChange={() => setRobotMode(v)} /><span>{label}</span></label>
                ))}
              </div>
              <p className="muted small">The robot never blocks anything and rarely speaks. Turn it off any time.</p>
              <p className="muted small">Member since {new Date(user.created_at).toLocaleDateString()}</p>
            </fieldset>
          </div>
          <div className="row end">
            <label style={{ display: "flex", alignItems: "center", gap: ".5rem" }}>
              <input type="checkbox" checked={theme === "dark"} onChange={toggle} /> Dark mode
            </label>
            <button className="btn ghost" onClick={exportData}>Export your data (JSON)</button>
            <button className="btn primary" disabled={!dirty || busy}>{busy ? "Saving…" : "Save changes"}</button>
            <button type="button" className="btn ghost" onClick={onSignOut}>Sign out</button>
          </div>
        </form>
      </main>
    </div>
  );
}
