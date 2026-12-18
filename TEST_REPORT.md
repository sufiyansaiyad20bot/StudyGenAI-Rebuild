# Test report — Study Gen AI (v2)

## A. Executed and passed (build sandbox, no internet)
**Backend: `python -m unittest discover -s tests` -> 49 tests: 45 passed, 4 skipped** (the skipped ones are the HTTP tests in `test_api.py`; they need `fastapi` + `httpx`).
A fake AI and a deterministic fake embedder are used, so real files, SQLite, chunking, BM25, index code and all business logic ran for real.

| Checkpoint | What was verified |
|---|---|
| B Auth / isolation | password hashing, JWT, tamper/expiry; foreign notebooks, sources, messages, quizzes, notes, heartbeats -> 404; users' stats isolated |
| C Notebooks & documents | real PDF/DOCX/TXT extraction with page numbers; empty/corrupt/fake/scanned files give clear errors; failed files never "ready"; retry; delete removes DB rows, file, FAISS file, BM25 cache; notebook delete cascades |
| D Local RAG | chunk overlap/size/page integrity; BM25 ranking; hybrid fusion picks the right file and page; unselected sources never leak; keyword-only mode when the model is unavailable + later re-index flag; evidence text is verbatim chunk text |
| E Generation | streaming: evidence first, tokens, META marker never shown, malformed/missing META handled; mid-stream failure raises cleanly; quiz always exactly 15 (repair, duplicates, bad JSON, rate limit, never saves fewer); notes one-per-document, failed regeneration keeps the old note, huge-book call bound; provider retries/timeouts/invalid key/streaming parser |
| F Gamification | study-time rules (continuous credit, idle gap not counted, 2 tabs can't double count, per-beat cap, notebook switch / midnight / timezone sessions, deleted notebook keeps time); stats, XP/levels, achievements stored and announced once, 5-hour & streak achievements; full flow "study -> activity -> session -> analytics -> profile" |

**Route-level smoke tests (one-off scripts, not shipped):** the real route functions were called with minimal stand-ins for FastAPI/Pydantic. Passed: register/login, upload rules, streaming chat (evidence -> tokens -> done), **a failed request yields one error event, saves nothing, leaves history intact and the next request works**, busy lock, edit-resubmit, cross-user 404s, heartbeat, profile overview, quiz double-submit counted once, notes reviewed once per day, achievements, settings validation, API key absent from health, data persists across re-login.

**Frontend:** every `.jsx/.js` file parsed with the TypeScript JSX parser: 0 syntax errors (a deliberately broken control file was detected); all local imports/exports cross-checked: 0 problems.

## B. NOT executed — verify on your machine
| Item | Why not run |
|---|---|
| `npm install` / `npm run build` | no internet |
| Real FastAPI/uvicorn startup, CORS, real SSE over HTTP, multipart upload | fastapi/uvicorn not installable here (`run-tests.bat` runs the 4 HTTP tests) |
| **FastEmbed model download and real embeddings**, FAISS (numpy fallback ran instead) | no internet / packages unavailable; **the dense-similarity cut-off `RETRIEVAL_MIN_DENSE=0.40` is a starting value and has not been tuned on real embeddings** |
| Real Gemini/Groq/OpenRouter output quality, streaming format, JSON mode | needs your key |
| Browser behaviour of the streaming UI (EventSource-style parsing), idle detection in the browser, robot animations, charts, responsive layouts, colours/typography on screen | no browser was available; **the design has not been seen rendered** |
| `.bat` scripts | no Windows |

## C. Manual checklist
1. `setup.bat` (watch the model download), key in `backend\.env`, `run-all.bat`; http://127.0.0.1:8000/api/health should show `embedding_state: ready`.
2. Register, reload, open Profile and go back: still signed in. Sign out / in: stats persist.
3. Upload 2 files; ask a paraphrased question (not copying words from the file) to judge semantic retrieval; check evidence quotes match file/page.
4. Watch the answer stream; stop the backend mid-answer: only that message shows an error with Retry, older messages intact; restart the backend and press Retry.
5. Quiz (15 questions), Revision (create, regenerate, mark reviewed), achievements toast + robot reaction.
6. Study 3–4 minutes with the mouse active, then leave the tab idle for 3 minutes: Profile should show ~3–4 min, not 7.
7. Robot: set to *Animations only* and *Hidden*; confirm it never covers buttons/text at laptop and phone widths; try reduced-motion in OS settings.
8. Resize to tablet/phone widths; check no overlapping elements.

## D. Known limitations
No OCR; DOCX has no page numbers; first-run model download needs internet (keyword search works meanwhile); BM25 scores are normalised per file when combining several files; revision notes for very large books sample 12 sections; quiz/notes make several AI calls (free-tier rate limits); streaming relies on the model following the "###META" convention (a missing block is tolerated: the answer still shows, just without follow-ups/sufficiency flag); sign-out clears the browser token but tokens are stateless; login rate-limit and chat lock are in-memory (single process); a notebook's study time survives its deletion only as "Deleted notebooks".
