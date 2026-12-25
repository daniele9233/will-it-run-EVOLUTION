import { useEffect, useRef, useState, type Dispatch, type ReactNode, type SetStateAction } from "react";
import { Activity, Award, Box, Cpu, Download, Network, Power, ScanLine } from "lucide-react";

import { modelColor, type LeaderboardRow, type PillarMeta, type ToolReadiness } from "../lib/bench";
import { chatWorking, nativeChat, type LocalChatState } from "../lib/chat";
import type { HardwareRecommendResponse, MeasuredBenchmark } from "../lib/core";
import { graphEventToAtlas, personalName, projectName, type GraphActivationEvent } from "../lib/memory";
import { t } from "../lib/i18n";
import { sections, type Workspace } from "../lib/nav";
import { Scope } from "./Scope";

export interface HardwareScanActivity {
  scanning: boolean;
  progress: number;
  result: HardwareRecommendResponse | null;
}

export interface ModelsActivity {
  benchmarkingId: string | null;
  benchmarkingName: string | null;
  tuningId: string | null;
  tuningName: string | null;
  tuningStep: number;
  tuningTotal: number;
  tuningLabel: string | null;
  tuningBestTps: number | null;
  tunedCount: number;
  installedCount: number;
  measuredCount: number;
  topMeasuredTps: number | null;
  topMeasuredName: string | null;
  lastResult: MeasuredBenchmark | null;
  measuredList: MeasuredBenchmark[];
}

export interface DownloadsActivity {
  activeCount: number;
  completedCount: number;
  totalSpeedMbps: number;
  overallPct: number;
  activeName: string | null;
  freeNvmeGb: number | null;
}

export interface BenchActivity {
  running: boolean;
  autorunSpec: string | null;
  sessionTitle: string | null;
  activeModel: string | null;
  activeTask: string | null;
  completed: number;
  total: number;
  pct: number;
  topModel: string | null;
  topScore: number | null;
  topTps: number | null;
  pillars: PillarMeta[];
  leaderboard: LeaderboardRow[];
  tools: ToolReadiness | null;
}

export interface Studio3DStepSummary {
  id: string;
  title: string;
  status: "pending" | "running" | "done" | "failed" | "cancelled";
  triangles: number;
  durationMs: number | null;
}

export interface Studio3DActivity {
  running: boolean;
  phase: string;
  transport: "live" | "headless" | "solidcraft" | "neural";
  engine: "blender" | "solidcraft" | "mapanything" | "hunyuan3d";
  solidcraftAvailable: boolean;
  solidcraftVersion: string | null;
  mapanythingAvailable: boolean;
  hunyuanAvailable: boolean;
  unirigAvailable: boolean;
  memoryConnected: boolean;
  hasStep: boolean;
  hasStl: boolean;
  hasFbx: boolean;
  hasPoses: boolean;
  boneCount: number;
  animationCount: number;
  rigEngine: string | null;
  criticPasses: number;
  criticScore: number | null;
  cadVolumeCm3: number | null;
  mode: "sculpt" | "box";
  style: string;
  skill: string;
  stepIndex: number;
  totalSteps: number;
  steps: Studio3DStepSummary[];
  triangles: number;
  vramUsedMb: number | null;
  vramTotalMb: number | null;
  gpuLease: string;
  blenderVersion: string | null;
  mcpConnected: boolean;
  renderDevice: string | null;
  lastDurationMs: number | null;
}

export interface PanelActivityState {
  hardware: HardwareScanActivity;
  setHardware: Dispatch<SetStateAction<HardwareScanActivity>>;
  models: ModelsActivity;
  setModels: Dispatch<SetStateAction<ModelsActivity>>;
  downloads: DownloadsActivity;
  setDownloads: Dispatch<SetStateAction<DownloadsActivity>>;
  bench: BenchActivity;
  setBench: Dispatch<SetStateAction<BenchActivity>>;
  studio3d: Studio3DActivity;
  setStudio3d: Dispatch<SetStateAction<Studio3DActivity>>;
}

export function usePanelActivity(): PanelActivityState {
  const [hardware, setHardware] = useState<HardwareScanActivity>({ scanning: false, progress: 0, result: null });
  const [models, setModels] = useState<ModelsActivity>({
    benchmarkingId: null,
    benchmarkingName: null,
    tuningId: null,
    tuningName: null,
    tuningStep: 0,
    tuningTotal: 0,
    tuningLabel: null,
    tuningBestTps: null,
    tunedCount: 0,
    installedCount: 0,
    measuredCount: 0,
    topMeasuredTps: null,
    topMeasuredName: null,
    lastResult: null,
    measuredList: [],
  });
  const [downloads, setDownloads] = useState<DownloadsActivity>({
    activeCount: 0,
    completedCount: 0,
    totalSpeedMbps: 0,
    overallPct: 0,
    activeName: null,
    freeNvmeGb: null,
  });
  const [bench, setBench] = useState<BenchActivity>({
    running: false,
    autorunSpec: null,
    sessionTitle: null,
    activeModel: null,
    activeTask: null,
    completed: 0,
    total: 0,
    pct: 0,
    topModel: null,
    topScore: null,
    topTps: null,
    pillars: [],
    leaderboard: [],
    tools: null,
  });
  const [studio3d, setStudio3d] = useState<Studio3DActivity>({
    running: false,
    phase: "Standby",
    transport: "headless",
    engine: "blender",
    solidcraftAvailable: false,
    solidcraftVersion: null,
    mapanythingAvailable: false,
    hunyuanAvailable: false,
    unirigAvailable: false,
    memoryConnected: false,
    hasStep: false,
    hasStl: false,
    hasFbx: false,
    hasPoses: false,
    boneCount: 0,
    animationCount: 0,
    rigEngine: null,
    criticPasses: 0,
    criticScore: null,
    cadVolumeCm3: null,
    mode: "box",
    style: "cycles",
    skill: "Asset 3D Completo",
    stepIndex: 0,
    totalSteps: 4,
    steps: [],
    triangles: 0,
    vramUsedMb: null,
    vramTotalMb: null,
    gpuLease: "VRAM libera",
    blenderVersion: null,
    mcpConnected: false,
    renderDevice: null,
    lastDurationMs: null,
  });
  return { hardware, setHardware, models, setModels, downloads, setDownloads, bench, setBench, studio3d, setStudio3d };
}

function SidePanel({ title, status, children, name = "" }: { title: string; status?: ReactNode; children: ReactNode; name?: string }) {
  return <section className={`panel signal-panel ${name}`}>
    <div className="legend"><h2>{title}</h2><i/>{status && <span>{status}</span>}</div>
    <div className="panel-scroll">{children}</div>
  </section>;
}

const segments = ["abcdef", "bc", "abged", "abgcd", "fgbc", "afgcd", "afgecd", "abc", "abcdefg", "abcdfg"];
function digits(text: string) {
  let x = 0;
  let path = "";
  for (const char of text) {
    if (char === ".") { path += `M${x} 21h2v3h-2Z`; x += 6; continue; }
    const s = segments[Number(char)] ?? "";
    const parts: Record<string, string> = {
      a: "M3 0H13L15 2L13 3H3L1 2Z", g: "M2 10H13L15 12L13 13H2L0 11Z", d: "M1 22L3 21H13L15 22L13 24H3Z",
      f: "M0 3L2 1L3 3V10L1 12L0 11Z", b: "M13 3L14 1L16 3V11L15 12L13 10Z",
      e: "M0 12L1 11L3 13V21L2 23L0 21Z", c: "M13 13L15 11L16 12V21L14 23L13 21Z",
    };
    path += s.split("").map(k => parts[k]!.replace(/([MLH])(\d+)/g, (_, op, v) => op + (Number(v) + x))).join("");
    x += 20;
  }
  return path;
}

