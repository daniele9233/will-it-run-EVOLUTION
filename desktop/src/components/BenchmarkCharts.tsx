/** High-craft SVG visualizations for the unified Kikkoderiso Benchmark Suite:
 *  - 8-Axis Spider/Radar Chart (multi-model overlay)
 *  - Speed vs Quality Pareto Scatter Plot (bubble = VRAM GiB)
 *  - 1v1 Head-to-Head Pillar Delta Bars
 */

import { useState } from "react";
import { modelColor, type BenchDuelReport, type LeaderboardRow, type PillarMeta } from "../lib/bench";

export function BenchRadarChart({
  pillars,
  models,
  size = 290,
  lang = "it",
}: {
  pillars: PillarMeta[];
  models: LeaderboardRow[];
  size?: number;
  lang?: "it" | "en";
}) {
  const [hoveredKey, setHoveredKey] = useState<string | null>(null);
  if (!pillars.length) return null;

  const cx = size / 2;
  const cy = size / 2;
  const rMax = size * 0.34;
  const n = pillars.length;
  const angleOf = (i: number) => -Math.PI / 2 + (i * Math.PI * 2) / n;
  const pt = (i: number, pct: number) => {
    const r = (Math.max(0, Math.min(100, pct)) / 100) * rMax;
    const a = angleOf(i);
    return [cx + Math.cos(a) * r, cy + Math.sin(a) * r] as const;
  };

  const ringPath = (pct: number) =>
    pillars.map((_, i) => {
      const [x, y] = pt(i, pct);
      return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(" ") + " Z";

  return (
    <div className="bench-radar-box">
      <svg viewBox={`0 0 ${size} ${size}`} className="bench-radar-svg" role="img" aria-label="Benchmark 8-axis radar">
        {[25, 50, 75, 100].map(pct => (
          <path key={pct} d={ringPath(pct)} fill="none" stroke={pct === 100 ? "#3c3b36" : "#242320"} strokeWidth={pct === 100 ? 1.2 : 0.9} strokeDasharray={pct === 50 ? "3 3" : undefined} />
        ))}
        {pillars.map((p, i) => {
          const [x2, y2] = pt(i, 100);
          const [lx, ly] = pt(i, 122);
          const anchor = Math.abs(lx - cx) < 10 ? "middle" : lx < cx ? "end" : "start";
          return (
            <g key={p.id}>
              <line x1={cx} y1={cy} x2={x2} y2={y2} stroke="#2a2925" strokeWidth="1" />
              <text x={lx} y={ly + 3} textAnchor={anchor} fill="#b8b4ad" fontSize="9.5" letterSpacing="0.06em">
                {lang === "it" ? p.short_it : p.short_en}
              </text>
            </g>
          );
        })}
        {models.slice(0, 6).map((m, mIdx) => {
          const color = modelColor(mIdx);
          const dim = hoveredKey != null && hoveredKey !== m.model_key;
          const pts = pillars.map((p, i) => pt(i, m.pillar_scores[p.id] ?? 0));
          const d = pts.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ") + " Z";
          return (
            <g key={m.model_key} opacity={dim ? 0.18 : 1} style={{ transition: "opacity .16s ease" }}>
              <path d={d} fill={color} fillOpacity={hoveredKey === m.model_key ? 0.28 : 0.15} stroke={color} strokeWidth={hoveredKey === m.model_key ? 2.4 : 1.7} />
              {pts.map(([x, y], i) => (
                <circle key={i} cx={x} cy={y} r={hoveredKey === m.model_key ? 3.5 : 2.5} fill={color} />
              ))}
            </g>
          );
        })}
      </svg>
      <div className="bench-radar-legend">
        {models.slice(0, 6).map((m, idx) => (
          <button
            key={m.model_key}
            type="button"
            className={`bench-legend-item${hoveredKey === m.model_key ? " active" : ""}`}
            onMouseEnter={() => setHoveredKey(m.model_key)}
            onMouseLeave={() => setHoveredKey(null)}
          >
            <i style={{ background: modelColor(idx) }} />
            <span title={m.display_name}>{m.display_name}</span>
            <b>{m.overall_score.toFixed(1)}%</b>
          </button>
        ))}
      </div>
    </div>
  );
}

export function BenchParetoChart({ models }: { models: LeaderboardRow[] }) {
  const valid = models.filter(m => m.completed_tasks > 0 && (m.mean_tps ?? 0) > 0);
  if (!valid.length) {
    return <div className="bench-empty-chart">Nessun dato tok/s ancora disponibile per la frontiera Pareto.</div>;
  }
  const w = 360;
  const h = 220;
  const padL = 42;
  const padR = 18;
  const padT = 18;
  const padB = 34;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const maxTps = Math.max(40, ...valid.map(m => (m.mean_tps ?? 0) * 1.15));

  const sx = (tps: number) => padL + (Math.min(tps, maxTps) / maxTps) * plotW;
  const sy = (score: number) => padT + plotH - (Math.max(0, Math.min(100, score)) / 100) * plotH;

  return (
    <div className="bench-pareto-box">
      <svg viewBox={`0 0 ${w} ${h}`} className="bench-pareto-svg" role="img" aria-label="Pareto speed vs score chart">
        {[0, 25, 50, 75, 100].map(sc => {
          const y = sy(sc);
          return (
            <g key={sc}>
              <line x1={padL} y1={y} x2={w - padR} y2={y} stroke="#23221f" strokeWidth="1" />
              <text x={padL - 6} y={y + 3} textAnchor="end" fill="#7d7972" fontSize="9">{sc}%</text>
            </g>
          );
        })}
        {[0, 0.25, 0.5, 0.75, 1].map(frac => {
          const tps = Math.round(maxTps * frac);
          const x = sx(tps);
          return (
            <g key={frac}>
              <line x1={x} y1={padT} x2={x} y2={h - padB} stroke="#23221f" strokeWidth="1" />
              <text x={x} y={h - padB + 13} textAnchor="middle" fill="#7d7972" fontSize="9">{tps}</text>
            </g>
          );
        })}
        <text x={padL + plotW / 2} y={h - 5} textAnchor="middle" fill="#9a968f" fontSize="9.5">DECODE TOK/S (PIÙ VELOCE →)</text>
        {valid.map((m, idx) => {
          const x = sx(m.mean_tps ?? 0);
          const y = sy(m.overall_score);
          const color = modelColor(idx);
          const vramGb = m.peak_vram_mib ? m.peak_vram_mib / 1024 : 0;
          const r = m.kind === "cloud" ? 6 : Math.max(5.5, Math.min(13, 4.5 + Math.sqrt(vramGb) * 2.1));
          const short = m.display_name.slice(0, 14);
          return (
            <g key={m.model_key}>
              {m.kind === "cloud" ? (
                <rect x={x - r} y={y - r} width={r * 2} height={r * 2} transform={`rotate(45 ${x} ${y})`} fill={color} fillOpacity="0.3" stroke={color} strokeWidth="1.6" />
              ) : (
                <circle cx={x} cy={y} r={r} fill={color} fillOpacity="0.28" stroke={color} strokeWidth="1.6" />
              )}
              <text x={x} y={y - r - 4} textAnchor="middle" fill="#eae6df" fontSize="8.8">{short}</text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export function PillarDeltaBars({ duel }: { duel: BenchDuelReport }) {
  return (
    <div className="bench-delta-list">
      {duel.pillar_deltas.map(row => {
        const a = row.score_a ?? 0;
        const b = row.score_b ?? 0;
        const delta = row.delta;
        return (
          <div key={row.pillar} className="bench-delta-row">
            <span className="bench-delta-label">{row.label_it}</span>
            <div className="bench-delta-bars">
              <div className="bench-delta-track"><i style={{ width: `${a}%`, background: modelColor(0) }} /><span>{row.score_a != null ? `${a.toFixed(0)}%` : "—"}</span></div>
              <div className="bench-delta-track"><i style={{ width: `${b}%`, background: modelColor(1) }} /><span>{row.score_b != null ? `${b.toFixed(0)}%` : "—"}</span></div>
            </div>
            <b className={delta == null ? "muted" : delta > 0 ? "green" : delta < 0 ? "pink" : "muted"}>
              {delta == null ? "—" : `${delta > 0 ? "+" : ""}${delta.toFixed(1)}`}
            </b>
          </div>
        );
      })}
    </div>
  );
}
