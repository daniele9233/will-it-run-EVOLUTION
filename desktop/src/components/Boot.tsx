import { useEffect, useEffectEvent, useRef, useState } from "react";
import { RotateCcw } from "lucide-react";
import { t } from "../lib/i18n";
import { AppVersion } from "./AppVersion";
import "./boot.css";

type Pt = readonly [number, number];
type Projector = (x: number, y: number, z: number) => Pt;

const WORD_LINES = ["LUNGA VITA AGLI AUDACI", "RIBELLI E SOGNATORI"] as const;
const WORD = WORD_LINES.join(" ");
const SLOT_POOL = "ABCDEFGHIKLMNOPQRSTUVXYZ";

interface WordSlot {
  ch: string;
  line: number;
  unitOffset: number;
}

const SPACE_UNIT = 0.62;
const LINE_UNITS = WORD_LINES.map((line) =>
  line.split("").reduce((acc, ch) => acc + (ch === " " ? SPACE_UNIT : 1), 0),
);
const MAX_LINE_UNITS = Math.max(...LINE_UNITS);

const WORD_SLOTS: readonly WordSlot[] = (() => {
  const slots: WordSlot[] = [];
  WORD_LINES.forEach((line, lineIdx) => {
    let cursor = 0;
    for (const ch of line) {
      if (ch === " ") {
        cursor += SPACE_UNIT;
      } else {
        slots.push({ ch, line: lineIdx, unitOffset: cursor + 0.5 });
        cursor += 1;
      }
    }
  });
  return slots;
})();

const GEN_START = 1.4;
const STEP_DUR = 0.11;

const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));
const mix = (a: number, b: number, f: number) => a + (b - a) * f;
const rnd = (n: number) => {
  const a = Math.sin(n * 17.114 + 3.46) * 4172.113;
  return a - Math.floor(a);
};
const fmtNum = (n: number) => (n >= 0 ? "+" : "") + n.toFixed(2);

interface TokenItem {
  txt: string;
  id: string;
  vec: readonly number[];
}

interface CandidateItem {
  txt: string;
  id: string;
  p: number;
}

interface AutoregressiveStep {
  tokens: readonly TokenItem[];
  cands: readonly CandidateItem[];
}

interface LetterGenCand {
  win: string;
  id: string;
  p: number;
  alt: readonly (readonly [string, string, number])[];
}