// ---------------------------------------------------------------------------
// 1. HARDWARE SILICON GPU DIE & TENSOR BUS CANVAS (ONLY ANIMATES WHILE scanning=true!)
// ---------------------------------------------------------------------------
function HardwareSiliconCanvas({ scanning, progress, hasResult }: {
  scanning: boolean;
  progress: number;
  hasResult: boolean;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const progressRef = useRef(progress);
  progressRef.current = progress;
  const hasResultRef = useRef(hasResult);
  hasResultRef.current = hasResult;

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    let raf = 0;
    let phase = 0;
    let last = 0;

    const renderFrame = (dt: number) => {
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const w = canvas.width;
      const h = canvas.height;
      if (scanning) phase += dt * 2.4;

      ctx.clearRect(0, 0, w, h);

      const cx = w * 0.5;
      const cy = h * 0.48;
      const pkgW = Math.min(w * 0.64, h * 0.72);
      const pkgH = pkgW * 0.76;
      const x0 = cx - pkgW * 0.5;
      const y0 = cy - pkgH * 0.5;

      // Subtle micro-PCB dot matrix
      ctx.fillStyle = "rgba(144, 201, 97, 0.08)";
      const dotStep = Math.max(14, Math.round(pkgW / 12));
      for (let gx = dotStep / 2; gx < w; gx += dotStep) {
        for (let gy = dotStep / 2; gy < h; gy += dotStep) {
          ctx.fillRect(gx, gy, 1.4, 1.4);
        }
      }

      // Circuit bus traces radiating from the silicon die to all 4 edges (HBM/GDDR6X lanes)
      const hLanes = 6;
      for (let i = 0; i < hLanes; i++) {
        const u = (i + 0.5) / hLanes;
        const ly = y0 + pkgH * (0.14 + u * 0.72);
        const jog = (i - (hLanes - 1) / 2) * 5;
        for (const dir of [-1, 1]) {
          const sx = dir < 0 ? x0 : x0 + pkgW;
          const ex = dir < 0 ? Math.max(10, x0 - pkgW * 0.34) : Math.min(w - 10, x0 + pkgW + pkgW * 0.34);
          const mx = (sx + ex) * 0.5;
          ctx.beginPath();
          ctx.moveTo(sx, ly);
          ctx.lineTo(mx, ly);
          ctx.lineTo(mx + dir * 7, ly + jog);
          ctx.lineTo(ex, ly + jog);
          ctx.strokeStyle = scanning
            ? "rgba(99, 210, 151, 0.36)"
            : hasResultRef.current
              ? "rgba(144, 201, 97, 0.24)"
              : "rgba(130, 130, 125, 0.16)";
          ctx.lineWidth = 1.3;
          ctx.stroke();

          // Pad terminal dot
          ctx.beginPath();
          ctx.arc(ex, ly + jog, 2.2, 0, Math.PI * 2);
          ctx.fillStyle = scanning ? "#90c961" : hasResultRef.current ? "rgba(144,201,97,0.5)" : "rgba(130,130,125,0.3)";
          ctx.fill();

          // Racing electric signal pulse ONLY while scanning
          if (scanning) {
            const p = (phase * 0.9 + i * 0.19 + (dir > 0 ? 0.45 : 0)) % 1;
            const px = sx + (ex - sx) * p;
            const py = p < 0.45 ? ly : ly + jog;
            ctx.beginPath();
            ctx.arc(px, py, 3, 0, Math.PI * 2);
            ctx.fillStyle = i % 3 === 0 ? "#e09bb6" : "#e5fad0";
            ctx.fill();
          }
        }
      }

      // Outer chamfered GPU substrate frame
      const ch = 10;
      ctx.beginPath();
      ctx.moveTo(x0 + ch, y0);
      ctx.lineTo(x0 + pkgW - ch, y0);
      ctx.lineTo(x0 + pkgW, y0 + ch);
      ctx.lineTo(x0 + pkgW, y0 + pkgH - ch);
      ctx.lineTo(x0 + pkgW - ch, y0 + pkgH);
      ctx.lineTo(x0 + ch, y0 + pkgH);
      ctx.lineTo(x0, y0 + pkgH - ch);
      ctx.lineTo(x0, y0 + ch);
      ctx.closePath();
      ctx.fillStyle = "#111310";
      ctx.fill();
      ctx.strokeStyle = scanning ? "#90c961" : hasResultRef.current ? "rgba(144, 201, 97, 0.65)" : "rgba(140, 138, 132, 0.35)";
      ctx.lineWidth = 1.6;
      ctx.stroke();

      // Inner Tensor Core / SM die tile grid (8 x 5 cores)
      const cols = 8;
      const rows = 5;
      const pad = Math.max(8, pkgW * 0.08);
      const innerW = pkgW - pad * 2;
      const innerH = pkgH - pad * 2;
      const gap = 4;
      const cellW = (innerW - gap * (cols - 1)) / cols;
      const cellH = (innerH - gap * (rows - 1)) / rows;
      const scanX = x0 + pad + ((Math.sin(phase * 1.15) * 0.5 + 0.5) * innerW);

      for (let r = 0; r < rows; r++) {
        for (let c = 0; c < cols; c++) {
          const tx = x0 + pad + c * (cellW + gap);
          const ty = y0 + pad + r * (cellH + gap);
          const tileCx = tx + cellW * 0.5;
          const isCenter = r >= 1 && r <= 3 && c >= 2 && c <= 5;

          if (scanning) {
            const dist = Math.abs(tileCx - scanX) / Math.max(1, innerW * 0.22);
            const wave = Math.exp(-dist * dist);
            const shimmer = 0.25 + 0.45 * (0.5 + 0.5 * Math.sin(phase * 3.1 + c * 0.7 + r * 1.1));
            const alpha = Math.min(0.95, 0.14 + wave * 0.78 + (isCenter ? shimmer * 0.25 : 0));
            ctx.fillStyle = wave > 0.62
              ? `rgba(224, 155, 182, ${alpha.toFixed(2)})`
              : `rgba(144, 201, 97, ${alpha.toFixed(2)})`;
          } else if (hasResultRef.current) {
            const lockedAlpha = isCenter ? 0.42 : 0.18;
            ctx.fillStyle = isCenter ? `rgba(144, 201, 97, ${lockedAlpha})` : `rgba(99, 210, 151, ${lockedAlpha})`;
          } else {
            ctx.fillStyle = isCenter ? "rgba(130, 130, 124, 0.16)" : "rgba(110, 110, 106, 0.09)";
          }
          ctx.fillRect(tx, ty, cellW, cellH);
          ctx.strokeStyle = scanning ? "rgba(144, 201, 97, 0.35)" : "rgba(130, 130, 126, 0.18)";
          ctx.lineWidth = 0.8;
          ctx.strokeRect(tx, ty, cellW, cellH);
        }
      }

      // Precision vertical laser sweep bar ONLY while scanning
      if (scanning) {
        const grad = ctx.createLinearGradient(scanX - 18, 0, scanX + 18, 0);
        grad.addColorStop(0, "rgba(144, 201, 97, 0)");
        grad.addColorStop(0.5, "rgba(228, 250, 208, 0.55)");
        grad.addColorStop(1, "rgba(144, 201, 97, 0)");
        ctx.fillStyle = grad;
        ctx.fillRect(scanX - 18, y0 + 2, 36, pkgH - 4);

        // Progress bar integrated along bottom edge of die
        const pct = Math.max(0.05, Math.min(1, progressRef.current / 100));
        ctx.fillStyle = "rgba(224, 155, 182, 0.9)";
        ctx.fillRect(x0 + ch, y0 + pkgH - 3, (pkgW - ch * 2) * pct, 3);
      }
    };

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.round(rect.width * dpr));
      canvas.height = Math.max(1, Math.round(rect.height * dpr));
      renderFrame(0);
    };

    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    resize();

    if (scanning) {
      const tick = (now: number) => {
        if (!document.hidden) {
          const dt = last ? Math.min(0.06, (now - last) / 1000) : 0.016;
          last = now;
          renderFrame(dt);
        }
        raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    }

    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
    };
  }, [scanning, hasResult]);

  return <canvas ref={ref} className="viz-canvas" aria-hidden="true"/>;
}

