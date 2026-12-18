import { useEffect, useRef } from "react";
import { api } from "./api.js";

const BEAT_MS = 15000;      // heartbeat interval
const IDLE_MS = 60000;      // no interaction for this long = not studying

/**
 * Reports ACTIVE study time for the current notebook section.
 * A heartbeat is only sent while the tab is visible AND the student interacted in the last 60 s.
 * The server decides how much time to credit (it caps each beat and ignores duplicates).
 */
export function useStudyTimer(notebookId, section, onAchievements) {
  const cb = useRef(onAchievements);
  cb.current = onAchievements;
  useEffect(() => {
    let last = Date.now();
    const bump = () => { last = Date.now(); };
    const events = ["pointerdown", "pointermove", "keydown", "scroll", "wheel", "touchstart"];
    events.forEach((e) => window.addEventListener(e, bump, { passive: true }));
    const beat = async () => {
      if (document.visibilityState !== "visible" || Date.now() - last > IDLE_MS) return;
      try {
        const r = await api("/study/heartbeat", {
          method: "POST", timeout: 8000,
          body: { notebook_id: notebookId, section, tz_offset_minutes: -new Date().getTimezoneOffset() },
        });
        if (r && r.new_achievements && r.new_achievements.length && cb.current) cb.current(r.new_achievements);
      } catch (e) {
        console.debug("study heartbeat skipped:", e.message); // non-critical: never interrupts the student
      }
    };
    const t = setInterval(beat, BEAT_MS);
    return () => { clearInterval(t); events.forEach((e) => window.removeEventListener(e, bump)); };
  }, [notebookId, section]);
}
