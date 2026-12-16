import { useEffect, useRef } from "react";
import type { ChatMetrics, LiveTokenTrace } from "../lib/chat";

const { abs, sin, cos, exp, floor, round, PI } = Math;
const green = "#a5ce7e", pink = "#d99ab3", white = "#eae6df";
const rows = 36;
const frac = (v: number) => v - floor(v);
const hash = (seed: number) => frac(43758.54 * sin(seed * 83.14 + 17));
const pulse = (x: number) => exp(-x * x);
type Dot = (x: number, y: number, intensity: number, ink?: string) => void;
type Scene = (dot: Dot, width: number, seconds: number) => void;

export interface ChatScopeSignal {
  active: boolean;
  phase: string | null;
  metrics: ChatMetrics | null;
  trace: LiveTokenTrace;
}

interface TokenSample {
  y: number;
  energy: number;
  pink: boolean;
  spike: boolean;
}

const scenes: Record<string, Scene> = {
  chat(dot, w, t) {
    for (let x = 0; x <= w; x++) {
      const u = x / w + t / 16;
      const y = 18 + 2.2 * sin(u * 5) + 0.8 * cos(u * 13);
      dot(x, y, 0.45);
    }
  },

  images(dot, w, t) {
    const cx = w / 2;
    for (let i = -35; i <= 35; i++) {
      const left = 2 + abs(i + 8);
      const right = 7 + abs(i - 10);
      const ridge = left < right - 3 ? left : right;
      for (let y = ridge; y < 35; y++) {
        const dither = ((i + y) & 1 ? 3 : -3) + 7 * hash(i * 73 + y);
        const snow = 25 + sin(t + i * 0.2) * 2 + dither;
        const light = pulse((i + y - 70 * frac(t / 7 + 0.35) + 12) / 6);
        if (y < snow) dot(cx + i, y, y === ridge ? 1 : 0.72 - 0.015 * y + light * 0.46);
      }
    }
  },

  videos(dot, w, t) {
    const cursor = w * frac(t / 13 + 0.32);
    for (let x = 0; x <= w; x++) {
      const p = x + t * 5;
      if (frac(p / 7) < 0.57) {
        dot(x, 1, 0.44);
        dot(x, 35, 0.44);
      }
      const envelope = 0.5 + 0.5 * sin(0.25 * p + 0.4 * sin(t));
      const height = 1.5 + (5 + 7 * envelope) * abs(cos(p * 0.6) * sin(p * 0.31));
      const pass = pulse((x - cursor) / 1.4);
      for (let j = -15; j <= 15; j++) {
        const weight = Math.max(0, Math.min(1, height + 0.5 - abs(j)));
        dot(x, j + 18, weight * (x < cursor ? 0.94 : 0.5) + pass * 0.9, pass > 0.3 ? white : green);
      }
    }
  },

  clone(dot, w, t) {
    for (let x = 1; x < w / 2; x++) {
      const u = x * 2 / w;
      const scan = pulse((u - frac(t / 5 + 0.4)) / 0.09);
      for (let k = -6; k <= 6; k++) {
        const y = 18 + k * (1.55 + 0.65 * cos(u * 10 + t)) + 5.2 * sin(u * 8 + k * 0.12 - t);
        dot(w / 2 - x, y, 0.63 + 0.34 * scan);
        dot(w / 2 + x, y, 0.45 + 0.5 * scan, scan > 0.6 ? white : green);
      }
    }
    for (let y = 0; y <= rows; y++) dot(w / 2, y, 0.67, pink);
  },

  hardware(dot, w, t) {
    const c = w / 2;
    for (let i = -10; i <= 10; i++) {
      for (let j = -10; j <= 10; j++) {
        const r = Math.max(abs(i), abs(j));
        if (r === 10 || (r <= 7 && (i + 1) % 4 && (j + 1) % 4))
          dot(c + i, 18 + j, r === 10 ? 0.76 : 0.32 + 0.62 * pulse((i + j - sin(t) * 11) / 4));
      }
    }
    for (const sign of [-1, 1]) {
      for (let i = -4; i <= 4; i++) {
        const flow = (w / 2 - 11) * frac(t / 2.8 + hash(i));
        for (let p = 0; p < w / 2 - 11; p++) {
          const y = i * 2 + Math.sign(i) * Math.max(0, Math.min(abs(i) * 2, p + abs(i) - 12));
          const power = pulse((p - flow) / 3);
          dot(c + sign * (p + 12), 18 + y, 0.36 + 0.65 * power, power > 0.9 ? white : green);
        }
        for (let y = 12; y <= 16; y++) dot(c + i * 2, 18 + sign * y, 0.36);
      }
    }
  },

  models(dot, w, t) {
    for (let layer = 0; layer < 9; layer++) {
      const light = pulse((layer - 10 * frac(t / 7 + 0.25) + 1) / 1.2);
      const cx = w / 2 + (layer - 4) * 5;
      const cy = 18 - (layer - 4) * 1.45;
      for (let i = -9; i <= 9; i++) {
        for (let j = -9; j <= 9; j++) {
          const edge = abs(j) === 9 || abs(i) === 9;
          if (edge || (light > 0.1 && !(i % 2 || j % 2))) {
            dot(cx + i, cy + j + i * 0.29, (edge ? 0.47 : 0) + light * 0.48,
              layer % 4 === 3 ? pink : green);
          }
        }
      }
    }
  },

  benchmarks(dot, w, t) {
    const theta = 1.6 + 0.9 * sin(t * 0.72) + 0.11 * sin(t * 4);
    for (let x = -31; x <= 31; x++) {
      for (let y = 0; y <= 31; y++) {
        const r = Math.hypot(x, y);
        const angle = Math.atan2(y, x);
        const arc = r >= 26 && r < 31 && frac(angle * 24 / PI + 0.3) < 0.58;
        const needle = pulse((angle - theta) * r / 0.96);
        if (arc) dot(w / 2 + x, 34 - y, 0.82, angle < 0.48 ? pink : green);
        else if (r < 24) dot(w / 2 + x, 34 - y, needle + 0.3 * pulse((angle - theta) / 0.25), needle > 0.6 ? white : green);
      }
    }
  },

  arena(dot, w, t) {
    for (const side of [-1, 1]) {
      for (let line = -8; line <= 8; line++) {
        for (let x = 0; x <= w / 2; x++) {
          const u = 2 * x / w;
          const y = (line * 1.4 + 5 * sin(u * 9 + line * 0.3 + t * 1.4)) * Math.sqrt(u);
          const power = pulse((u - 1 + frac(t / 3 + 0.5)) / 0.12);
          dot(w / 2 + side * x, 18 + y, 0.46 + power * 0.54, x < 3 ? white : side < 0 ? green : pink);
        }
      }
    }
  },

  downloads(dot, w, t) {
    for (let x = 0; x <= w; x += 2) {
      const size = 8 + hash(x * 31) * 16;
      const head = frac(t / (2 + 3 * hash(x)) + hash(3 * x + 7)) * (rows + size);
      for (let y = 0; y <= rows; y++) {
        const d = head - y;
        if (d >= 0 && d < size) dot(x, y, (1 - d / size) ** 2, d < 1 ? white : green);
      }
    }
  },

  brain(dot, w, t) {
    for (let k = 0; k < 18; k++) {
      let y = 18;
      for (let layer = 0; layer < 6; layer++) {
        const next = layer === 5 ? 18 : 3 + 30 * hash(layer * 6 + (k * (layer + 1)) % 7);
        const pitch = (w - 4) / 6;
        for (let x = 0; x <= pitch; x++) {
          const u = x / pitch, p = layer + u;
          const flow = pulse((p - frac(t / 5 + hash(k)) * 6) / 0.23);
          dot(2 + p * pitch, y + u * (next - y), x === 0 ? 1 : 0.18 + flow * 0.82, x === 0 ? white : green);
        }
        y = next;
      }
    }
  },

  logs(dot, w, t) {
    const pos = t * 0.8;
    for (let i = 0; i < 10; i++) {
      const row = i + floor(pos);
      const y = (i - frac(pos)) * 4;
      for (let x = 0; x < w; x++) {
        const visible = x < 4 || (x > 6 && x < (0.32 + 0.68 * hash(row)) * w && hash(floor(x / 3) + row * 73) > 0.25);
        if (visible) {
          const alpha = x < 4 ? 0.86 : (0.36 + 0.5 * hash(row + floor(x / 4))) * (0.3 + y / 50);
          dot(x, y, alpha, x < 4 && row % 3 === 0 ? pink : green);
          dot(x, y + 1, alpha * 0.6);
        }
      }
    }
  },

  settings(dot, w, t) {
    for (let j = 0; j < 5; j++) {
      const y = j * 8 + 2;
      const marker = round(w * (0.5 + 0.34 * sin(t * 0.64 + j * 2.3) + 0.08 * cos(j + t)));
      for (let i = 0; i <= w; i++) {
        if (abs(i - marker) <= 2) {
          for (let dy = -2; dy <= 2; dy++) dot(i, y + dy, 0.94, j === 1 ? pink : white);
        } else {
          dot(i, y, i <= marker ? 0.9 : 0.3);
          if (!(i % 5)) dot(i, y - 1, 0.4);
        }
      }
    }
  },
};