// ---------------------------------------------------------------------------
// 2. MODELS TENSOR BENCHMARK SPECTRUM CANVAS
// ---------------------------------------------------------------------------
function ModelsBenchCanvas({ active, measuredList, topTps }: {
  active: boolean;
  measuredList: MeasuredBenchmark[];
  topTps: number | null;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const listRef = useRef(measuredList);
  listRef.current = measuredList;
  const topRef = useRef(topTps);
  topRef.current = topTps;

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    let raf = 0;
    let t0 = 0;
    let last = 0;

    const draw = (dt: number) => {
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const w = canvas.width;
      const h = canvas.height;
      t0 += dt * (active ? 3.2 : 1.0);
      ctx.clearRect(0, 0, w, h);

      const bars = 16;
      const padX = Math.round(w * 0.07);
      const padY = Math.round(h * 0.14);
      const usableW = w - padX * 2;
      const usableH = h - padY * 2;
      const colW = usableW / bars;
      const maxRef = Math.max(60, topRef.current ?? 100);
      const list = listRef.current;

      ctx.strokeStyle = "rgba(144, 201, 97, 0.14)";
      ctx.lineWidth = 1;
      for (let g = 0; g <= 4; g++) {
        const y = padY + (usableH * g) / 4;
        ctx.beginPath(); ctx.moveTo(padX, y); ctx.lineTo(w - padX, y); ctx.stroke();
      }

      for (let i = 0; i < bars; i++) {
        const sample = list.length ? list[i % list.length] : null;
        const baseRatio = sample
          ? Math.min(1, sample.measured_tps / maxRef)
          : (0.24 + 0.34 * (0.5 + 0.5 * Math.sin(i * 0.65 + 0.8)));
        const pulse = active
          ? 0.22 * Math.sin(t0 * 2.4 - i * 0.55) + 0.16 * Math.cos(t0 * 3.8 + i * 0.9)
          : 0.05 * Math.sin(t0 * 1.1 + i * 0.45);
        const ratio = Math.max(0.08, Math.min(0.98, baseRatio + pulse));
        const bh = usableH * ratio;
        const x = padX + i * colW + colW * 0.16;
        const bw = Math.max(4, colW * 0.68);
        const y = padY + usableH - bh;

        const isHighlight = active ? (Math.floor(t0 * 5) % bars === i) : (sample != null && i < list.length);
        const grad = ctx.createLinearGradient(0, y, 0, padY + usableH);
        if (isHighlight) {
          grad.addColorStop(0, "rgba(224, 155, 182, 0.95)");
          grad.addColorStop(0.5, "rgba(144, 201, 97, 0.62)");
          grad.addColorStop(1, "rgba(99, 210, 151, 0.08)");
        } else {
          grad.addColorStop(0, "rgba(144, 201, 97, 0.85)");
          grad.addColorStop(0.6, "rgba(99, 210, 151, 0.32)");
          grad.addColorStop(1, "rgba(99, 210, 151, 0.05)");
        }
        ctx.fillStyle = grad;
        ctx.fillRect(x, y, bw, bh);

        ctx.fillStyle = isHighlight ? "#ffe3ee" : "#d9f4b8";
        ctx.fillRect(x, y - 3, bw, 2.5);
      }

      ctx.beginPath();
      for (let x = padX; x <= w - padX; x += 3) {
        const u = (x - padX) / Math.max(1, usableW);
        const waveY = padY + usableH * (0.45 - 0.24 * Math.sin(u * Math.PI * 3.5 - t0 * (active ? 2.8 : 0.7)) * Math.cos(u * 5 + t0 * 0.4));
        if (x === padX) ctx.moveTo(x, waveY);
        else ctx.lineTo(x, waveY);
      }
      ctx.strokeStyle = active ? "rgba(224, 155, 182, 0.85)" : "rgba(99, 210, 151, 0.42)";
      ctx.lineWidth = active ? 2 : 1.3;
      ctx.stroke();
    };

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.round(rect.width * dpr));
      canvas.height = Math.max(1, Math.round(rect.height * dpr));
      draw(0);
    };
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    resize();

    const tick = (now: number) => {
      if (!document.hidden) {
        const dt = last ? Math.min(0.06, (now - last) / 1000) : 0.016;
        last = now;
        draw(dt);
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => { cancelAnimationFrame(raf); ro.disconnect(); };
  }, [active]);

  return <canvas ref={ref} className="viz-canvas" aria-hidden="true"/>;
}

