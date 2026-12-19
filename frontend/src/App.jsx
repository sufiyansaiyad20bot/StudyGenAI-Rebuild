import React, { useCallback, useEffect, useState } from "react";
import { api, hasToken, setOnExpired, setToken, ApiError } from "./api.js";
import { ToastProvider, Spinner } from "./ui.jsx";
import { CompanionProvider } from "./companion.jsx";
import { ThemeProvider } from "./theme.jsx";
import Auth from "./components/Auth.jsx";
import Dashboard from "./components/Dashboard.jsx";
import Notebook from "./components/Notebook.jsx";
import Profile from "./components/Profile.jsx";
import { go } from "./nav.js";

function parseHash() {
  const parts = window.location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  if (parts[0] === "profile") return { page: "profile" };
  if (parts[0] === "nb" && /^\d+$/.test(parts[1] || "")) {
    const tabs = ["sources", "ask", "quizzes", "revision"];
    return { page: "notebook", id: Number(parts[1]), tab: tabs.includes(parts[2]) ? parts[2] : "sources" };
  }
  return { page: "dashboard" };
}

export default function App() {
  const [user, setUser] = useState(null);
  const [boot, setBoot] = useState("loading"); // loading | ready | offline
  const [notice, setNotice] = useState("");
  const [route, setRoute] = useState(parseHash());

  useEffect(() => {
    const on = () => setRoute(parseHash());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);

  const signOut = useCallback((msg = "") => {
    setToken(null);
    setUser(null);
    setNotice(msg);
    go("/");
  }, []);

  useEffect(() => {
    setOnExpired(() => signOut("Your session expired. Please sign in again."));
  }, [signOut]);

  const loadSession = useCallback(async () => {
    if (!hasToken()) { setBoot("ready"); return; }
    setBoot("loading");
    try {
      const r = await api("/auth/me");
      setUser(r.user);
      setBoot("ready");
    } catch (e) {
      // A dead backend must NOT log the user out - only a real 401 does (handled in api.js).
      if (e instanceof ApiError && e.status === 401) { setBoot("ready"); return; }
      setBoot("offline");
    }
  }, []);

  useEffect(() => { loadSession(); }, [loadSession]);

  const onAuthed = (token, u) => { setToken(token); setUser(u); setNotice(""); go("/"); };

  let body;
  if (boot === "loading") body = <div className="center-screen"><Spinner label="Opening your notebooks…" /></div>;
  else if (boot === "offline")
    body = (
      <div className="center-screen">
        <div className="card-paper offline">
          <h2>Can't reach the Study Gen AI server</h2>
          <p className="muted">Your login is safe. Start the backend (run-backend.bat), then try again.</p>
          <button className="btn primary" onClick={loadSession}>Try again</button>
        </div>
      </div>
    );
  else if (!user) body = <Auth onAuthed={onAuthed} notice={notice} />;
  else if (route.page === "profile") body = <Profile user={user} onUser={setUser} onSignOut={() => signOut("You've been signed out.")} />;
  else if (route.page === "notebook") body = <Notebook key={route.id} id={route.id} tab={route.tab} user={user} />;
  else body = <Dashboard user={user} />;

  return (
    <ToastProvider>
      <ThemeProvider>
        <CompanionProvider mode={user ? user.robot_mode : "off"}>{body}</CompanionProvider>
      </ThemeProvider>
    </ToastProvider>
  );
}