function drawTokenDrivenChat(dot: Dot, w: number, elapsed: number, samples: TokenSample[], signal: ChatScopeSignal) {
  const prefill = signal.metrics?.prefillProgress ?? 0;
  const loading = signal.phase === "loading" || signal.phase === "starting" || signal.phase === "preparing";

  if (!samples.length) {
    // Baseline poised flat-line with subtle prefill sweep when loading/prefilling.
    const cursor = loading ? w * frac(elapsed * 0.55) : prefill > 0 ? w * prefill : -10;
    for (let x = 0; x <= w; x++) {
      const sweep = cursor >= 0 ? pulse((x - cursor) / 3.5) : 0;
      const y = 24 - sweep * (loading ? 7 : 11);
      dot(x, y, 0.32 + sweep * 0.68, sweep > 0.55 ? white : loading ? pink : green);
      if (sweep > 0.2 && x % 2 === 0) {
        for (let j = 28; j > y + 1; j -= 2) dot(x, j, 0.14 * sweep, green);
      }
    }
    return;
  }

  // Non-linear organic waveform built directly from streamed token entropy, probability & cadence.
  const count = samples.length;
  const age = signal.active ? Math.min(1, (performance.now() - signal.trace.lastAt) / 600) : 1;
  for (let x = 0; x <= w; x++) {
    const idx = Math.floor((x / Math.max(1, w)) * (count - 1));
    const nextIdx = Math.min(count - 1, idx + 1);
    const blend = (x / Math.max(1, w)) * (count - 1) - idx;
    const a = samples[idx]!;
    const b = samples[nextIdx]!;
    const y = a.y + (b.y - a.y) * blend;
    const energy = a.energy + (b.energy - a.energy) * blend;
    const isHead = x >= w - 3 && signal.active && age < 0.7;
    const ink = isHead ? white : a.pink ? pink : a.spike ? white : green;
    dot(x, y, Math.min(1, 0.65 + energy * 0.35), ink);
    if (a.spike && y > 3) dot(x, y - 1, 0.72, ink);
    if (x % 2 === 0) {
      for (let j = rows; j > y + 1; j -= 2) {
        dot(x, j, (0.1 + 0.25 * energy) * exp((y - j) / 7), a.pink ? pink : green);
      }
    }
  }
}