// ---------------------------------------------------------------------------
// 3. DOWNLOADS CHUNK MATRIX & BANDWIDTH OSCILLOSCOPE (ONLY ANIMATES WHILE active=true!)
// ---------------------------------------------------------------------------
function DownloadsChunkCanvas({ active, speedMbps, pct }: {
  active: boolean;
  speedMbps: number;
  pct: number;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const speedRef = useRef(speedMbps);
  speedRef.current = speedMbps;
  const pctRef = useRef(pct);
  pctRef.current = pct;

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    let raf = 0;
    let phase = 0;
    let last = 0;

    const draw = (dt: number) => {
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const w = canvas.width;
      const h = canvas.height;
      if (active) phase += dt * Math.min(4.0, 1.4 + speedRef.current / 25);
      ctx.clearRect(0, 0, w, h);

      const padX = Math.round(w * 0.07);
      const padTop = Math.round(h * 0.11);
      const usableW = w - padX * 2;

      // Top zone: 16x4 Segmented Chunk Verification Matrix (SHA-256 blocks)
      const cols = 16;
      const rows = 4;
      const totalBlocks = cols * rows;
      const gap = 4;
      const gridH = Math.round(h * 0.38);
      const bw = (usableW - gap * (cols - 1)) / cols;
      const bh = (gridH - gap * (rows - 1)) / rows;
      const filledBlocks = active ? Math.floor((Math.max(0, Math.min(100, pctRef.current)) / 100) * totalBlocks) : 0;
      const activeHead = active ? Math.min(totalBlocks - 1, filledBlocks) : -1;

      for (let r = 0; r < rows; r++) {
        for (let c = 0; c < cols; c++) {
          const idx = r * cols + c;
          const bx = padX + c * (bw + gap);
          const by = padTop + r * (bh + gap);
          if (active && idx < filledBlocks) {
            ctx.fillStyle = "rgba(144, 201, 97, 0.78)";
          } else if (active && idx >= activeHead && idx < activeHead + 3) {
            const pulse = 0.45 + 0.5 * Math.sin(phase * 6 - (idx - activeHead) * 1.2);
            ctx.fillStyle = `rgba(224, 155, 182, ${pulse.toFixed(2)})`;
          } else {
            ctx.fillStyle = "rgba(120, 120, 114, 0.11)";
          }
          ctx.fillRect(bx, by, bw, bh);
          ctx.strokeStyle = active && idx <= filledBlocks ? "rgba(144, 201, 97, 0.45)" : "rgba(120, 120, 114, 0.16)";
          ctx.lineWidth = 0.8;
          ctx.strokeRect(bx, by, bw, bh);
        }
      }

      // Bottom zone: Live Bandwidth Oscilloscope (flat clean line when idle; animated wave while downloading)
      const scopeTop = padTop + gridH + Math.round(h * 0.1);
      const scopeBottom = h - Math.round(h * 0.16);
      const scopeH = Math.max(24, scopeBottom - scopeTop);

      ctx.strokeStyle = "rgba(144, 201, 97, 0.12)";
      ctx.lineWidth = 1;
      for (let g = 0; g <= 2; g++) {
        const gy = scopeTop + (scopeH * g) / 2;
        ctx.beginPath(); ctx.moveTo(padX, gy); ctx.lineTo(w - padX, gy); ctx.stroke();
      }

      ctx.beginPath();
      const amp = active ? Math.min(0.42, 0.14 + speedRef.current / 120) : 0;
      for (let x = padX; x <= w - padX; x += 2) {
        const u = (x - padX) / Math.max(1, usableW);
        const y = active
          ? scopeTop + scopeH * (0.58 - amp * (0.6 * Math.sin(u * 14 - phase * 2.6) + 0.4 * Math.cos(u * 29 - phase * 4.1)))
          : scopeTop + scopeH * 0.65;
        if (x === padX) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = active ? "#63d297" : "rgba(130, 130, 124, 0.3)";
      ctx.lineWidth = active ? 2 : 1.2;
      ctx.stroke();

      if (active) {
        ctx.lineTo(w - padX, scopeBottom);
        ctx.lineTo(padX, scopeBottom);
        ctx.closePath();
        const fillGrad = ctx.createLinearGradient(0, scopeTop, 0, scopeBottom);
        fillGrad.addColorStop(0, "rgba(99, 210, 151, 0.28)");
        fillGrad.addColorStop(1, "rgba(99, 210, 151, 0.02)");
        ctx.fillStyle = fillGrad;
        ctx.fill();
      }
    };

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.round(rect.width * dpr));
      canvas.height = Math.max(1, Math.round(rect.height * dpr));
      draw(0);
    };
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    resize();

    if (active) {
      const tick = (now: number) => {
        if (!document.hidden) {
          const dt = last ? Math.min(0.06, (now - last) / 1000) : 0.016;
          last = now;
          draw(dt);
        }
        raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    }

    return () => { cancelAnimationFrame(raf); ro.disconnect(); };
  }, [active, pct, speedMbps]);

  return <canvas ref={ref} className="viz-canvas" aria-hidden="true"/>;
}

// ---------------------------------------------------------------------------
// 4. REAL MULTI-BRANCH MEMORY GRAPH CANVAS (EMPTY & STATIC IF ZERO INTERCONNECTIONS!)
// ---------------------------------------------------------------------------
function MemoryGraphCanvas({ graph }: { graph: GraphActivationEvent | null }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const graphRef = useRef(graph);
  graphRef.current = graph;
  const hasRealLinks = !!graph && graph.nodes.length > 0 && graph.edges.length > 0;

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    let raf = 0;
    let t0 = 0;
    let last = 0;

    const draw = (dt: number) => {
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const w = canvas.width;
      const h = canvas.height;
      ctx.clearRect(0, 0, w, h);

      // Subtle minimal coordinate grid
      ctx.strokeStyle = "rgba(144, 201, 97, 0.06)";
      ctx.lineWidth = 1;
      const step = Math.max(22, Math.round(Math.min(w, h) / 7));
      for (let x = step; x < w; x += step) {
        ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
      }
      for (let y = step; y < h; y += step) {
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
      }

      const g = graphRef.current;
      if (!g || g.nodes.length === 0 || g.edges.length === 0) {
        // Leave completely clean/empty when there are NO real memory interconnections!
        return;
      }

      t0 += dt * 0.9;

      // Build deterministic multi-branch tree/radial layout from REAL graph nodes & edges!
      // At most 32 dots stay readable here: some memories first, then the files with the most links.
      const live = g.nodes.filter(n => n.status !== "superseded");
      const code = live.filter(n => n.area);
      const nodes = [...live.filter(n => !n.area).slice(0, code.length ? 16 : 32), ...code].slice(0, 32);
      const nodeIds = new Set(nodes.map(n => n.id));
      const edges = g.edges.filter(e => e.status !== "superseded" && nodeIds.has(e.source_id) && nodeIds.has(e.target_id)).slice(0, 56);

      // Compute node degree so hub/anchor nodes anchor primary branches & leaf nodes form outer sub-branches
      const degree = new Map<number, number>();
      for (const n of nodes) degree.set(n.id, 0);
      for (const e of edges) {
        degree.set(e.source_id, (degree.get(e.source_id) ?? 0) + 1);
        degree.set(e.target_id, (degree.get(e.target_id) ?? 0) + 1);
      }

      const sorted = [...nodes].sort((a, b) => {
        const aRank = (a.activation_role === "anchor" ? 100 : 0) + (degree.get(a.id) ?? 0) * 10 + a.importance;
        const bRank = (b.activation_role === "anchor" ? 100 : 0) + (degree.get(b.id) ?? 0) * 10 + b.importance;
        return bRank - aRank;
      });

      const cx = w * 0.5;
      const cy = h * 0.48;
      const maxRx = w * 0.42;
      const maxRy = h * 0.39;
      const pos = new Map<number, { x: number; y: number; role: string; status: string; label: string; deg: number }>();

      const hubCount = Math.min(3, Math.max(1, Math.ceil(sorted.length * 0.18)));
      const midCount = Math.min(sorted.length - hubCount, Math.max(3, Math.ceil(sorted.length * 0.42)));

      sorted.forEach((n, idx) => {
        const deg = degree.get(n.id) ?? 0;
        let px: number;
        let py: number;
        if (idx === 0) {
          px = cx + Math.sin(t0 * 0.6) * 2.5;
          py = cy + Math.cos(t0 * 0.6) * 2.5;
        } else if (idx < hubCount) {
          const ang = ((idx - 1) / Math.max(1, hubCount - 1)) * Math.PI * 2 + 0.55;
          px = cx + Math.cos(ang) * maxRx * 0.34;
          py = cy + Math.sin(ang) * maxRy * 0.34;
        } else if (idx < hubCount + midCount) {
          const k = idx - hubCount;
          const ang = (k / Math.max(1, midCount)) * Math.PI * 2 + 0.2;
          const wobble = 1 + 0.04 * Math.sin(t0 * 1.1 + idx);
          px = cx + Math.cos(ang) * maxRx * 0.66 * wobble;
          py = cy + Math.sin(ang) * maxRy * 0.66 * wobble;
        } else {
          const k = idx - hubCount - midCount;
          const leafTotal = Math.max(1, sorted.length - hubCount - midCount);
          const ang = (k / leafTotal) * Math.PI * 2 + 0.48;
          const wobble = 1 + 0.05 * Math.cos(t0 * 0.9 + idx * 1.3);
          px = cx + Math.cos(ang) * maxRx * 0.94 * wobble;
          py = cy + Math.sin(ang) * maxRy * 0.94 * wobble;
        }
        pos.set(n.id, { x: px, y: py, role: n.activation_role, status: n.status, label: personalName(n), deg });
      });

      // Draw real curved graph branches + flowing memory signals
      edges.forEach((e, idx) => {
        const a = pos.get(e.source_id);
        const b = pos.get(e.target_id);
        if (!a || !b) return;
        const bend = ((idx % 2 === 0 ? 1 : -1) * 0.14);
        const mx = (a.x + b.x) * 0.5 + (b.y - a.y) * bend;
        const my = (a.y + b.y) * 0.5 - (b.x - a.x) * bend;

        const isSup = e.status === "superseded";
        const isTrav = e.traversed;
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.quadraticCurveTo(mx, my, b.x, b.y);
        ctx.strokeStyle = isSup
          ? "rgba(224, 155, 182, 0.22)"
          : isTrav
            ? "rgba(144, 201, 97, 0.62)"
            : "rgba(144, 201, 97, 0.28)";
        ctx.lineWidth = isTrav ? 1.8 : 1.1;
        ctx.stroke();

        // Bioluminescent impulse flowing along active real branches
        if (!isSup) {
          const u = (t0 * (isTrav ? 0.68 : 0.38) + idx * 0.19) % 1;
          const inv = 1 - u;
          const sx = inv * inv * a.x + 2 * inv * u * mx + u * u * b.x;
          const sy = inv * inv * a.y + 2 * inv * u * my + u * u * b.y;
          ctx.beginPath();
          ctx.arc(sx, sy, isTrav ? 2.6 : 1.8, 0, Math.PI * 2);
          ctx.fillStyle = isTrav ? "#e8fbd6" : "#90c961";
          ctx.fill();
        }
      });

      // Draw real nodes + short labels on hubs
      for (const p of pos.values()) {
        const isSup = p.status === "superseded" || p.role === "superseded";
        const isAnchor = p.role === "anchor";
        const isRet = p.role === "retrieved";
        const rad = isAnchor ? 6 : isRet ? 4.6 : Math.min(5, 2.8 + p.deg * 0.45);
        const color = isSup ? "#e09bb6" : isAnchor ? "#e3a857" : isRet ? "#63d297" : "#90c961";

        ctx.beginPath();
        ctx.arc(p.x, p.y, rad * 2.1, 0, Math.PI * 2);
        ctx.fillStyle = isSup ? "rgba(224,155,182,0.14)" : isAnchor ? "rgba(227,168,87,0.22)" : "rgba(144,201,97,0.14)";
        ctx.fill();

        ctx.beginPath();
        ctx.arc(p.x, p.y, rad, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();

        if (isAnchor || isRet || p.deg >= 2) {
          ctx.font = "10px monospace";
          ctx.fillStyle = "rgba(234, 230, 223, 0.72)";
          ctx.fillText(p.label.slice(0, 14), p.x + rad + 4, p.y + 3);
        }
      }
    };

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.round(rect.width * dpr));
      canvas.height = Math.max(1, Math.round(rect.height * dpr));
      draw(0);
    };
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    resize();

    if (hasRealLinks) {
      const tick = (now: number) => {
        if (!document.hidden) {
          const dt = last ? Math.min(0.06, (now - last) / 1000) : 0.016;
          last = now;
          draw(dt);
        }
        raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    }

    return () => { cancelAnimationFrame(raf); ro.disconnect(); };
  }, [hasRealLinks, graph?.nodes.length, graph?.edges.length]);

  return <canvas ref={ref} className="viz-canvas" aria-hidden="true"/>;
}

