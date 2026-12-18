import React, { useState } from "react";
import { api } from "../api.js";

export default function Auth({ onAuthed, notice }) {
  const [mode, setMode] = useState("login");
  const [form, setForm] = useState({ name: "", email: "", password: "", level: "beginner" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  const submit = async (e) => {
    e.preventDefault();
    if (busy) return;
    setError("");
    if (mode === "register" && form.password.length < 8) { setError("Use a password with at least 8 characters."); return; }
    setBusy(true);
    try {
      const r = mode === "login"
        ? await api("/auth/login", { method: "POST", body: { email: form.email, password: form.password } })
        : await api("/auth/register", { method: "POST", body: form });
      onAuthed(r.token, r.user);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-page">
      <div className="auth-art" aria-hidden="true">
        <div><h2>Study Gen AI</h2><p>Your notebooks, your questions, your pace.</p></div>
      </div>
      <form className="auth-card" onSubmit={submit}>
        <h1 className="brand">Study Gen AI</h1>
        <p className="sub">{mode === "login" ? "Welcome back — let's study!" : "Start your first notebook today."}</p>
        {notice && <div className="notice">{notice}</div>}
        {mode === "register" && (
          <label>Your name
            <input value={form.name} onChange={set("name")} required maxLength={60} autoComplete="name" />
          </label>
        )}
        <label>Email
          <input type="email" value={form.email} onChange={set("email")} required autoComplete="email" />
        </label>
        <label>Password
          <input type="password" value={form.password} onChange={set("password")} required minLength={mode === "register" ? 8 : 1}
            autoComplete={mode === "login" ? "current-password" : "new-password"} />
        </label>
        {mode === "register" && (
          <label>Learning level
            <select value={form.level} onChange={set("level")}>
              <option value="beginner">Beginner — explain simply</option>
              <option value="intermediate">Intermediate</option>
              <option value="advanced">Advanced — be precise</option>
            </select>
          </label>
        )}
        {error && <div className="errorbox" role="alert">{error}</div>}
        <button className="btn primary wide" disabled={busy}>{busy ? "Please wait…" : mode === "login" ? "Sign in" : "Create account"}</button>
        <button type="button" className="link" onClick={() => { setMode(mode === "login" ? "register" : "login"); setError(""); }}>
          {mode === "login" ? "New here? Create an account" : "Already have an account? Sign in"}
        </button>
      </form>
    </div>
  );
}
