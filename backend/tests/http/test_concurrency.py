"""Concurrency + edge-case tests: simultaneous chats (busy lock), parallel notebooks, long message."""
import sys, time, uuid, threading
import requests
from concurrent.futures import ThreadPoolExecutor

BASE = "http://127.0.0.1:8000/api"
RUN = uuid.uuid4().hex[:8]
RESULTS = []
def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(f"  [{'OK  ' if cond else 'FAIL'}] {name}" + (f"  -- {detail}" if (detail and not cond) else ""))

def req(m, p, token=None, **kw):
    h = kw.pop("headers", {})
    if token: h["Authorization"] = f"Bearer {token}"
    return requests.request(m, BASE + p, headers=h, timeout=kw.pop("timeout", 120), **kw)

def register(e, n="C"):
    r = req("POST", "/auth/register", json={"name": n, "email": e, "password": "Password123", "level": "beginner"})
    return r.json()["token"] if r.ok else None

def upload(token, nid, fn, text):
    return requests.post(BASE + f"/notebooks/{nid}/sources", headers={"Authorization": f"Bearer {token}"},
                         files=[("files", (fn, text.encode(), "text/plain"))], timeout=60)

def wait_ready(token, sid, tmo=90):
    t0 = time.time()
    while time.time() - t0 < tmo:
        r = req("GET", f"/sources/{sid}", token)
        if r.ok:
            s = r.json()["source"]
            if s["status"] in ("ready", "failed"): return s
        time.sleep(0.5)
    return None

def chat_sync(token, nid, msg, sids, timeout=120):
    r = requests.post(BASE + f"/notebooks/{nid}/chat", headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                      json={"message": msg, "source_ids": sids}, timeout=timeout)
    return r

CLOUD = ("Cloud computing delivers computing resources as a service over the internet. Virtualization enables multiple virtual machines "
         "on one host. IaaS provides infrastructure, PaaS a platform, SaaS software. Containers package applications with dependencies.")
PHOTO = ("Photosynthesis converts light energy to chemical energy in plants. Chlorophyll absorbs light. The Calvin cycle fixes CO2 into glucose. "
         "Mitochondria release energy from glucose during respiration.")

def setup(nb_title):
    u = uuid.uuid4().hex[:8]
    tok = register(f"conc_{u}@{u}.test")
    nb = req("POST", "/notebooks", tok, json={"title": nb_title, "color": 0}).json()["notebook"]
    r1 = upload(tok, nb["id"], "cloud.txt", CLOUD).json()["results"][0]["source"]
    r2 = upload(tok, nb["id"], "photo.txt", PHOTO).json()["results"][0]["source"]
    wait_ready(tok, r1["id"]); wait_ready(tok, r2["id"])
    return tok, nb["id"], [r1["id"], r2["id"]]

def main():
    # two notebooks for parallel test
    t1, n1, s1 = setup("Conc NB A")
    t2, n2, s2 = setup("Conc NB B")

    print("\n=== concurrent chats on the SAME notebook (busy lock) ===")
    def chat_a(): return chat_sync(t1, n1, "What is cloud computing?", s1)
    def chat_b(): return chat_sync(t1, n1, "What is photosynthesis?", s1)
    with ThreadPoolExecutor(max_workers=2) as ex:
        ra, rb = ex.submit(chat_a).result(), ex.submit(chat_b).result()
    def outcome(r):
        if r.status_code == 200 and '"done"' in r.text: return "ok"
        if r.status_code == 409: return "busy409"
        return f"http{r.status_code}"
    oa, ob = outcome(ra), outcome(rb)
    print(f"   chat1={oa} chat2={ob}")
    check("concurrent same-notebook: no 5xx", not ra.status_code >= 500 and not rb.status_code >= 500, f"{ra.status_code}/{rb.status_code}")
    check("concurrent same-notebook: at least one answered", "ok" in (oa, ob), f"{oa}/{ob}")
    # the busy lock either queues/rejects (409) or both succeed; never a 5xx or empty
    check("concurrent same-notebook: loser is 409-busy or also ok", ob in ("busy409", "ok") or oa in ("busy409", "ok"), f"{oa}/{ob}")

    print("\n=== concurrent chats on DIFFERENT notebooks (must both succeed) ===")
    def p1(): return chat_sync(t1, n1, "What is IaaS?", s1)
    def p2(): return chat_sync(t2, n2, "What is the Calvin cycle?", s2)
    with ThreadPoolExecutor(max_workers=2) as ex:
        ra, rb = ex.submit(p1).result(), ex.submit(p2).result()
    check("parallel notebooks: both answered", ra.status_code == 200 and '"done"' in ra.text and rb.status_code == 200 and '"done"' in rb.text,
          f"{ra.status_code}/{rb.status_code}")

    print("\n=== long message (under the 4000 limit) ===")
    long_msg = "What is cloud computing? " * 160  # ~3840 chars
    r = chat_sync(t1, n1, long_msg, s1)
    check("long message (3.8k) handled (done, not 5xx)", r.status_code == 200 and '"done"' in r.text, f"status={r.status_code}")

    print("\n=== message over the 4000 limit rejected cleanly (422, not 5xx) ===")
    r = chat_sync(t1, n1, "What is cloud computing? " * 300, s1)  # ~7200 chars
    check("message over 4000 chars -> 422 (clean rejection)", r.status_code == 422, f"status={r.status_code}")

    print("\n=== message with only whitespace/emoji/unicode ===")
    r = chat_sync(t1, n1, "   ", s1)
    check("whitespace-only message -> 400", r.status_code == 400, f"status={r.status_code}")
    r = chat_sync(t1, n1, "What is cloud? 🌤️ éàü", s1)
    check("unicode/emoji message handled", r.status_code == 200 and '"done"' in r.text, f"status={r.status_code}")

    print("\n=== concurrent quiz generation on same notebook (one wins, other degrades gracefully) ===")
    def quiz(): return req("POST", f"/notebooks/{n1}/quiz", t1, json={"source_ids": s1}, timeout=120)
    with ThreadPoolExecutor(max_workers=2) as ex:
        rq1, rq2 = ex.submit(quiz).result(), ex.submit(quiz).result()
    check("concurrent quiz: no 5xx", rq1.status_code < 500 and rq2.status_code < 500, f"{rq1.status_code}/{rq2.status_code}")
    check("concurrent quiz: at least one returns a 15-question quiz",
          (rq1.status_code == 200 and len(rq1.json().get("quiz", {}).get("questions", [])) == 15) or
          (rq2.status_code == 200 and len(rq2.json().get("quiz", {}).get("questions", [])) == 15),
          f"{rq1.status_code}/{rq2.status_code}")

    # cleanup
    req("DELETE", f"/notebooks/{n1}", t1); req("DELETE", f"/notebooks/{n2}", t2)

    print("\n" + "=" * 50)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [(n, d) for n, ok, d in RESULTS if not ok]
    print(f"RESULT: {passed}/{len(RESULTS)} passed")
    if failed:
        print("FAILURES:")
        for n, d in failed: print(f"  - {n}  -- {d}")
        sys.exit(1)
    print("ALL CONCURRENCY/EDGE CHECKS PASSED")
    sys.exit(0)

if __name__ == "__main__":
    main()