// ---------------------------------------------------------------------------
// 5. BENCHMARK 8-AXIS RADAR CANVAS (STRICTLY STATIC IN STANDBY, ANIMATES ONLY WHEN running=true!)
// ---------------------------------------------------------------------------
function BenchRadarLiveCanvas({ running, pillars, leaderboard }: {
  running: boolean;
  pillars: PillarMeta[];
  leaderboard: LeaderboardRow[];
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const pillarsRef = useRef(pillars);
  pillarsRef.current = pillars;
  const lbRef = useRef(leaderboard);
  lbRef.current = leaderboard;

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    let raf = 0;
    let sweep = 0;
    let last = 0;

    const fallbackAxes = ["VEL", "COD", "TOOL", "OS", "CTX", "ENT", "3D", "WEBGL"];

    const draw = (dt: number) => {
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const w = canvas.width;
      const h = canvas.height;
      if (running) sweep += dt * 2.1;
      ctx.clearRect(0, 0, w, h);

      const cx = w * 0.5;
      const cy = h * 0.47;
      const rMax = Math.min(w, h) * 0.34;
      const pList = pillarsRef.current;
      const axes = pList.length >= 3 ? pList.map(p => p.short_it) : fallbackAxes;
      const n = axes.length;

      // Concentric octagonal grid rings
      for (const frac of [0.25, 0.5, 0.75, 1.0]) {
        ctx.beginPath();
        for (let i = 0; i < n; i++) {
          const a = -Math.PI / 2 + (i * Math.PI * 2) / n;
          const x = cx + Math.cos(a) * rMax * frac;
          const y = cy + Math.sin(a) * rMax * frac;
          if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        }
        ctx.closePath();
        ctx.strokeStyle = frac === 1 ? "rgba(144,201,97,0.34)" : "rgba(130,130,124,0.16)";
        ctx.lineWidth = frac === 1 ? 1.2 : 0.9;
        ctx.stroke();
      }

      // Axis spokes + crisp labels
      ctx.font = `${Math.max(9, Math.round(rMax * 0.14))}px monospace`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      for (let i = 0; i < n; i++) {
        const a = -Math.PI / 2 + (i * Math.PI * 2) / n;
        const x2 = cx + Math.cos(a) * rMax;
        const y2 = cy + Math.sin(a) * rMax;
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.lineTo(x2, y2);
        ctx.strokeStyle = "rgba(130,130,124,0.18)";
        ctx.lineWidth = 1;
        ctx.stroke();

        const lx = cx + Math.cos(a) * (rMax * 1.22);
        const ly = cy + Math.sin(a) * (rMax * 1.22);
        ctx.fillStyle = running ? "rgba(216,238,195,0.85)" : "rgba(176,172,165,0.72)";
        ctx.fillText(axes[i]!, lx, ly);
      }

      // Live rotating radar sweep ONLY while running
      if (running) {
        const sa = -Math.PI / 2 + sweep;
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.arc(cx, cy, rMax, sa - 0.45, sa);
        ctx.closePath();
        ctx.fillStyle = "rgba(144,201,97,0.16)";
        ctx.fill();

        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.lineTo(cx + Math.cos(sa) * rMax, cy + Math.sin(sa) * rMax);
        ctx.strokeStyle = "#90c961";
        ctx.lineWidth = 1.6;
        ctx.stroke();
      }

      // Real leaderboard polygons (top 3 models)
      const rows = lbRef.current.filter(r => r.completed_tasks > 0).slice(0, 3);
      for (let mIdx = 0; mIdx < rows.length; mIdx++) {
        const row = rows[mIdx]!;
        const col = modelColor(mIdx);
        ctx.beginPath();
        for (let i = 0; i < n; i++) {
          const a = -Math.PI / 2 + (i * Math.PI * 2) / n;
          const pid = pList[i]?.id;
          const val = pid != null ? (row.pillar_scores[pid] ?? 0) : 0;
          const r = (Math.max(4, Math.min(100, val)) / 100) * rMax;
          const x = cx + Math.cos(a) * r;
          const y = cy + Math.sin(a) * r;
          if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        }
        ctx.closePath();
        ctx.fillStyle = `${col}28`;
        ctx.fill();
        ctx.strokeStyle = col;
        ctx.lineWidth = mIdx === 0 ? 2 : 1.4;
        ctx.stroke();
      }
    };

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.round(rect.width * dpr));
      canvas.height = Math.max(1, Math.round(rect.height * dpr));
      draw(0);
    };
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    resize();

    if (running) {
      const tick = (now: number) => {
        if (!document.hidden) {
          const dt = last ? Math.min(0.06, (now - last) / 1000) : 0.016;
          last = now;
          draw(dt);
        }
        raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    }

    return () => { cancelAnimationFrame(raf); ro.disconnect(); };
  }, [running, pillars, leaderboard]);

  return <canvas ref={ref} className="viz-canvas" aria-hidden="true"/>;
}