function draw(canvas: HTMLCanvasElement, page: string, elapsed: number, samples: TokenSample[], signal?: ChatScopeSignal) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const { width, height } = canvas;
  const cols = Math.max(64, Math.min(156, 2 * round((rows * width) / height / 2)));
  const dx = width / (cols + 1), dy = height / (rows + 1);
  const pitch = Math.min(dx, dy);
  const size = Math.max(Math.min(pitch * 0.6, 1.5), round(0.44 * pitch));
  const reveal = page === "chat" ? 2 : elapsed * 2.3;
  let inkInUse = "";
  const dot: Dot = (x, y, level, ink = green) => {
    if (level < 0.035 || x < 0 || x > cols || y < 0 || y > rows) return;
    if (reveal < 1.25) level *= Math.min(1, (reveal - x / cols) * 4);
    if (level < 0.035) return;
    if (inkInUse !== ink) {
      ctx.fillStyle = ink;
      inkInUse = ink;
    }
    ctx.globalAlpha = Math.min(1, level);
    ctx.fillRect(round((round(x) + 0.5) * dx - size / 2), round((round(y) + 0.5) * dy - size / 2), size, size);
  };
  ctx.clearRect(0, 0, width, height);
  for (let x = 0; x <= cols; x += 2)
    for (let y = 0; y <= rows; y += 2) dot(x, y, 0.09, white);

  if (page === "chat" && signal) {
    drawTokenDrivenChat(dot, cols, elapsed, samples, signal);
    return;
  }
  const scene = scenes[page];
  if (scene) scene(dot, cols, elapsed);
}

