/** Clean Arena-inspired SVG visualizations for Kikkoderiso Prism Benchmarks:
 *  - ArenaBarChart: vertical bar chart with 95% CI whiskers and clickable bars
 *  - ArenaParetoChart: Pareto frontier polyline (Score vs Speed tok/s or Avg Time/Task)
 */

import { useState } from "react";
import type { RankedModelView } from "../lib/bench";

function shortModelName(name: string): { line1: string; line2: string } {
  const clean = name
    .replace(/\.gguf$/i, "")
    .replace(/\.basalt$/i, "")
    .replace(/-00001-of-\d+$/i, "");
  const quantMatch = clean.match(/(IQ[1-4]_[A-Z0-9]+|Q[2-8]_(?:K_[A-Z]+|0|1|K)|PLE-Q4|3\.1bpw|Q4IQ)/i);
  const quant = quantMatch ? quantMatch[1]! : "";
  const base = quant ? clean.replace(new RegExp(`[-_.]?${quant.replace(".", "\\.")}.*$`, "i"), "") : clean;
  const trimmed = base.length > 18 ? `${base.slice(0, 17)}…` : base;
  return { line1: trimmed, line2: quant || "" };
}

export function ArenaBarChart({
  models,
  categoryLabel,
  onSelectModel,
}: {
  models: RankedModelView[];
  categoryLabel: string;
  onSelectModel?: (modelKey: string) => void;
}) {
  const [hoveredKey, setHoveredKey] = useState<string | null>(null);
  const items = models.filter(m => m.hasScore).slice(0, 14);
  if (!items.length) {
    return <div className="bench-empty-chart">Nessun punteggio disponibile per {categoryLabel}.</div>;
  }
  const hasBothKinds = items.some(i => i.row.kind === "cloud") && items.some(i => i.row.kind !== "cloud");

  const minVal = Math.max(0, Math.floor((Math.min(...items.map(i => i.ciLow)) - 8) / 10) * 10);
  const yMin = items.length >= 2 && minVal >= 30 ? Math.min(minVal, 50) : 0;
  const yMax = 100;
  const span = Math.max(10, yMax - yMin);

  const w = Math.max(680, items.length * 82 + 72);
  const h = 248;
  const padL = 44;
  const padR = 20;
  const padT = 28;
  const padB = 56;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const slotW = plotW / items.length;
  const barW = Math.min(46, Math.max(22, slotW * 0.56));

  const sy = (val: number) => padT + plotH - ((Math.max(yMin, Math.min(yMax, val)) - yMin) / span) * plotH;
  const ticks: number[] = [];
  const step = span <= 50 ? 10 : 25;
  for (let t = yMin; t <= yMax; t += step) ticks.push(t);
  if (ticks[ticks.length - 1] !== yMax) ticks.push(yMax);

  return (
    <div className="arena-bar-scroll">
      {hasBothKinds && (
        <div className="arena-chart-legend">
          <span><i className="leg-dot local" /> Locale (GPU)</span>
          <span><i className="leg-dot cloud" /> Frontiera (API Cloud)</span>
        </div>
      )}
      <svg
        viewBox={`0 0 ${w} ${h}`}
        className="arena-bar-svg"
        role="img"
        aria-label={`Classifica ${categoryLabel}`}
      >
        {ticks.map(tk => {
          const y = sy(tk);
          return (
            <g key={tk}>
              <line x1={padL} y1={y} x2={w - padR} y2={y} stroke="#242421" strokeWidth="1" />
              <text x={padL - 8} y={y + 3.5} textAnchor="end" fill="#77746d" fontSize="10">
                {tk}%
              </text>
            </g>
          );
        })}

        <line x1={padL} y1={padT + plotH} x2={w - padR} y2={padT + plotH} stroke="#3c3b36" strokeWidth="1" />

        {items.map((item, idx) => {
          const cx = padL + idx * slotW + slotW / 2;
          const x = cx - barW / 2;
          const y = sy(item.score);
          const barH = Math.max(2, padT + plotH - y);
          const isHover = hoveredKey === item.row.model_key;
          const isTop = idx === 0;
          const isCloud = item.row.kind === "cloud";
          const fill = isCloud ? (isTop ? "#a882ff" : "#8b63e6") : (isTop ? "#2cc4d0" : "#2499a8");
          const yCiHi = sy(item.ciHigh);
          const yCiLo = sy(item.ciLow);
          const { line1, line2 } = shortModelName(item.row.display_name.replace(/\s*\(Cloud\)\s*$/i, ""));

          return (
            <g
              key={item.row.model_key}
              className="arena-bar-group"
              opacity={hoveredKey && !isHover ? 0.45 : 1}
              style={{ cursor: onSelectModel ? "pointer" : "default", transition: "opacity .14s ease" }}
              onMouseEnter={() => setHoveredKey(item.row.model_key)}
              onMouseLeave={() => setHoveredKey(null)}
              onClick={() => onSelectModel?.(item.row.model_key)}
            >
              <title>
                {`${item.row.display_name}: ${item.score.toFixed(1)}% (IC95 ${item.ciLow.toFixed(0)}–${item.ciHigh.toFixed(0)}%)${item.row.mean_tps ? ` · ${item.row.mean_tps.toFixed(1)} tok/s` : ""}${isCloud && item.row.total_cost_usd > 0 ? ` · $${item.row.total_cost_usd.toFixed(3)}` : ""} — clicca per vedere gli errori`}
              </title>
              <rect
                x={x}
                y={y}
                width={barW}
                height={barH}
                rx="2"
                fill={fill}
                fillOpacity={isHover ? 1 : isTop ? 0.94 : 0.78}
              />
              {/* 95% CI Whisker */}
              {item.ciHigh > item.ciLow + 0.5 && (
                <g stroke="#d5d2cb" strokeWidth="1.2" opacity="0.72">
                  <line x1={cx} y1={yCiHi} x2={cx} y2={yCiLo} />
                  <line x1={cx - 4} y1={yCiHi} x2={cx + 4} y2={yCiHi} />
                  <line x1={cx - 4} y1={yCiLo} x2={cx + 4} y2={yCiLo} />
                </g>
              )}
              <text
                x={cx}
                y={Math.min(y, yCiHi) - 7}
                textAnchor="middle"
                fill={isTop ? "#f3f1ec" : "#c7c3ba"}
                fontSize="11"
                fontWeight={isTop ? "700" : "500"}
              >
                {item.score.toFixed(1)}
              </text>
              <text x={cx} y={padT + plotH + 17} textAnchor="middle" fill="#dbd7cf" fontSize="10" fontWeight="500">
                {line1}
              </text>
              <text x={cx} y={padT + plotH + 31} textAnchor="middle" fill={isCloud ? "#b99eff" : "#827e76"} fontSize="9">
                {isCloud ? `API · ${item.row.engine.replace(/^cloud:/, "")}` : (line2 || item.row.engine)}
              </text>
              {isCloud && item.row.total_cost_usd > 0 ? (
                <text x={cx} y={padT + plotH + 44} textAnchor="middle" fill="#b99eff" fontSize="8.5">
                  ${item.row.total_cost_usd.toFixed(3)}
                </text>
              ) : item.row.mean_tps != null ? (
                <text x={cx} y={padT + plotH + 44} textAnchor="middle" fill="#6b8f55" fontSize="8.5">
                  {item.row.mean_tps.toFixed(0)} tok/s
                </text>
              ) : null}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export function ArenaParetoChart({
  models,
  axis,
  onSelectModel,
}: {
  models: RankedModelView[];
  axis: "speed" | "time";
  onSelectModel?: (modelKey: string) => void;
}) {
  const [hoveredKey, setHoveredKey] = useState<string | null>(null);
  const valid = models.filter(m =>
    m.hasScore && (axis === "speed" ? (m.row.mean_tps ?? 0) > 0 : (m.avgTaskSec ?? 0) > 0),
  );
  if (!valid.length) {
    return <div className="bench-empty-chart">Nessuna misura reale disponibile per la frontiera Pareto.</div>;
  }

  const xValOf = (m: RankedModelView) => (axis === "speed" ? m.row.mean_tps ?? 0 : m.avgTaskSec ?? 0);
  const rawXs = valid.map(xValOf);
  const maxX = Math.max(axis === "speed" ? 50 : 10, Math.max(...rawXs) * 1.15);

  const w = 520;
  const h = 250;
  const padL = 44;
  const padR = 24;
  const padT = 22;
  const padB = 36;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  const minScore = Math.max(0, Math.floor((Math.min(...valid.map(v => v.score)) - 10) / 10) * 10);
  const yMin = Math.min(minScore, 60);
  const yMax = 100;
  const ySpan = Math.max(10, yMax - yMin);

  // For speed: higher X is better (right). For time: lower X is faster (left), matching Screenshot 1 (score rises as time rises)!
  const sx = (val: number) => padL + (Math.max(0, Math.min(maxX, val)) / maxX) * plotW;
  const sy = (score: number) => padT + plotH - ((Math.max(yMin, Math.min(yMax, score)) - yMin) / ySpan) * plotH;

  // Compute Pareto frontier for the active X axis!
  const frontierItems = valid
    .filter(cand => {
      const cx = xValOf(cand);
      return !valid.some(other => {
        if (other.row.model_key === cand.row.model_key) return false;
        const ox = xValOf(other);
        const betterOrEqX = axis === "speed" ? ox >= cx : ox <= cx;
        const strictlyBetterX = axis === "speed" ? ox > cx : ox < cx;
        return other.score >= cand.score && betterOrEqX && (other.score > cand.score || strictlyBetterX);
      });
    })
    .sort((a, b) => xValOf(a) - xValOf(b));

  const frontierKeys = new Set(frontierItems.map(f => f.row.model_key));
  const polyPoints = frontierItems.map(f => `${sx(xValOf(f)).toFixed(1)},${sy(f.score).toFixed(1)}`).join(" ");

  const yTicks = [yMin, Math.round(yMin + ySpan * 0.5), yMax];

  return (
    <div className="arena-pareto-box">
      <svg viewBox={`0 0 ${w} ${h}`} className="arena-pareto-svg" role="img" aria-label="Frontiera Pareto">
        {yTicks.map(sc => {
          const y = sy(sc);
          return (
            <g key={sc}>
              <line x1={padL} y1={y} x2={w - padR} y2={y} stroke="#23221f" strokeWidth="1" />
              <text x={padL - 8} y={y + 3.5} textAnchor="end" fill="#77746d" fontSize="9.5">
                {sc}%
              </text>
            </g>
          );
        })}
        {[0, 0.25, 0.5, 0.75, 1].map(frac => {
          const val = Math.round(maxX * frac);
          const x = sx(val);
          return (
            <g key={frac}>
              <line x1={x} y1={padT} x2={x} y2={h - padB} stroke="#1f1e1b" strokeWidth="1" />
              <text x={x} y={h - padB + 14} textAnchor="middle" fill="#77746d" fontSize="9.5">
                {axis === "speed" ? `${val}` : `${val}s`}
              </text>
            </g>
          );
        })}
        <text x={padL + plotW / 2} y={h - 6} textAnchor="middle" fill="#8f8b83" fontSize="9.5" letterSpacing="0.06em">
          {axis === "speed" ? "VELOCITÀ REALE (TOK/S · PIÙ ALTO = PIÙ VELOCE)" : "TEMPO MEDIO PER TASK (SECONDI · PIÙ BASSO = PIÙ VELOCE)"}
        </text>

        {frontierItems.length >= 2 && (
          <polyline
            points={polyPoints}
            fill="none"
            stroke="#2cc4d0"
            strokeWidth="2"
            strokeLinejoin="round"
            opacity="0.88"
          />
        )}

        {valid.map((m, idx) => {
          const x = sx(xValOf(m));
          const y = sy(m.score);
          const isFront = frontierKeys.has(m.row.model_key);
          const isHover = hoveredKey === m.row.model_key;
          const label = shortModelName(m.row.display_name).line1;
          const nearRight = x > w - padR - 90;
          const labelAnchor = nearRight ? "end" : "start";
          const lx = nearRight ? x - 9 : x + 9;
          const ly = y + (idx % 2 === 0 ? -7 : 12);

          return (
            <g
              key={m.row.model_key}
              style={{ cursor: onSelectModel ? "pointer" : "default" }}
              onMouseEnter={() => setHoveredKey(m.row.model_key)}
              onMouseLeave={() => setHoveredKey(null)}
              onClick={() => onSelectModel?.(m.row.model_key)}
            >
              <title>{`${m.row.display_name} · ${m.score.toFixed(1)}% · ${m.row.mean_tps?.toFixed(1) ?? "—"} tok/s · ${m.avgTaskSec ?? "—"}s/task`}</title>
              <circle
                cx={x}
                cy={y}
                r={isHover ? 6.5 : isFront ? 5.2 : 3.6}
                fill={isFront ? "#2cc4d0" : "#5c5953"}
                stroke={isHover ? "#f3f1ec" : isFront ? "#0f1516" : "none"}
                strokeWidth={isHover ? 1.8 : 1.2}
              />
              {(isFront || isHover) && (
                <text
                  x={lx}
                  y={Math.max(padT + 10, Math.min(h - padB - 6, ly))}
                  textAnchor={labelAnchor}
                  fill={isHover ? "#ffffff" : "#e2dfd8"}
                  fontSize="9.8"
                  fontWeight={isFront ? "600" : "400"}
                >
                  {label}
                </text>
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}