// ---------------------------------------------------------------------------
// DEDICATED RIGHT-HAND PANELS PER SECTION (NO REPETITIVE "Monitor"!)
// ---------------------------------------------------------------------------
function ChatTelemetryPanel({ chat }: { chat: LocalChatState }) {
  const active = chatWorking(chat.phase);
  const data = chat.metrics;
  const elapsed = data?.elapsedMs ?? 0;
  const seconds = elapsed / 1000;
  const stamp = seconds < 99.95 ? seconds.toFixed(1).padStart(4, "0") : seconds.toFixed(0);
  const speed = data?.decode != null ? `${data.decode.toFixed(1)} tok/s` : "—";
  const total = data?.tokens != null && data.tokens > 0 && elapsed > 0 ? `${(data.tokens * 1000 / elapsed).toFixed(1)} tok/s` : "—";
  const state = chat.phase === "loading" ? t("Loading model…") : active ? t("Generating response…") : t("Idle");
  return <SidePanel title="Telemetria" status={state} name="chat-signal">
    <div className="reading">
      <svg viewBox="0 0 62 24" role="img" aria-label={`${stamp} s`} className="led">
        <defs><pattern id="chat-led" width="1" height="1" patternUnits="userSpaceOnUse"><rect width=".52" height=".52" x=".13" y=".14" fill="currentColor"/></pattern></defs>
        <path d={digits("88.8")} fill="url(#chat-led)" opacity=".14"/>
        <path d={digits(stamp)} fill="url(#chat-led)"/>
      </svg>
      <span>s</span>
      <div><p>{t("Duration")}</p><p><i className={active ? "green" : "muted"}>●</i> {state}</p></div>
    </div>
    <dl>{[
      ["TTFT", data?.ttftMs == null ? "—" : `${(data.ttftMs / 1000).toFixed(2)} s`],
      [t("Output"), data?.tokens != null ? `${data.tokens} tok` : "—"],
      [active ? t("Live decode") : t("Last decode"), speed],
      ["END-TO-END", total],
    ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    <progress className="chat-progress" max={1} value={data?.tokens ? 1 : data?.prefillProgress ?? 0} aria-label={t("Prompt progress")}/>
    <div className="signal-key"><span><i>●</i> prefill &nbsp; {data?.prefillMs == null ? "—" : `${(data.prefillMs / 1000).toFixed(2)} s`}</span></div>
    {nativeChat && chat.runtimeStatus.loaded && !active && <div className="ctx-vram-row">
      <span>● {t("Loaded in VRAM")}</span>
      <button type="button" onClick={() => void chat.unloadModel()}><Power/>{t("Unload VRAM")}</button>
    </div>}
    <div className="scope-label">{t("Signal")} / {t("Chat")}</div>
    <div className="scope"><Scope page="chat" playing={active} signal={{ active, phase: chat.phase, metrics: chat.metrics, trace: chat.liveTrace }}/></div>
  </SidePanel>;
}

// ---------------------------------------------------------------------------
// 5b. STUDIO 3D PIPELINE DAG CANVAS (STATIC IN STANDBY, ANIMATES ONLY WHEN running=true!)
// ---------------------------------------------------------------------------
function Studio3DPipelineCanvas({ running, stepIndex, totalSteps, steps, engine }: {
  running: boolean;
  stepIndex: number;
  totalSteps: number;
  steps: Studio3DStepSummary[];
  engine: "blender" | "solidcraft" | "mapanything" | "hunyuan3d";
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const stepsRef = useRef(steps);
  stepsRef.current = steps;

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    let raf = 0;
    let phase = 0;
    let last = 0;

    const draw = (dt: number) => {
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const w = canvas.width;
      const h = canvas.height;
      if (running) phase += dt * 2.2;

      ctx.clearRect(0, 0, w, h);

      // Subtle architectural blueprint grid
      ctx.strokeStyle = "rgba(166, 209, 124, 0.06)";
      ctx.lineWidth = 1;
      for (let x = 24; x < w; x += 24) {
        ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
      }
      for (let y = 24; y < h; y += 24) {
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
      }

      const nodes = engine === "solidcraft"
        ? (totalSteps <= 2 ? ["CAD", "STEP/STL"] : ["CAD", "FEAT", "PBR", "CYCLES"])
        : engine === "mapanything"
          ? ["MAP", "CAM", "CYCLES"]
          : engine === "hunyuan3d"
            ? ["SHAPE", "PAINT", "PBR", "CYCLES"]
            : ["BLOCK", "SCULPT", "PBR", "CYCLES"];
      const count = Math.max(2, totalSteps);
      const padX = w * 0.12;
      const spanX = w - padX * 2;
      const cy = h * 0.48;

      // Connecting bus line
      ctx.beginPath();
      ctx.moveTo(padX, cy);
      ctx.lineTo(w - padX, cy);
      ctx.strokeStyle = "rgba(152, 147, 143, 0.28)";
      ctx.lineWidth = 2;
      ctx.stroke();

      // Active pulse traveling along pipeline bus ONLY when running
      if (running) {
        const pulseU = (phase * 0.35) % 1;
        const px = padX + spanX * pulseU;
        const grad = ctx.createLinearGradient(px - 28, cy, px + 14, cy);
        grad.addColorStop(0, "rgba(166, 209, 124, 0)");
        grad.addColorStop(1, "rgba(166, 209, 124, 0.9)");
        ctx.beginPath();
        ctx.moveTo(Math.max(padX, px - 28), cy);
        ctx.lineTo(Math.min(w - padX, px + 10), cy);
        ctx.strokeStyle = grad;
        ctx.lineWidth = 3;
        ctx.stroke();
      }

      for (let i = 0; i < count; i++) {
        const nx = padX + (spanX * i) / Math.max(1, count - 1);
        const st = stepsRef.current[i]?.status ?? (i + 1 < stepIndex ? "done" : i + 1 === stepIndex && running ? "running" : "pending");
        const color = st === "done"
          ? "#a6d17c"
          : st === "running"
            ? "#c9a05f"
            : st === "failed"
              ? "#e09bb6"
              : "#4b4946";

        if (st === "running" && running) {
          const halo = 14 + Math.sin(phase * 3.5) * 3;
          ctx.beginPath();
          ctx.arc(nx, cy, halo, 0, Math.PI * 2);
          ctx.strokeStyle = "rgba(201, 160, 95, 0.42)";
          ctx.lineWidth = 1.5;
          ctx.stroke();
        }

        ctx.beginPath();
        ctx.arc(nx, cy, 9, 0, Math.PI * 2);
        ctx.fillStyle = "#101211";
        ctx.fill();
        ctx.strokeStyle = color;
        ctx.lineWidth = 2;
        ctx.stroke();

        ctx.beginPath();
        ctx.arc(nx, cy, 3.2, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();

        ctx.fillStyle = st === "pending" ? "#817d7b" : "#ebe8e3";
        ctx.font = "600 9px Consolas, monospace";
        ctx.textAlign = "center";
        ctx.fillText(nodes[i] ?? `S${i + 1}`, nx, cy + 24);
      }
    };

    const syncSize = () => {
      const rect = canvas.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        canvas.width = Math.round(rect.width * dpr);
        canvas.height = Math.round(rect.height * dpr);
        const ctx = canvas.getContext("2d");
        if (ctx) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        // Normalize logical coordinates back to CSS px on draw
        canvas.width = Math.round(rect.width);
        canvas.height = Math.round(rect.height);
      }
      draw(0);
    };

    syncSize();
    const ro = new ResizeObserver(syncSize);
    ro.observe(canvas);

    if (running) {
      const loop = (now: number) => {
        const dt = last ? Math.min(0.08, (now - last) / 1000) : 0.016;
        last = now;
        draw(dt);
        raf = window.requestAnimationFrame(loop);
      };
      raf = window.requestAnimationFrame(loop);
    }

    return () => {
      ro.disconnect();
      if (raf) window.cancelAnimationFrame(raf);
    };
  }, [running, stepIndex, totalSteps, engine]);

  return <canvas ref={ref} className="viz-canvas" aria-hidden="true" />;
}

export function RightPanel({ workspace, chat, activity }: {
  workspace: Workspace;
  chat: LocalChatState;
  activity: PanelActivityState;
}) {
  if (workspace.page === "chat") {
    return <ChatTelemetryPanel chat={chat}/>;
  }

  if (workspace.page === "hardware") {
    const hw = activity.hardware;
    const top = hw.result?.recommendations[0];
    const statusText = hw.scanning
      ? `Scansione ${Math.round(hw.progress)}%`
      : hw.result
        ? `${hw.result.recommendations.length} modelli ottimali`
        : "Standby";
    return <SidePanel title="Silicon Scan" status={statusText} name="viz-panel">
      <div className="viz-stage">
        <HardwareSiliconCanvas scanning={hw.scanning} progress={hw.progress} hasResult={!!hw.result}/>
        <div className={`viz-badge${hw.scanning ? " active" : ""}`}>
          <ScanLine aria-hidden="true"/> {hw.scanning ? `SCANSIONE TENSOR CORE · ${Math.round(hw.progress)}%` : hw.result ? "PROFILO GPU ACQUISITO" : "IN ATTESA DI SCANSIONE"}
        </div>
      </div>
      <dl>{[
        ["GPU", hw.result?.gpu_name ?? "Premi Avvia scansione"],
        ["Engine Top", top?.best_engine ?? "—"],
        ["Modello #1", top?.name ?? "—"],
        ["Quant #1", top ? `${top.best_quant} (${top.quality_pct.toFixed(1)}%)` : "—"],
        ["Velocità #1", top ? (top.measured ? `${top.tokens_per_sec.toFixed(1)} tok/s reali` : top.installed ? "Da misurare" : `~${top.tokens_per_sec.toFixed(1)} tok/s`) : "—"],
      ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd title={value}>{value}</dd></div>)}</dl>
      {hw.scanning && <progress className="chat-progress" max={100} value={hw.progress}/>}
    </SidePanel>;
  }

  if (workspace.page === "models") {
    const m = activity.models;
    const isTuning = !!m.tuningId;
    const active = !!m.benchmarkingId || isTuning;
    const tunePct = isTuning && m.tuningTotal > 0 ? Math.round((m.tuningStep / m.tuningTotal) * 100) : 0;
    const statusText = isTuning
      ? `Auto-Tune ${m.tuningStep}/${m.tuningTotal}`
      : m.benchmarkingId
        ? "Benchmark live…"
        : m.tunedCount > 0
          ? `${m.tunedCount} ottimizzati`
          : m.measuredCount > 0
            ? `${m.measuredCount} misurati`
            : "Catalogo";
    return <SidePanel title="Tensor Bench" status={statusText} name="viz-panel">
      <div className="viz-stage">
        <ModelsBenchCanvas active={active} measuredList={m.measuredList} topTps={m.topMeasuredTps}/>
        <div className={`viz-badge${active ? " active" : ""}`}>
          <Cpu aria-hidden="true"/> {isTuning
            ? `AUTO-TUNE ${m.tuningStep}/${m.tuningTotal} · ${m.tuningName}`
            : m.benchmarkingId
              ? `MISURAZIONE: ${m.benchmarkingName}`
              : m.topMeasuredTps
                ? `RECORD REALE · ${m.topMeasuredTps.toFixed(1)} TOK/S`
                : "SPETTRO QUANTIZZAZIONE"}
        </div>
      </div>
      <dl>{[
        ["Installati", `${m.installedCount} modelli`],
        ["Auto-Tune", isTuning ? (m.tuningLabel ?? `Prova ${m.tuningStep}/${m.tuningTotal}`) : `${m.tunedCount} / ${m.installedCount} ottimizzati`],
        ["Misurati reali", `${m.measuredCount} / ${m.installedCount}`],
        ["Record reale", m.tuningBestTps && isTuning ? `${m.tuningBestTps.toFixed(1)} tok/s (live)` : m.topMeasuredTps ? `${m.topMeasuredTps.toFixed(1)} tok/s` : "Non misurato"],
        ["Ultimo TTFT", m.lastResult?.ttft_ms != null ? `${Math.round(m.lastResult.ttft_ms)} ms` : "—"],
      ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd title={value}>{value}</dd></div>)}</dl>
      {isTuning && m.tuningTotal > 0 && <progress className="chat-progress" max={100} value={Math.max(6, tunePct)}/>}
    </SidePanel>;
  }

  if (workspace.page === "downloads") {
    const dl = activity.downloads;
    const active = dl.activeCount > 0;
    const statusText = active ? `${dl.totalSpeedMbps.toFixed(1)} MB/s` : "In attesa";
    return <SidePanel title="Flusso Dati" status={statusText} name="viz-panel">
      <div className="viz-stage">
        <DownloadsChunkCanvas active={active} speedMbps={dl.totalSpeedMbps} pct={dl.overallPct}/>
        <div className={`viz-badge${active ? " active" : ""}`}>
          <Download aria-hidden="true"/> {active ? `TRASFERIMENTO ${dl.overallPct.toFixed(0)}% · ${dl.totalSpeedMbps.toFixed(1)} MB/S` : "IN ATTESA DI DOWNLOAD"}
        </div>
      </div>
      <dl>{[
        ["Velocità", active ? `${dl.totalSpeedMbps.toFixed(1)} MB/s` : "0.0 MB/s"],
        ["In coda", `${dl.activeCount} attivi`],
        ["Completati", `${dl.completedCount} file`],
        ["File attivo", dl.activeName ?? "—"],
        ["Disk-Safety", "Riserva 15 GiB"],
      ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd title={value}>{value}</dd></div>)}</dl>
      {active && <progress className="chat-progress" max={100} value={dl.overallPct}/>}
    </SidePanel>;
  }

  if (workspace.page === "brain") {
    const graph = chat.liveGraphEvent;
    const edges = (graph && graphEventToAtlas(graph)?.atlas.edges.length) ?? 0; // counted as on the Graph page
    const hasLinks = edges > 0;
    const project = chat.rememberedProjects?.find(p => p.scope_id === graph?.session_id);
    return <SidePanel title="Sinapsi" status={hasLinks ? "Attiva" : "In attesa"} name="viz-panel">
      <div className="viz-stage">
        <MemoryGraphCanvas graph={graph}/>
        <div className={`viz-badge${hasLinks ? " active" : ""}`}>
          <Network aria-hidden="true"/> {hasLinks ? `${edges} COLLEGAMENTI` : "ANCORA NESSUN COLLEGAMENTO"}
        </div>
      </div>
      <dl>{[
        ["Progetto", projectName(chat.graphProjectKey) || "Chat senza progetto"],
        ["Cose ricordate", String(project?.remembered_count ?? 0)],
        ["Collegamenti", String(edges)],
        ["Ultimo aggiornamento", project ? new Date(project.updated_at * 1000).toLocaleString("it-IT", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—"],
      ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd title={value}>{value}</dd></div>)}</dl>
    </SidePanel>;
  }

  if (workspace.page === "studio3d") {
    const s = activity.studio3d;
    const statusText = s.running
      ? `STEP ${Math.max(1, s.stepIndex)}/${s.totalSteps}`
      : s.triangles > 0
        ? `${s.triangles.toLocaleString()} tri`
        : "Standby";
    const pct = s.totalSteps > 0 ? Math.min(100, (s.stepIndex / s.totalSteps) * 100) : 0;
    const vramText = s.vramTotalMb && s.vramTotalMb > 0 && s.vramUsedMb != null
      ? `${(s.vramUsedMb / 1024).toFixed(1)} / ${(s.vramTotalMb / 1024).toFixed(0)} GiB`
      : "—";
    const bridgeText = s.mcpConnected
      ? "MCP Live (:9876)"
      : s.blenderVersion
        ? `Blender ${s.blenderVersion} (Headless)`
        : "Non rilevato";
    const cadText = s.solidcraftAvailable
      ? `SolidCraft ✓ (0 VRAM)${s.hasStep || s.hasStl ? " · STEP/STL" : ""}`
      : "Non installato (fallback Box)";
    const neuralText = [
      s.mapanythingAvailable ? "MapAnything ✓" : "MapAnything —",
      s.hunyuanAvailable ? "Hunyuan3D ✓" : "Hunyuan3D —",
    ].join(" · ");
    const engineLabel = s.engine === "solidcraft"
      ? (s.totalSteps > 2 ? "SolidCraft → Blender" : "SolidCraft B-Rep (0 VRAM)")
      : s.engine === "mapanything"
        ? `MapAnything → Blender${s.hasPoses ? " (Cam ✓)" : ""}`
        : s.engine === "hunyuan3d"
          ? "Hunyuan3D 2-Stage → Blender"
          : "Blender 5.3";
    const rigText = s.boneCount > 0
      ? `${s.boneCount} ossa · ${s.animationCount} clip${s.hasFbx ? " · FBX ✓" : ""}`
      : s.unirigAvailable
        ? "UniRig CUDA pronto"
        : "Blender Auto-Rig pronto";
    const criticText = s.criticPasses > 0
      ? `Pass ${s.criticPasses}/2${s.criticScore != null ? ` · ${s.criticScore}/10` : ""}`
      : "Max 2 passaggi";
    return <SidePanel title="Regia 3D" status={statusText} name="viz-panel">
      <div className="viz-stage">
        <Studio3DPipelineCanvas running={s.running} stepIndex={s.stepIndex} totalSteps={s.totalSteps} steps={s.steps} engine={s.engine}/>
        <div className={`viz-badge${s.running ? " active" : ""}`}>
          <Box aria-hidden="true"/> {s.running
            ? s.phase.toUpperCase()
            : s.triangles > 0
              ? `SCENA PRONTA · ${s.triangles.toLocaleString()} TRI`
              : "PIPELINE 3D IN ATTESA"}
        </div>
      </div>
      <dl>{[
        ["Motore 3D", engineLabel],
        ["CAD B-Rep", cadText],
        ["Pack Neurali", neuralText],
        ["Auto-Rig / Ossa", rigText],
        ["Bridge Blender", bridgeText],
        ["GPU Lease", s.gpuLease],
        ["VRAM reale", vramText],
        ["Vision Critic", criticText],
        ["Memoria", s.memoryConnected ? "Collegata ✓" : "In attesa"],
        ["Triangoli reali", s.triangles > 0 ? s.triangles.toLocaleString() : "—"],
        ...(s.cadVolumeCm3 != null ? [["Volume CAD", `${s.cadVolumeCm3.toFixed(1)} cm³`]] : []),
        ["Render engine", s.renderDevice ?? "Cycles AgX"],
      ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd title={value}>{value}</dd></div>)}</dl>
      {s.running && <progress className="chat-progress" max={100} value={Math.max(10, pct)}/>}
    </SidePanel>;
  }

  if (workspace.page === "benchmarks") {
    const b = activity.bench;
    const statusText = b.running
      ? `LIVE · ${Math.round(b.pct)}%`
      : b.topScore != null
        ? `Top ${b.topScore.toFixed(1)}%`
        : "Standby";
    const blOk = b.tools?.blender.available;
    const thOk = b.tools?.threejs.available;
    return <SidePanel title="Benchmark Radar" status={statusText} name="viz-panel">
      <div className="viz-stage">
        <BenchRadarLiveCanvas running={b.running} pillars={b.pillars} leaderboard={b.leaderboard}/>
        <div className={`viz-badge${b.running ? " active" : ""}`}>
          <Award aria-hidden="true"/> {b.running
            ? `IN CORSO · ${b.completed}/${b.total}`
            : b.topModel
              ? `#1 ${b.topModel.slice(0, 22)} · ${b.topScore?.toFixed(1)}%`
              : "SUITE 8 PILASTRI IN ATTESA"}
        </div>
      </div>
      <dl>{[
        ["Modello attivo", b.running ? (b.activeModel ?? "—") : (b.topModel ?? "Nessuna sessione")],
        ["Task / Stato", b.running ? (b.activeTask ?? "In esecuzione…") : b.total > 0 ? `${b.completed}/${b.total} completati` : "Pronto"],
        ["Record score", b.topScore != null ? `${b.topScore.toFixed(1)}%` : "—"],
        ["Velocità #1", b.topTps != null ? `${b.topTps.toFixed(1)} tok/s` : "—"],
        ["Motori 3D", `${blOk ? "Blender ✓" : "Blender ✗"} · ${thOk ? "Three.js ✓" : "Three.js ✗"}`],
      ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd title={value}>{value}</dd></div>)}</dl>
      {b.running && <progress className="chat-progress" max={100} value={b.pct}/>}
    </SidePanel>;
  }

  const pageTitleMap: Record<string, string> = {
    settings: "Sistema",
    logs: "Registro",
    images: "Studio Immagini",
    videos: "Studio Video",
    clone: "Analisi Web",
  };
  const labels = sections();
  const title = pageTitleMap[workspace.page] ?? labels[workspace.page];
  return <SidePanel title={title} status={workspace.playing ? t("Playing") : t("Paused")} name="viz-panel">
    <div className="viz-stage">
      <div className="scope viz-scope-fill"><Scope page={workspace.page} playing={workspace.playing}/></div>
      <div className="viz-badge">
        <Activity aria-hidden="true"/> {labels[workspace.page].toUpperCase()}
      </div>
    </div>
    <dl>{[
      ["Sezione", labels[workspace.page]],
      ["Runtime", nativeChat ? (chat.runtimeStatus.loaded ? (chat.runtimeStatus.model ?? "Attivo") : "VRAM libera") : "Preview"],
      ["Memoria", "Automatica"],
    ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
  </SidePanel>;
}