export function Scope({ page, playing, signal }: { page: string; playing: boolean; signal?: ChatScopeSignal }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const clock = useRef({ page, elapsed: page === "chat" ? .6 : 0 });
  const samplesRef = useRef<TokenSample[]>([]);
  const lastSeqRef = useRef(-1);
  const lastEventCountRef = useRef(0);
  const signalRef = useRef(signal);
  signalRef.current = signal;

  useEffect(() => {
    if (!signal) return;
    if (signal.trace.seq !== lastSeqRef.current) {
      lastSeqRef.current = signal.trace.seq;
      lastEventCountRef.current = 0;
      samplesRef.current = [];
    }
    const events = signal.trace.events;
    if (events.length > lastEventCountRef.current) {
      const decodeNorm = Math.min(1, (signal.metrics?.decode ?? 40) / 140);
      for (let i = lastEventCountRef.current; i < events.length; i++) {
        const tok = events[i]!;
        const surprise = 1 - tok.prob;
        const hashKick = (hash(tok.id * 0.013 + i) - 0.5) * 4.8;
        const punctBoost = /[\n.!?;:{}()[\]]/.test(tok.text) ? -4.5 : 0;
        const amplitude = 4 + surprise * 13 + tok.entropy * 9 + decodeNorm * 5;
        const prevY = samplesRef.current.at(-1)?.y ?? 20;
        const targetY = Math.max(3, Math.min(31, 25 - amplitude + hashKick + punctBoost));
        const y = prevY * 0.28 + targetY * 0.72;
        samplesRef.current.push({
          y,
          energy: Math.min(1, 0.35 + tok.entropy * 0.5 + surprise * 0.35),
          pink: tok.reasoning || tok.entropy > 0.58,
          spike: surprise > 0.62 || tok.entropy > 0.68,
        });
      }
      if (samplesRef.current.length > 140) {
        samplesRef.current = samplesRef.current.slice(-140);
      }
      lastEventCountRef.current = events.length;
    }
  }, [signal, signal?.trace.seq, signal?.trace.events.length]);

  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    if (clock.current.page !== page) clock.current = { page, elapsed: page === "chat" ? .6 : 0 };
    if (page !== "chat" && !playing) clock.current.elapsed = Math.max(.6, clock.current.elapsed);

    let visible = false, dirty = true, frame = 0, last = 0;
    const tick = (now: number) => {
      if (dirty || !last || now - last >= 1000 / 30 - 1) {
        if (playing && last) clock.current.elapsed += Math.min(0.1, (now - last) / 1000);
        last = now;
        draw(el, page, clock.current.elapsed, samplesRef.current, signalRef.current);
        dirty = false;
      }
      if (playing) frame = requestAnimationFrame(tick);
    };
    function sync() {
      cancelAnimationFrame(frame);
      last = 0;
      if (!document.hidden && visible && (playing || dirty)) frame = requestAnimationFrame(tick);
    }
    const size = new ResizeObserver(([entry]) => {
      if (!entry) return;
      const scale = Math.min(window.devicePixelRatio || 1, 2);
      el.width = Math.max(1, round(entry.contentRect.width * scale));
      el.height = Math.max(1, round(entry.contentRect.height * scale));
      dirty = true;
      sync();
    });
    const view = new IntersectionObserver(([entry]) => {
      visible = !!entry?.isIntersecting;
      sync();
    });
    size.observe(el);
    view.observe(el);
    document.addEventListener("visibilitychange", sync);
    return () => {
      cancelAnimationFrame(frame);
      size.disconnect();
      view.disconnect();
      document.removeEventListener("visibilitychange", sync);
    };
  }, [page, playing, signal?.trace.events.length, signal?.metrics?.prefillProgress, signal?.phase]);

  return <canvas aria-hidden="true" ref={canvas} style={{ display: "block", width: "100%", height: "100%" }} />;
}
