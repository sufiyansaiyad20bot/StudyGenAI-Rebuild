import React, { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import { ErrorBox, Spinner, useToast } from "../ui.jsx";

const LETTERS = ["A", "B", "C", "D"];

function Results({ result, onRetake, onNew, busy }) {
  return (
    <div className="results">
      <div className="score-card">
        <div className="score-num">{result.score}<span>/{result.total}</span></div>
        <div>
          <p className="pct">{result.percent}%</p>
          <p>{result.feedback}</p>
        </div>
      </div>
      <div className="row">
        <button className="btn" onClick={onRetake}>Retake this quiz</button>
        <button className="btn primary" onClick={onNew} disabled={busy}>Generate a new quiz</button>
      </div>
      <ol className="review">
        {result.review.map((r) => (
          <li key={r.i} className={r.correct ? "ok" : "bad"}>
            <p className="q"><strong>{r.i + 1}.</strong> {r.q}</p>
            <ul>
              {r.options.map((o, i) => (
                <li key={i} className={`${i === r.answer ? "right" : ""} ${i === r.selected && i !== r.answer ? "wrong" : ""}`}>
                  <b>{LETTERS[i]}.</b> {o}{i === r.answer ? "  ✓ correct" : i === r.selected ? "  ✗ your answer" : ""}
                </li>
              ))}
            </ul>
            <p className="explain-line"><b>Why:</b> {r.explanation}</p>
          </li>
        ))}
      </ol>
    </div>
  );
}

export default function QuizTab({ bot, nid, sources, ready, selectedIds, setSel }) {
  const toast = useToast();
  const [quiz, setQuiz] = useState(undefined); // undefined = loading, null = none
  const [error, setError] = useState("");
  const [generating, setGenerating] = useState(false);
  const [answers, setAnswers] = useState({});
  const [idx, setIdx] = useState(0);
  const [result, setResult] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(async () => {
    setError("");
    try {
      const q = (await api(`/notebooks/${nid}/quiz`)).quiz;
      setQuiz(q);
      setResult(q && q.submitted ? q.result : null);
      setAnswers({});
      setIdx(0);
    } catch (e) { setError(e.message); setQuiz(null); }
  }, [nid]);
  useEffect(() => { load(); }, [load]);

  const generate = async () => {
    if (generating) return;
    if (selectedIds.length === 0) { toast("Tick at least one ready source first.", "error"); return; }
    setGenerating(true);
    setError("");
    bot.setThinking(true);
    try {
      const r = await api(`/notebooks/${nid}/quiz`, { method: "POST", body: { source_ids: selectedIds }, timeout: 240000 });
      setQuiz(r.quiz); setResult(null); setAnswers({}); setIdx(0);
      bot.celebrate("Your quiz is ready!");
    } catch (e) {
      setError(e.message);
    } finally { setGenerating(false); bot.setThinking(false); }
  };

  const submit = async () => {
    if (submitting) return;
    setSubmitting(true);
    try {
      const r = await api(`/quizzes/${quiz.id}/submit`, { method: "POST", body: { answers } });
      setResult(r.result);
      if (r.result.percent >= 70) bot.celebrate(r.result.percent === 100 ? "Perfect score!" : "Nice work!"); else bot.nod();
      bot.achievements(r.new_achievements);
    } catch (e) { toast(e.message, "error"); }
    finally { setSubmitting(false); }
  };

  const picker = (
    <div className="quiz-setup card-paper">
      <h2 className="h3">Choose sources for your quiz</h2>
      {ready.length === 0 ? <p className="muted">Add and process at least one source first.</p> : (
        <ul className="pick-list">
          {ready.map((s) => (
            <li key={s.id}><label>
              <input type="checkbox" checked={selectedIds.includes(s.id)}
                onChange={() => setSel(selectedIds.includes(s.id) ? selectedIds.filter((x) => x !== s.id) : [...selectedIds, s.id])} />
              {s.filename}
            </label></li>
          ))}
        </ul>
      )}
      <button className="btn primary" onClick={generate} disabled={generating || selectedIds.length === 0}>
        {generating ? "Writing your questions…" : quiz ? "Generate a new 15-question quiz" : "Generate 15-question quiz"}
      </button>
      {generating && (
        <div className="gen-card" role="status">
          <div><strong>Writing your questions…</strong><div className="muted small">Each question is checked against your sources before it's added. This can take up to a minute.</div></div>
          <div className="gen-bar" />
        </div>
      )}
    </div>
  );

  if (quiz === undefined) return <Spinner label="Loading quiz…" />;
  if (result) {
    return (
      <div className="quiz-tab">
        {error && <ErrorBox message={error} />}
        <Results result={result} busy={generating}
          onRetake={() => { setResult(null); setAnswers({}); setIdx(0); }}
          onNew={() => generate()} />
        {generating && <Spinner label="Writing a new quiz…" />}
      </div>
    );
  }
  if (!quiz) {
    return <div className="quiz-tab">{error && <ErrorBox message={error} onRetry={generate} />}{picker}</div>;
  }
  const q = quiz.questions[idx];
  const answered = Object.keys(answers).length;
  return (
    <div className="quiz-tab">
      {error && <ErrorBox message={error} />}
      <div className="quiz-progress" aria-label={`Question ${idx + 1} of ${quiz.questions.length}`}>
        {quiz.questions.map((x, i) => (
          <button key={x.i} className={`dot ${i === idx ? "cur" : ""} ${answers[i] !== undefined ? "done" : ""}`} onClick={() => setIdx(i)} aria-label={`Go to question ${i + 1}`}>{i + 1}</button>
        ))}
      </div>
      <div className="question card-paper">
        <p className="muted small">Question {idx + 1} of {quiz.questions.length} · {q.difficulty}</p>
        <h2 className="qtext">{q.q}</h2>
        <div className="options" role="radiogroup" aria-label="Answer options">
          {q.options.map((o, i) => (
            <button key={i} role="radio" aria-checked={answers[idx] === i} className={`option ${answers[idx] === i ? "sel" : ""}`}
              onClick={() => setAnswers({ ...answers, [idx]: i })}>
              <b>{LETTERS[i]}</b><span>{o}</span>
            </button>
          ))}
        </div>
        <div className="row between">
          <button className="btn ghost" disabled={idx === 0} onClick={() => setIdx(idx - 1)}>← Previous</button>
          <span className="muted small">{answered} of {quiz.questions.length} answered</span>
          {idx < quiz.questions.length - 1
            ? <button className="btn" onClick={() => setIdx(idx + 1)}>Next →</button>
            : <button className="btn primary" disabled={answered < quiz.questions.length || submitting} onClick={submit}>{submitting ? "Scoring…" : "Submit quiz"}</button>}
        </div>
        {idx === quiz.questions.length - 1 && answered < quiz.questions.length && <p className="muted small">Answer every question to submit.</p>}
      </div>
      <details className="regen"><summary>Make a different quiz</summary>{picker}</details>
    </div>
  );
}
