# Study Gen AI — An AI-Powered Personal Learning Assistant

Notebook-first study app. Each **notebook** has its own **Sources**, **Ask AI**, **Quizzes** and **Revision**.
Answers show the *exact passages retrieved from your files* (Document evidence) separately from the AI's own words
(AI explanation). A small study robot keeps you company, and your profile shows real study time, streaks, levels and achievements.

Stack: React + Vite · FastAPI · SQLite · FAISS · FastEmbed (local ONNX embeddings) · any OpenAI-compatible chat API (Gemini / Groq / OpenRouter).

## How retrieval works (all local)
```
Upload -> extract text (pypdf / python-docx) -> overlapping chunks (~1000 chars)
       -> local embeddings (BAAI/bge-small-en-v1.5 via FastEmbed, CPU, ~130 MB, 384-d) -> FAISS index per file (on disk)
       -> BM25 keyword index per file (in memory, rebuilt from SQLite)
Question -> BM25 top-20 + vector top-20 -> Reciprocal Rank Fusion -> top 6 passages -> ONLY those go to the AI
```
Only the *generation* (answers, quizzes, notes) calls the external API. No embedding API key is needed.
If the embedding model cannot be downloaded (e.g. first run offline), files are still indexed for keyword search
and the dashboard tells you; run `setup.bat` again while online and press **Retry** on the sources.

## 1. Install (Windows, once)
1. Install **Python 3.10–3.12** (tick *Add python.exe to PATH*) and **Node.js LTS**.
2. Extract the ZIP, double-click **`setup.bat`** (internet needed; downloads packages and the local model, 5–15 min).

## 2. Add your API key
Open **`backend\.env`** in Notepad. Paste your key after `LLM_API_KEY=` (no spaces, no quotes).
Default is Gemini (key: https://aistudio.google.com/apikey). For **Groq** or **OpenRouter**, comment out the Gemini
`LLM_BASE_URL`/`LLM_MODEL` lines and uncomment that provider's two lines. Save, then (re)start the app.

## 3. Run
Double-click **`run-all.bat`** → backend on port 8000, website on port 5173, browser opens at http://localhost:5173.
Health check: http://127.0.0.1:8000/api/health (shows whether the AI key is set and whether the local model is loaded; never shows keys).

## 4. Using it
Register → create a notebook → **Sources**: upload PDF/DOCX/TXT and wait for *Ready* → **Ask AI** (answers stream in; evidence appears first) →
**Quizzes**: exactly 15 MCQs → **Revision**: create notes (one per document), *Mark as reviewed* → **Profile** (top right).

## 5. Study time, analytics and gamification
* Study time is counted only while a notebook is open, the tab is visible and you interacted in the last 60 s. The server credits at most
  20 s per 15-s heartbeat, ignores heartbeats <8 s apart (two tabs can't double count) and never credits idle gaps (>45 s).
* Profile shows today / 7-day / total time, 7-day bars, 14-day trend, quiz scores, per-notebook time, recent sessions, streak, XP/level and achievements — all computed from saved records.
* XP: questions, quizzes (+points per correct answer), notes, reviews, uploads, notebooks, study minutes. Levels: Newcomer → Luminary.
* Achievements: First Notebook, First Study Session, Curious Mind, First Quiz, First Perfect Quiz, Quiz Explorer, Quiz Master, Revision Explorer,
  Revision Champion, 3-/7-Day Streak, 5 Hours of Study. Unlocks are stored once and announced once.

## 6. The robot
Lives in the page header (and large on the dashboard); never overlays content or intercepts clicks; hidden on small screens' dashboard hero.
States: resting, looking around, nodding, thinking (while AI works), celebrating, sleeping when idle. Messages are short and at most one per 4 minutes.
Profile → *Study companion*: Animations + messages / Animations only / Hidden. `prefers-reduced-motion` is respected.

## 7. Behaviour worth knowing
* A failed chat request only affects **that** message (inline error + Retry); earlier messages are never touched, and nothing is saved for a failed answer.
* Scanned PDFs are rejected with an explanation (no OCR). DOCX has no page numbers. Limits: 20 MB/file, 30 MB/notebook. Exact duplicates are refused.
* One quiz per notebook (a new one replaces the old; no history). Revision notes for huge books sample up to 12 evenly spaced sections.
* Data lives in `backend\data\` (SQLite, uploads, FAISS files, downloaded model). Back it up or delete it to start fresh.
* Upgrading from an earlier version: your database upgrades automatically; files indexed before will show **Retry** (re-index with the local model).

## 8. Troubleshooting
| Problem | Fix |
|---|---|
| `setup.bat`: Python not found | Reinstall Python and tick *Add to PATH*. |
| faiss-cpu / fastembed install fails | Use Python 3.11 or 3.12; delete `backend\venv`; rerun `setup.bat`. |
| Dashboard says local model could not load | Connect to the internet and rerun `setup.bat`; then press Retry on each source. |
| "Can't reach the server" | Backend window closed? Run `run-all.bat`. Check http://127.0.0.1:8000/api/health. |
| "AI model is not configured" | Put your key in `backend\.env`, save, restart. |
| "rejected your API key" | Wrong key, or the `LLM_BASE_URL` does not match the key's provider. |
| 429 rate limit | Free plans limit requests per minute; wait and retry. |
| Model not found | Change `LLM_MODEL` in `.env` to a current model name. |

## 9. Tests
`run-tests.bat` runs `backend\tests` (fake AI + fake embedder, no key needed). See **TEST_REPORT.md** for what was and was not verified.
Frontend: `cd frontend && npm run build`.

## 10. Layout
```
backend/app   config db security extract chunking embeddings(bm25) vectorstore retrieval pipeline llm rag quiz notes study progress repo routes main warmup
frontend/src  App api(study) companion(charts) ui components/{Auth,Dashboard,Notebook,SourcesTab,ChatTab,QuizTab,RevisionTab,Profile}
```