const SEQ_STEPS: readonly AutoregressiveStep[] = [
  {
    tokens: [
      { txt: "local", id: "014820", vec: [0.82, -0.41, 0.65, -0.19, 0.73, -0.52] },
      { txt: "·model", id: "004912", vec: [-0.36, 0.78, 0.24, 0.91, -0.44, 0.58] },
      { txt: "·thinks", id: "029104", vec: [0.61, 0.32, -0.84, 0.47, 0.18, -0.71] },
      { txt: "·inside", id: "008315", vec: [-0.72, -0.25, 0.56, -0.63, 0.89, 0.34] },
      { txt: "·your", id: "000534", vec: [0.44, -0.68, 0.31, 0.77, -0.29, 0.62] },
    ],
    cands: [
      { txt: "·silicon", id: "041902", p: 0.74 },
      { txt: "·memory", id: "012044", p: 0.14 },
      { txt: "·graph", id: "019881", p: 0.08 },
      { txt: "·device", id: "007120", p: 0.04 },
    ],
  },
  {
    tokens: [
      { txt: "·model", id: "004912", vec: [-0.36, 0.78, 0.24, 0.91, -0.44, 0.58] },
      { txt: "·thinks", id: "029104", vec: [0.61, 0.32, -0.84, 0.47, 0.18, -0.71] },
      { txt: "·inside", id: "008315", vec: [-0.72, -0.25, 0.56, -0.63, 0.89, 0.34] },
      { txt: "·your", id: "000534", vec: [0.44, -0.68, 0.31, 0.77, -0.29, 0.62] },
      { txt: "·silicon", id: "041902", vec: [0.91, 0.22, -0.54, 0.68, 0.41, -0.37] },
    ],
    cands: [
      { txt: "·with", id: "000449", p: 0.68 },
      { txt: "·zero", id: "018204", p: 0.19 },
      { txt: "·at", id: "000379", p: 0.09 },
      { txt: "·on", id: "000389", p: 0.04 },
    ],
  },
  {
    tokens: [
      { txt: "·thinks", id: "029104", vec: [0.61, 0.32, -0.84, 0.47, 0.18, -0.71] },
      { txt: "·inside", id: "008315", vec: [-0.72, -0.25, 0.56, -0.63, 0.89, 0.34] },
      { txt: "·your", id: "000534", vec: [0.44, -0.68, 0.31, 0.77, -0.29, 0.62] },
      { txt: "·silicon", id: "041902", vec: [0.91, 0.22, -0.54, 0.68, 0.41, -0.37] },
      { txt: "·with", id: "000449", vec: [-0.28, 0.64, 0.49, -0.51, 0.36, 0.82] },
    ],
    cands: [
      { txt: "·zero", id: "018204", p: 0.79 },
      { txt: "·full", id: "002539", p: 0.11 },
      { txt: "·live", id: "005614", p: 0.06 },
      { txt: "·fast", id: "004995", p: 0.04 },
    ],
  },
  {
    tokens: [
      { txt: "·inside", id: "008315", vec: [-0.72, -0.25, 0.56, -0.63, 0.89, 0.34] },
      { txt: "·your", id: "000534", vec: [0.44, -0.68, 0.31, 0.77, -0.29, 0.62] },
      { txt: "·silicon", id: "041902", vec: [0.91, 0.22, -0.54, 0.68, 0.41, -0.37] },
      { txt: "·with", id: "000449", vec: [-0.28, 0.64, 0.49, -0.51, 0.36, 0.82] },
      { txt: "·zero", id: "018204", vec: [0.55, -0.79, 0.22, 0.64, -0.31, 0.48] },
    ],
    cands: [
      { txt: "·cloud", id: "010294", p: 0.83 },
      { txt: "·latency", id: "031904", p: 0.09 },
      { txt: "·limits", id: "014402", p: 0.05 },
      { txt: "·noise", id: "016711", p: 0.03 },
    ],
  },
];

const LETTER_GEN_CANDS: readonly LetterGenCand[] = WORD_SLOTS.map(({ ch }, idx) => {
  const code = ch.charCodeAt(0);
  const winP = Math.round((0.86 + rnd(idx * 11 + code) * 0.1) * 100) / 100;
  const rem = Math.round((1 - winP) * 100);
  const p1 = Math.max(1, Math.round(rem * 0.52));
  const p2 = Math.max(1, Math.round(rem * 0.3));
  const p3 = Math.max(1, rem - p1 - p2);
  const alts: [string, string, number][] = [];
  const probs = [p1 / 100, p2 / 100, p3 / 100];
  let probe = (idx * 7 + code) % SLOT_POOL.length;
  while (alts.length < 3) {
    const cand = SLOT_POOL[probe % SLOT_POOL.length]!;
    probe += 5;
    if (cand !== ch && !alts.some(([a]) => a === cand)) {
      alts.push([cand, String(cand.charCodeAt(0)).padStart(6, "0"), probs[alts.length]!]);
    }
  }
  return {
    win: ch,
    id: String(code).padStart(6, "0"),
    p: winP,
    alt: alts,
  };
});

