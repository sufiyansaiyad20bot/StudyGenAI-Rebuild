import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useToast } from "./ui.jsx";

const CompanionCtx = createContext(null);
export const useCompanion = () => useContext(CompanionCtx);

const AMBIENT = ["One step at a time.", "You're making progress.", "Ready for the next topic?", "Small study sessions add up."];
const AMBIENT_EVERY_MS = 4 * 60 * 1000;  // never chattier than this
const SLEEP_AFTER_MS = 90 * 1000;

/** Shared state for the little study robot. mode: "full" | "quiet" (animations only) | "off". */
export function CompanionProvider({ mode = "full", children }) {
  const toast = useToast();
  const [state, setState] = useState("idle"); // idle | look | nod | think | celebrate | sleep
  const [message, setMessage] = useState("");
  const lastTalk = useRef(0);
  const lastActive = useRef(Date.now());
  const thinking = useRef(false);
  const timers = useRef({});

  const flash = useCallback((s, ms) => {
    clearTimeout(timers.current.flash);
    setState(s);
    timers.current.flash = setTimeout(() => setState(thinking.current ? "think" : "idle"), ms);
  }, []);

  const say = useCallback((text, { force = false } = {}) => {
    if (mode !== "full") return;
    const now = Date.now();
    if (!force && now - lastTalk.current < AMBIENT_EVERY_MS) return;
    lastTalk.current = now;
    setMessage(text);
    clearTimeout(timers.current.msg);
    timers.current.msg = setTimeout(() => setMessage(""), 5000);
  }, [mode]);

  const api = useMemo(() => ({
    mode, state, message,
    setThinking(on) { thinking.current = on; setState(on ? "think" : "idle"); },
    nod() { flash("nod", 900); },
    celebrate(text) { flash("celebrate", 2200); if (text) say(text, { force: true }); },
    say,
    /** Called with the achievements a server response just unlocked. */
    achievements(list) {
      if (!list || !list.length) return;
      list.forEach((a) => toast(`Achievement unlocked: ${a.title}`, "success"));
      flash("celebrate", 2600);
      say(`${list[0].title}. Nice work!`, { force: true });
    },
  }), [mode, state, message, flash, say, toast]);

  // wake on interaction, sleep when inactive, glance around now and then, occasional encouragement
  useEffect(() => {
    if (mode === "off") return undefined;
    const wake = () => {
      lastActive.current = Date.now();
      setState((s) => (s === "sleep" ? "idle" : s));
    };
    const evs = ["pointerdown", "keydown", "scroll", "touchstart"];
    evs.forEach((e) => window.addEventListener(e, wake, { passive: true }));
    const tick = setInterval(() => {
      const idle = Date.now() - lastActive.current;
      if (idle > SLEEP_AFTER_MS) setState((s) => (s === "think" ? s : "sleep"));
      else if (Math.random() < 0.35) flash("look", 1600);
    }, 7000);
    const talk = setInterval(() => {
      if (Date.now() - lastActive.current < 30000) say(AMBIENT[Math.floor(Math.random() * AMBIENT.length)]);
    }, 60000);
    return () => { evs.forEach((e) => window.removeEventListener(e, wake)); clearInterval(tick); clearInterval(talk); };
  }, [mode, flash, say]);

  useEffect(() => () => Object.values(timers.current).forEach(clearTimeout), []);
  return <CompanionCtx.Provider value={api}>{children}</CompanionCtx.Provider>;
}

/** The robot itself: pure SVG + CSS, decorative (aria-hidden), never intercepts clicks. */
export function Robot({ size = 44, bubble = "below" }) {
  const c = useCompanion();
  if (!c || c.mode === "off") return null;
  return (
    <div className={`bot-wrap bubble-${bubble}`} style={{ width: size, height: size }} aria-hidden="true">
      <svg className="bot" data-state={c.state} viewBox="0 0 64 64" width={size} height={size}>
        <g className="bot-body">
          <rect x="20" y="40" width="24" height="16" rx="7" fill="#732C3F" />
          <circle cx="32" cy="48" r="2.2" fill="#F7E8EC" opacity=".8" />
          <rect className="arm arm-l" x="12" y="42" width="9" height="5" rx="2.5" fill="#C57C8A" />
          <rect className="arm arm-r" x="43" y="42" width="9" height="5" rx="2.5" fill="#C57C8A" />
        </g>
        <g className="bot-head">
          <line x1="32" y1="6" x2="32" y2="13" stroke="#C57C8A" strokeWidth="2" strokeLinecap="round" />
          <circle className="antenna" cx="32" cy="5" r="3" fill="#C57C8A" />
          <rect x="12" y="13" width="40" height="30" rx="12" fill="#1A0B12" stroke="#732C3F" strokeWidth="2.5" />
          <rect x="17" y="18" width="30" height="20" rx="8" fill="#F7E8EC" />
          <g className="eyes">
            <ellipse className="eye eye-l" cx="26" cy="28" rx="3" ry="3.6" fill="#1A0B12" />
            <ellipse className="eye eye-r" cx="38" cy="28" rx="3" ry="3.6" fill="#1A0B12" />
          </g>
          <path className="smile" d="M28 33.5 Q32 36.5 36 33.5" stroke="#732C3F" strokeWidth="1.6" fill="none" strokeLinecap="round" />
          <circle cx="22" cy="33" r="2" fill="#C57C8A" opacity=".55" />
          <circle cx="42" cy="33" r="2" fill="#C57C8A" opacity=".55" />
        </g>
        <g className="sparkles"><path d="M8 14l2 4 4 2-4 2-2 4-2-4-4-2 4-2z" fill="#C57C8A" /><path d="M54 8l1.5 3 3 1.5-3 1.5-1.5 3-1.5-3-3-1.5 3-1.5z" fill="#732C3F" /></g>
        <g className="zzz"><text x="46" y="14" fontSize="9" fontWeight="700" fill="#732C3F">z</text><text x="52" y="8" fontSize="7" fontWeight="700" fill="#C57C8A">z</text></g>
      </svg>
      {c.message && <div className="bot-bubble" role="status">{c.message}</div>}
    </div>
  );
}
