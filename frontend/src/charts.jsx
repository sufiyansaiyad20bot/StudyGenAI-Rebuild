import React from "react";

const W = 320, H = 150, PAD = { l: 30, r: 8, t: 14, b: 24 };

function frame(max) {
  const top = max <= 0 ? 1 : max;
  return { top, y: (v) => PAD.t + (H - PAD.t - PAD.b) * (1 - v / top) };
}

function A11yTable({ caption, rows, unit }) {
  return (
    <table className="sr-only">
      <caption>{caption}</caption>
      <tbody>{rows.map((r, i) => <tr key={i}><th scope="row">{r.label}</th><td>{r.value}{unit ? ` ${unit}` : ""}</td></tr>)}</tbody>
    </table>
  );
}

/** Vertical bars. data: [{label, value}]. */
export function BarChart({ data, unit = "", caption, color = "var(--wine)" }) {
  const max = Math.max(...data.map((d) => d.value), 0);
  const { top, y } = frame(max);
  const bw = (W - PAD.l - PAD.r) / data.length;
  return (
    <figure className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={caption}>
        {[0, 0.5, 1].map((f) => (
          <g key={f}><line x1={PAD.l} x2={W - PAD.r} y1={y(top * f)} y2={y(top * f)} className="grid" />
            <text x={PAD.l - 4} y={y(top * f) + 3} className="tick" textAnchor="end">{Math.round(top * f)}</text></g>
        ))}
        {data.map((d, i) => {
          const h = Math.max(0, H - PAD.b - y(d.value));
          return (
            <g key={i}>
              <rect className="bar-rect" x={PAD.l + i * bw + bw * 0.18} width={bw * 0.64} y={H - PAD.b - h} height={h} rx="4" fill={color} style={{ animationDelay: `${i * 40}ms` }} />
              {d.value > 0 && <text x={PAD.l + i * bw + bw / 2} y={H - PAD.b - h - 4} className="val" textAnchor="middle">{d.value}</text>}
              <text x={PAD.l + i * bw + bw / 2} y={H - 8} className="tick" textAnchor="middle">{d.label}</text>
            </g>
          );
        })}
      </svg>
      <A11yTable caption={caption} rows={data} unit={unit} />
    </figure>
  );
}

/** Line with dots. data: [{label, value}]. */
export function LineChart({ data, unit = "", caption, color = "var(--wine)", labelEvery = 2 }) {
  const max = Math.max(...data.map((d) => d.value), 0);
  const { top, y } = frame(max);
  const step = (W - PAD.l - PAD.r) / Math.max(1, data.length - 1);
  const pts = data.map((d, i) => [PAD.l + i * step, y(d.value)]);
  const path = pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" ");
  return (
    <figure className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={caption}>
        {[0, 0.5, 1].map((f) => (
          <g key={f}><line x1={PAD.l} x2={W - PAD.r} y1={y(top * f)} y2={y(top * f)} className="grid" />
            <text x={PAD.l - 4} y={y(top * f) + 3} className="tick" textAnchor="end">{Math.round(top * f)}</text></g>
        ))}
        <path d={`${path} L${pts[pts.length - 1][0]} ${H - PAD.b} L${pts[0][0]} ${H - PAD.b} Z`} fill={color} opacity=".1" />
        <path d={path} fill="none" stroke={color} strokeWidth="2.2" strokeLinejoin="round" strokeLinecap="round" className="line-draw" />
        {pts.map((p, i) => <circle key={i} cx={p[0]} cy={p[1]} r="3" fill="var(--surface)" stroke={color} strokeWidth="2" />)}
        {data.map((d, i) => (i % labelEvery === 0 || i === data.length - 1) && <text key={i} x={pts[i][0]} y={H - 8} className="tick" textAnchor="middle">{d.label}</text>)}
      </svg>
      <A11yTable caption={caption} rows={data} unit={unit} />
    </figure>
  );
}

/** Horizontal labelled bars (e.g. study time per notebook). rows: [{label, value, text}] */
export function HBars({ rows, caption }) {
  const max = Math.max(...rows.map((r) => r.value), 1);
  return (
    <ul className="hbars" aria-label={caption}>
      {rows.map((r, i) => (
        <li key={i}>
          <span className="hb-label" title={r.label}>{r.label}</span>
          <span className="hb-track"><span className="hb-fill" style={{ width: `${(r.value / max) * 100}%`, animationDelay: `${i * 50}ms` }} /></span>
          <span className="hb-val">{r.text}</span>
        </li>
      ))}
    </ul>
  );
}