function createMonoGlow(): HTMLCanvasElement {
  const g = document.createElement("canvas");
  g.width = 64;
  g.height = 64;
  const ctx = g.getContext("2d")!;
  const grad = ctx.createRadialGradient(32, 32, 0, 32, 32, 32);
  grad.addColorStop(0, "rgba(255, 255, 255, 1)");
  grad.addColorStop(0.24, "rgba(234, 230, 223, 0.72)");
  grad.addColorStop(0.58, "rgba(234, 230, 223, 0.16)");
  grad.addColorStop(1, "rgba(234, 230, 223, 0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 64, 64);
  return g;
}

function drawSlab(
  ctx: CanvasRenderingContext2D,
  p: Projector,
  x: number,
  W: number,
  H: number,
  zOff: number,
  alpha: number,
  glowVal: number,
  seed: number,
) {
  if (alpha <= 0.01) return;
  const A = p(x, -W, -H + zOff);
  const B = p(x, W, -H + zOff);
  const C = p(x, W, H + zOff);
  const D = p(x, -W, H + zOff);

  ctx.save();
  ctx.beginPath();
  ctx.moveTo(A[0], A[1]);
  ctx.lineTo(B[0], B[1]);
  ctx.lineTo(C[0], C[1]);
  ctx.lineTo(D[0], D[1]);
  ctx.closePath();

  ctx.fillStyle = `rgba(17, 17, 16, ${(0.84 * alpha).toFixed(3)})`;
  ctx.fill();
  ctx.lineWidth = glowVal > 0.35 ? 1.4 : 0.85;
  ctx.strokeStyle = `rgba(234, 230, 223, ${(clamp(0.18 + glowVal * 0.72, 0, 1) * alpha).toFixed(3)})`;
  ctx.stroke();

  const divs = 6;
  ctx.strokeStyle = `rgba(234, 230, 223, ${((0.055 + glowVal * 0.14) * alpha).toFixed(3)})`;
  ctx.lineWidth = 0.65;
  ctx.beginPath();
  for (let i = 1; i < divs; i++) {
    const u = -W + (i / divs) * 2 * W;
    const v = -H + (i / divs) * 2 * H + zOff;
    const p1 = p(x, u, -H + zOff);
    const p2 = p(x, u, H + zOff);
    ctx.moveTo(p1[0], p1[1]);
    ctx.lineTo(p2[0], p2[1]);
    const q1 = p(x, -W, v);
    const q2 = p(x, W, v);
    ctx.moveTo(q1[0], q1[1]);
    ctx.lineTo(q2[0], q2[1]);
  }
  ctx.stroke();

  if (glowVal > 0.2) {
    ctx.fillStyle = "#eae6df";
    for (let i = 0; i < divs; i++) {
      for (let j = 0; j < divs; j++) {
        const v = rnd(seed * 31 + i * 7 + j * 13);
        if (v < 0.64) continue;
        const pt = p(x, -W + ((i + 0.5) / divs) * 2 * W, -H + ((j + 0.5) / divs) * 2 * H + zOff);
        ctx.globalAlpha = (0.24 + v * 0.62) * alpha;
        ctx.fillRect(pt[0] - 1, pt[1] - 1, 2, 2);
      }
    }
  }
  ctx.restore();
}

function drawEmitterBeam(
  ctx: CanvasRenderingContext2D,
  glow: HTMLCanvasElement,
  fromPt: Pt,
  toPt: Pt,
  prog: number,
  alpha = 1,
) {
  if (alpha <= 0.01) return;
  const midY = mix(fromPt[1], toPt[1], 0.55);
  const c1: Pt = [fromPt[0], midY];
  const c2: Pt = [toPt[0], midY];
  ctx.save();
  ctx.strokeStyle = `rgba(234, 230, 223, ${(0.24 * alpha).toFixed(3)})`;
  ctx.lineWidth = 1;
  ctx.setLineDash([3, 5]);
  ctx.beginPath();
  ctx.moveTo(fromPt[0], fromPt[1]);
  ctx.bezierCurveTo(c1[0], c1[1], c2[0], c2[1], toPt[0], toPt[1]);
  ctx.stroke();
  ctx.setLineDash([]);

  const q = clamp(prog, 0, 1);
  const inv = 1 - q;
  const px = inv * inv * inv * fromPt[0] + 3 * inv * inv * q * c1[0] + 3 * inv * q * q * c2[0] + q * q * q * toPt[0];
  const py = inv * inv * inv * fromPt[1] + 3 * inv * inv * q * c1[1] + 3 * inv * q * q * c2[1] + q * q * q * toPt[1];
  ctx.globalAlpha = clamp(alpha * 0.95, 0, 1);
  ctx.drawImage(glow, px - 14, py - 14, 28, 28);
  ctx.restore();
}

function drawScene(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  t: number,
  glow: HTMLCanvasElement,
) {
  ctx.fillStyle = "#0a0a0a";
  ctx.fillRect(0, 0, w, h);

  // Subtle matte obsidian depth
  const vg = ctx.createRadialGradient(w * 0.5, h * 0.34, 16, w * 0.5, h * 0.42, Math.max(w, h) * 0.7);
  vg.addColorStop(0, "rgba(24, 23, 22, 0.52)");
  vg.addColorStop(0.6, "rgba(12, 12, 11, 0.22)");
  vg.addColorStop(1, "rgba(10, 10, 10, 0)");
  ctx.fillStyle = vg;
  ctx.fillRect(0, 0, w, h);

  const glowDot = (x: number, y: number, r: number, alpha = 1) => {
    if (alpha <= 0.01) return;
    ctx.globalAlpha = clamp(alpha, 0, 1);
    ctx.drawImage(glow, x - r, y - r, r * 2, r * 2);
    ctx.globalAlpha = 1;
  };

  const drawFiberCurve = (a: Pt, b: Pt, alpha: number, q = -1, r = 9) => {
    if (alpha <= 0.01) return;
    const dx = (b[0] - a[0]) * 0.48;
    const c1: Pt = [a[0] + dx, a[1]];
    const c2: Pt = [b[0] - dx, b[1]];
    ctx.strokeStyle = `rgba(234, 230, 223, ${clamp(alpha, 0, 1).toFixed(3)})`;
    ctx.lineWidth = alpha > 0.35 ? 1.15 : 0.75;
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    ctx.bezierCurveTo(c1[0], c1[1], c2[0], c2[1], b[0], b[1]);
    ctx.stroke();
    if (q >= 0 && q <= 1) {
      const inv = 1 - q;
      const px = inv * inv * inv * a[0] + 3 * inv * inv * q * c1[0] + 3 * inv * q * q * c2[0] + q * q * q * b[0];
      const py = inv * inv * inv * a[1] + 3 * inv * inv * q * c1[1] + 3 * inv * q * q * c2[1] + q * q * q * b[1];
      glowDot(px, py, r, Math.min(1, alpha * 2.2));
    }
  };

  // Ambient subtle 1px monochrome graphite dust
  ctx.fillStyle = "#eae6df";
  for (let d = 0; d < 36; d++) {
    const gx = (((rnd(d * 19) * 1.15 + t * 0.014) % 1.15) - 0.05) * w;
    const gy = (0.06 + rnd(d * 37) * 0.56) * h + Math.sin(t * 0.65 + d) * 3;
    ctx.globalAlpha = 0.05 + rnd(d * 53) * 0.14;
    ctx.fillRect(gx, gy, 1.3, 1.3);
  }
  ctx.globalAlpha = 1;

  // --- Full Autoregressive Pipeline (Token + ID + Vectors -> 3D Backbone -> Softmax + Feedback Loop) ---
  const sc = Math.min(w / 1240, (h * 0.56) / 385);
  const ox = (w - 1240 * sc) * 0.5;
  const oy = Math.max(h * 0.065, (h * 0.61 - 385 * sc) * 0.5 + h * 0.02);
  const outAnchor: Pt = [ox + 1094 * sc, oy + 354 * sc];

  // Phase tracking for W3 Logit Probability Slot-Lock wordmark generation
  const rawIdx = (t - GEN_START) / STEP_DUR;
  const activeIdx = Math.floor(rawIdx);
  const isGeneratingWord = t >= GEN_START && activeIdx < WORD_SLOTS.length;
  const genEnd = GEN_START + WORD_SLOTS.length * STEP_DUR;
  const postGenT = Math.max(0, t - genEnd);
  const cycle = Math.floor(postGenT / 3.4) % SEQ_STEPS.length;
  const cycleProg = (postGenT % 3.4) / 3.4;
  const stepData = SEQ_STEPS[t < genEnd ? 0 : cycle]!;

  const activeCand = isGeneratingWord ? LETTER_GEN_CANDS[activeIdx]! : null;
  const cands: readonly CandidateItem[] = activeCand
    ? [
        { txt: `"${activeCand.win}"`, id: activeCand.id, p: activeCand.p },
        ...activeCand.alt.map(([c, id, p]) => ({ txt: `"${c}"`, id, p })),
      ]
    : stepData.cands;

  ctx.save();
  ctx.translate(ox, oy);
  ctx.scale(sc, sc);

  // Column labels
  const headA = clamp(t / 0.65, 0, 1);
  ctx.font = '11px Consolas, "Liberation Mono", monospace';
  ctx.fillStyle = `rgba(150, 145, 138, ${headA.toFixed(2)})`;
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  ctx.fillText("01 / TOKEN", 34, 22);
  ctx.fillText("ID", 150, 22);
  ctx.fillText("02 / VECTOR [d=6]", 224, 22);
  ctx.textAlign = "center";
  ctx.fillText("03 / TRANSFORMER BACKBONE (L01..L16)", 622, 22);
  ctx.textAlign = "right";
  ctx.fillText(isGeneratingWord ? "04 / GENERATING WORDMARK" : "04 / NEXT TOKEN (SOFTMAX)", 1204, 22);

  // Center 16-layer 3D Backbone assembling piece by piece -> live layer heartbeat
  const plane: Projector = (x, y, z) => [622 + x * 0.88 + y * 0.46, 182 - x * 0.2 + y * 0.24 + z * 0.92];
  const depth = 16;
  const slab = (i: number) => (i - (depth - 1) / 2) * 21;
  const activeLayer = isGeneratingWord
    ? (clamp(rawIdx / WORD_SLOTS.length, 0, 1) * depth * 1.15) % depth
    : t > 1.85
      ? ((postGenT * 6.5) % (depth + 5)) - 2
      : -99;

  for (let i = 0; i < depth; i++) {
    const build = clamp((t - 0.14 - i * 0.075) / 0.52, 0, 1);
    if (build <= 0) continue;
    const ease = 1 - Math.pow(1 - build, 3);
    const zOff = (1 - ease) * (i % 2 === 0 ? -48 : 48);
    const dist = Math.abs(i - activeLayer);
    const pulse = t > 1.85 || isGeneratingWord ? Math.max(0, 1 - dist / 2.2) : (1 - ease) * 0.8;
    drawSlab(ctx, plane, slab(i), 62, 74, zOff, ease, pulse, i + 1);
  }

  // Backbone entrance & exit rails
  const railIn = plane(slab(0), -62, 0);
  const railOut = plane(slab(depth - 1), 62, 0);
  if (t > 0.65) {
    const fa = clamp((t - 0.65) / 0.6, 0, 1);
    for (let f = 0; f < 16; f++) {
      const y = -50 + (f / 15) * 100;
      const z = -56 + rnd(f * 13) * 112;
      const a = plane(slab(0), y, z);
      const b = plane(slab(depth - 1), y, z);
      const q = t > 1.85 || isGeneratingWord ? (t * (isGeneratingWord ? 1.45 : 0.72) + f * 0.08) % 1 : -1;
      drawFiberCurve(a, b, (0.1 + (q > 0 ? 0.18 : 0)) * fa, q, 6);
    }
  }

  // Left columns: 01 / TOKEN + ID + 02 / VECTOR [d=6]
  stepData.tokens.forEach((tok, idx) => {
    const show = clamp((t - idx * 0.1) / 0.42, 0, 1);
    if (show <= 0) return;
    const cy = 72 + idx * 54;
    const latest = idx === stepData.tokens.length - 1;

    ctx.globalAlpha = show;
    ctx.fillStyle = latest ? "rgba(234, 230, 223, 0.08)" : "rgba(234, 230, 223, 0.03)";
    ctx.strokeStyle = latest ? "rgba(234, 230, 223, 0.62)" : "rgba(234, 230, 223, 0.22)";
    ctx.lineWidth = latest ? 1.2 : 0.85;
    ctx.beginPath();
    ctx.roundRect(34, cy - 18, 174, 36, 3);
    ctx.fill();
    ctx.stroke();

    ctx.font = '13px Consolas, "Liberation Mono", monospace';
    ctx.fillStyle = latest ? "#eae6df" : "#c8c3bc";
    ctx.textAlign = "left";
    ctx.fillText(tok.txt, 44, cy);

    ctx.font = '11px Consolas, "Liberation Mono", monospace';
    ctx.fillStyle = "#87827b";
    ctx.textAlign = "right";
    ctx.fillText(`#${tok.id}`, 198, cy);

    // Vector box with 6 signed bars + numeric preview
    ctx.fillStyle = "rgba(18, 18, 17, 0.86)";
    ctx.strokeStyle = latest ? "rgba(234, 230, 223, 0.42)" : "rgba(234, 230, 223, 0.16)";
    ctx.beginPath();
    ctx.roundRect(224, cy - 18, 178, 36, 3);
    ctx.fill();
    ctx.stroke();

    tok.vec.forEach((v, j) => {
      const bx = 234 + j * 14;
      const hBar = Math.abs(v) * 11;
      ctx.fillStyle = v >= 0 ? "#eae6df" : "#6c6862";
      ctx.fillRect(bx, v >= 0 ? cy - hBar : cy, 8, hBar);
    });
    ctx.fillStyle = "#3a3835";
    ctx.fillRect(232, cy, 86, 1);

    ctx.font = '10px Consolas, "Liberation Mono", monospace';
    ctx.fillStyle = "#9d9891";
    ctx.textAlign = "left";
    ctx.fillText(`[${fmtNum(tok.vec[0]!)}, ${fmtNum(tok.vec[1]!)}]`, 324, cy);

    const q = t > 1.85 || isGeneratingWord ? (t * (isGeneratingWord ? 1.55 : 0.85) + idx * 0.16) % 1 : -1;
    drawFiberCurve([402, cy], [railIn[0], railIn[1] + (idx - 2) * 20], 0.24 * show, q, 7);
  });
  ctx.globalAlpha = 1;

  // Right column: 04 / NEXT TOKEN (SOFTMAX)
  const outA = clamp((t - 1.05) / 0.55, 0, 1);
  if (outA > 0) {
    ctx.globalAlpha = outA;
    cands.forEach((cand, idx) => {
      const cy = 86 + idx * 58;
      const win = idx === 0;
      const q = (t > 1.85 || isGeneratingWord) && win ? (t * (isGeneratingWord ? 1.9 : 1.05)) % 1 : -1;
      drawFiberCurve([railOut[0], railOut[1] + (idx - 1.5) * 18], [986, cy], (win ? 0.56 : 0.16) * outA, q, 9);

      ctx.fillStyle = win ? "rgba(234, 230, 223, 0.11)" : "rgba(234, 230, 223, 0.025)";
      ctx.strokeStyle = win ? "rgba(234, 230, 223, 0.85)" : "rgba(234, 230, 223, 0.2)";
      ctx.lineWidth = win ? 1.4 : 0.85;
      ctx.beginPath();
      ctx.roundRect(986, cy - 20, 216, 40, 3);
      ctx.fill();
      ctx.stroke();

      ctx.font = '13px Consolas, "Liberation Mono", monospace';
      ctx.fillStyle = win ? "#eae6df" : "#8d8982";
      ctx.textAlign = "left";
      ctx.fillText(cand.txt, 1000, cy - 5);
      ctx.textAlign = "right";
      ctx.fillText(`${Math.round(cand.p * 100)}%`, 1190, cy - 5);

      ctx.font = '10px Consolas, "Liberation Mono", monospace';
      ctx.fillStyle = "#6e6a64";
      ctx.textAlign = "left";
      ctx.fillText(`#${cand.id}`, 1000, cy + 11);

      ctx.fillStyle = "#262523";
      ctx.fillRect(1062, cy + 9, 128, 3);
      ctx.fillStyle = win ? "#eae6df" : "#6b6862";
      ctx.fillRect(1062, cy + 9, 128 * cand.p, 3);
    });
    ctx.globalAlpha = 1;

    // Dashed autoregressive feedback loop returning winning token into context
    ctx.setLineDash([4, 6]);
    ctx.strokeStyle = `rgba(234, 230, 223, ${(t > 1.9 ? 0.34 : 0.16) * outA})`;
    ctx.lineWidth = 1.1;
    ctx.beginPath();
    ctx.moveTo(1202, 86);
    ctx.lineTo(1222, 86);
    ctx.lineTo(1222, 354);
    ctx.lineTo(85, 354);
    ctx.lineTo(85, 312);
    ctx.stroke();
    ctx.setLineDash([]);

    if (isGeneratingWord && activeCand) {
      ctx.fillStyle = "#0a0a0a";
      ctx.fillRect(462, 342, 316, 22);
      ctx.fillStyle = "#eae6df";
      ctx.font = '11px Consolas, "Liberation Mono", monospace';
      ctx.textAlign = "center";
      ctx.fillText(
        `ARGMAX SLOT [${String(activeIdx + 1).padStart(2, "0")}/${WORD_SLOTS.length}] → "${activeCand.win}" (${Math.round(activeCand.p * 100)}%)`,
        620,
        353,
      );
    } else if (t >= genEnd && cycleProg > 0.58) {
      const fb = (cycleProg - 0.58) / 0.42;
      const fx = mix(1180, 120, fb);
      glowDot(fx, 354, 14, 0.78);
      ctx.fillStyle = "#121211";
      ctx.strokeStyle = "rgba(234, 230, 223, 0.75)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(fx - 46, 340, 92, 26, 3);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = "#eae6df";
      ctx.font = '12px Consolas, "Liberation Mono", monospace';
      ctx.textAlign = "center";
      ctx.fillText(stepData.cands[0]!.txt, fx, 353);
    } else {
      ctx.fillStyle = "#0a0a0a";
      ctx.fillRect(522, 342, 196, 22);
      ctx.fillStyle = "rgba(155, 150, 143, 0.85)";
      ctx.font = '11px Consolas, "Liberation Mono", monospace';
      ctx.textAlign = "center";
      ctx.fillText("↶  NEXT TOKEN → CONTEXT", 620, 353);
    }
  }
  ctx.restore();

  // --- W3: Logit Probability Slot-Lock (Argmax Sampling) for `LUNGA VITA AGLI AUDACI RIBELLI E SOGNATORI` ---
  const wordW = Math.min(w * 0.86, h * 1.56);
  const step = wordW / MAX_LINE_UNITS;
  const fontSize = Math.round(clamp(Math.min(step * 1.38, h * 0.072), 20, 74));
  const lineYs = [h * 0.695, h * 0.785] as const;

  ctx.save();
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";

  WORD_SLOTS.forEach(({ ch, line, unitOffset }, idx) => {
    const lockAt = GEN_START + idx * STEP_DUR;
    const startSpin = lockAt - 0.42;
    if (t < startSpin) return;

    const lineWidth = LINE_UNITS[line]! * step;
    const cx = (w - lineWidth) * 0.5 + unitOffset * step;
    const cy = lineYs[line]!;
    const locked = t >= lockAt;

    if (!locked) {
      const spinProg = clamp((t - startSpin) / 0.42, 0, 1);
      const tick = Math.floor(t * 22 + idx * 13);
      const cMain = SLOT_POOL[tick % SLOT_POOL.length]!;
      const cTop = SLOT_POOL[(tick + 7) % SLOT_POOL.length]!;
      const cBot = SLOT_POOL[(tick + 13) % SLOT_POOL.length]!;

      ctx.font = `700 ${fontSize}px "Bahnschrift Condensed", "Arial Narrow", Impact, sans-serif`;
      ctx.fillStyle = `rgba(234, 230, 223, ${(0.22 * spinProg).toFixed(3)})`;
      ctx.fillText(cTop, cx, cy - fontSize * 0.42);
      ctx.fillText(cBot, cx, cy + fontSize * 0.42);
      ctx.fillStyle = `rgba(234, 230, 223, ${(0.72 * spinProg).toFixed(3)})`;
      ctx.fillText(cMain, cx, cy);
    } else {
      const age = t - lockAt;
      const flash = clamp(1 - age / 0.38, 0, 1);

      if (idx === activeIdx && isGeneratingWord) {
        drawEmitterBeam(ctx, glow, outAnchor, [cx, cy - fontSize * 0.52], clamp(age / STEP_DUR, 0, 1), 0.78);
      }

      ctx.font = `700 ${fontSize}px "Bahnschrift Condensed", "Arial Narrow", Impact, sans-serif`;
      ctx.fillStyle = flash > 0.4 ? "#ffffff" : "#eae6df";
      ctx.fillText(ch, cx, cy);

      // Brief argmax confidence readout below locked letter
      const metaA = clamp(1 - (age - 0.18) / 1.0, 0, 1);
      if (metaA > 0.02) {
        ctx.font = `400 ${Math.max(9, Math.round(fontSize * 0.16))}px Consolas, "Liberation Mono", monospace`;
        ctx.fillStyle = `rgba(170, 165, 158, ${(metaA * 0.85).toFixed(3)})`;
        ctx.fillText(`${Math.round(LETTER_GEN_CANDS[idx]!.p * 100)}%`, cx, cy + fontSize * 0.56);
      }
    }
  });
  ctx.restore();
}

export function Boot({ onDone }: { onDone: () => void }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const startRef = useRef<number>(performance.now());
  const [exiting, setExiting] = useState(false);

  function handleEnter() {
    if (exiting) return;
    setExiting(true);
    window.setTimeout(() => onDone(), 240);
  }

  const enterFromKey = useEffectEvent(() => {
    handleEnter();
  });

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const glow = createMonoGlow();
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    startRef.current = performance.now();

    let cssW = Math.max(1, window.innerWidth);
    let cssH = Math.max(1, window.innerHeight);
    let dpr = Math.min(window.devicePixelRatio || 1, 2);

    const syncSize = () => {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      cssW = Math.max(1, window.innerWidth);
      cssH = Math.max(1, window.innerHeight);
      const nextW = Math.max(1, Math.round(cssW * dpr));
      const nextH = Math.max(1, Math.round(cssH * dpr));
      if (canvas.width !== nextW || canvas.height !== nextH) {
        canvas.width = nextW;
        canvas.height = nextH;
      }
      if (reduced) {
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        drawScene(ctx, cssW, cssH, GEN_START + WORD_SLOTS.length * STEP_DUR + 1.0, glow);
      }
    };

    syncSize();
    window.addEventListener("resize", syncSize);

    let raf = 0;
    const run = (now: number) => {
      if (!document.hidden) {
        const seconds = (now - startRef.current) / 1000;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        drawScene(ctx, cssW, cssH, seconds, glow);
      }
      raf = requestAnimationFrame(run);
    };
    if (!reduced) {
      raf = requestAnimationFrame(run);
    }

    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Enter" || event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        enterFromKey();
      }
    };
    window.addEventListener("keydown", onKey, true);

    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", syncSize);
      window.removeEventListener("keydown", onKey, true);
    };
  }, []);

  function replayAssembly() {
    startRef.current = performance.now();
  }

  return (
    <div className={`kk-boot${exiting ? " kk-boot-exiting" : ""}`} role="region" aria-label={WORD}>
      <canvas ref={canvasRef} className="kk-boot-canvas" aria-hidden="true" />
      <div className="kk-boot-eyebrow">KIKKODERISO ENGINE</div>
      <button type="button" className="kk-boot-replay" title={t("Replay intro")} aria-label={t("Replay intro")} onClick={replayAssembly}>
        <RotateCcw aria-hidden="true" size={16} />
      </button>
      <div className="kk-boot-footer">
        <button type="button" className="kk-boot-enter" onClick={handleEnter} autoFocus>
          {t("Enter")}
        </button>
      </div>
      <AppVersion/>
    </div>
  );
}
