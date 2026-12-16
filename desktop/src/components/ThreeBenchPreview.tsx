/** Live Interactive 60 FPS Three.js WebGL Viewport for Benchmark Gallery.
 *
 * Parses `THREE.ObjectLoader().parse(bundle.scene)` + interpolates pre-verified keyframe
 * transform tracks (`times`, `tracks`) with ZERO eval() / ZERO CSP relaxation / 100% offline!
 */

import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { Grid3x3, Pause, Play, RotateCcw } from "lucide-react";
import type { ThreeSceneBundle } from "../lib/bench";

interface Props {
  bundle: ThreeSceneBundle;
  stats?: Record<string, unknown>;
  height?: number;
}

export function ThreeBenchPreview({ bundle, stats, height = 240 }: Props) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [playing, setPlaying] = useState(true);
  const [wireframe, setWireframe] = useState(false);
  const [resetTick, setResetTick] = useState(0);

  const playingRef = useRef(playing);
  playingRef.current = playing;
  const wireRef = useRef(wireframe);
  wireRef.current = wireframe;

  useEffect(() => {
    const container = hostRef.current;
    if (!container || !bundle?.scene) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "high-performance" });
    } catch {
      return;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x0b0c0a, 1);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;
    container.innerHTML = "";
    container.appendChild(renderer.domElement);

    const loader = new THREE.ObjectLoader();
    let parsedRoot: THREE.Object3D;
    try {
      parsedRoot = loader.parse(bundle.scene);
    } catch {
      renderer.dispose();
      return;
    }
    const scene = parsedRoot instanceof THREE.Scene ? parsedRoot : (() => {
      const s = new THREE.Scene();
      s.add(parsedRoot);
      return s;
    })();
    if (!scene.background) scene.background = new THREE.Color(0x0b0c0a);

    // Subtle floor reference grid if scene is dark
    const grid = new THREE.GridHelper(16, 16, 0x2f3b26, 0x1b1c19);
    grid.position.y = -0.02;
    scene.add(grid);

    // Ensure at least soft ambient visibility if lights are sparse
    let hasLight = false;
    scene.traverse(obj => { if ((obj as THREE.Light).isLight) hasLight = true; });
    if (!hasLight) {
      scene.add(new THREE.HemisphereLight(0xdce8d2, 0x1a1c19, 0.9));
      const dl = new THREE.DirectionalLight(0xffffff, 1.2);
      dl.position.set(6, 10, 8);
      scene.add(dl);
    }

    const target = new THREE.Vector3(...(bundle.camera?.target ?? [0, 0, 0]));
    const initPos = new THREE.Vector3(...(bundle.camera?.position ?? [8, 6, 10]));
    const offset = initPos.clone().sub(target);
    const sph = new THREE.Spherical().setFromVector3(offset.length() > 0.2 ? offset : new THREE.Vector3(8, 6, 10));

    const camera = new THREE.PerspectiveCamera(bundle.camera?.fov || 45, 16 / 10, 0.05, 800);
    const syncCamera = () => {
      const v = new THREE.Vector3().setFromSpherical(sph).add(target);
      camera.position.copy(v);
      camera.lookAt(target);
    };
    syncCamera();

    // Index animated objects by UUID for smooth keyframe interpolation
    const byUuid = new Map<string, THREE.Object3D>();
    scene.traverse(obj => { byUuid.set(obj.uuid, obj); });
    const times = bundle.times ?? [];
    const tracks = bundle.tracks ?? {};
    const maxTime = times.length > 1 ? times[times.length - 1]! : 0;

    // Mouse drag orbit + wheel zoom
    let dragging = false;
    let lastX = 0;
    let lastY = 0;
    const dom = renderer.domElement;
    dom.style.cursor = "grab";
    dom.style.display = "block";
    dom.style.width = "100%";
    dom.style.height = "100%";

    const onDown = (e: PointerEvent) => {
      dragging = true;
      lastX = e.clientX;
      lastY = e.clientY;
      dom.style.cursor = "grabbing";
      dom.setPointerCapture(e.pointerId);
    };
    const onMove = (e: PointerEvent) => {
      if (!dragging) return;
      const dx = e.clientX - lastX;
      const dy = e.clientY - lastY;
      lastX = e.clientX;
      lastY = e.clientY;
      sph.theta -= dx * 0.008;
      sph.phi = Math.max(0.12, Math.min(Math.PI - 0.12, sph.phi - dy * 0.008));
      syncCamera();
    };
    const onUp = (e: PointerEvent) => {
      dragging = false;
      dom.style.cursor = "grab";
      try { dom.releasePointerCapture(e.pointerId); } catch { /* ignore */ }
    };
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      sph.radius = Math.max(1.2, Math.min(80, sph.radius * (e.deltaY > 0 ? 1.09 : 0.92)));
      syncCamera();
    };

    dom.addEventListener("pointerdown", onDown);
    dom.addEventListener("pointermove", onMove);
    dom.addEventListener("pointerup", onUp);
    dom.addEventListener("wheel", onWheel, { passive: false });

    const resize = () => {
      const rect = container.getBoundingClientRect();
      const w = Math.max(120, Math.floor(rect.width));
      const h = Math.max(120, Math.floor(rect.height));
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h, false);
    };
    const ro = new ResizeObserver(resize);
    ro.observe(container);
    resize();

    let raf = 0;
    let elapsed = 0;
    let lastTs = performance.now();
    let appliedWire = false;

    const applyWire = (on: boolean) => {
      if (appliedWire === on) return;
      appliedWire = on;
      scene.traverse(obj => {
        if ((obj as THREE.Mesh).isMesh) {
          const mats = Array.isArray((obj as THREE.Mesh).material)
            ? ((obj as THREE.Mesh).material as THREE.Material[])
            : [(obj as THREE.Mesh).material as THREE.Material];
          for (const m of mats) {
            if (m && "wireframe" in m) (m as THREE.MeshStandardMaterial).wireframe = on;
          }
        }
      });
    };

    const tick = (now: number) => {
      raf = requestAnimationFrame(tick);
      if (document.hidden) return;
      const dt = Math.min(0.05, Math.max(0, (now - lastTs) / 1000));
      lastTs = now;
      applyWire(wireRef.current);

      if (playingRef.current) {
        elapsed += dt;
        if (!dragging) {
          sph.theta += dt * 0.22;
          syncCamera();
        }
        if (maxTime > 0 && times.length >= 2) {
          // Ping-pong or smooth loop over verified keyframe tracks
          const cycle = elapsed % (maxTime * 2);
          const tSample = cycle <= maxTime ? cycle : maxTime * 2 - cycle;
          let i0 = 0;
          while (i0 < times.length - 2 && times[i0 + 1]! < tSample) i0++;
          const t0 = times[i0]!;
          const t1 = times[i0 + 1]!;
          const alpha = t1 > t0 ? Math.max(0, Math.min(1, (tSample - t0) / (t1 - t0))) : 0;

          for (const [uuid, frames] of Object.entries(tracks)) {
            const obj = byUuid.get(uuid);
            const f0 = frames[i0];
            const f1 = frames[i0 + 1];
            if (!obj || !f0 || !f1) continue;
            obj.position.set(
              f0[0]! + (f1[0]! - f0[0]!) * alpha,
              f0[1]! + (f1[1]! - f0[1]!) * alpha,
              f0[2]! + (f1[2]! - f0[2]!) * alpha,
            );
            obj.rotation.set(
              f0[3]! + (f1[3]! - f0[3]!) * alpha,
              f0[4]! + (f1[4]! - f0[4]!) * alpha,
              f0[5]! + (f1[5]! - f0[5]!) * alpha,
            );
            obj.scale.set(
              f0[6]! + (f1[6]! - f0[6]!) * alpha,
              f0[7]! + (f1[7]! - f0[7]!) * alpha,
              f0[8]! + (f1[8]! - f0[8]!) * alpha,
            );
          }
        }
      }
      renderer.render(scene, camera);
    };
    raf = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      dom.removeEventListener("pointerdown", onDown);
      dom.removeEventListener("pointermove", onMove);
      dom.removeEventListener("pointerup", onUp);
      dom.removeEventListener("wheel", onWheel);
      renderer.dispose();
    };
  }, [bundle, resetTick]);

  const meshes = Number(stats?.meshes ?? 0);
  const tris = Number(stats?.triangles ?? 0);
  const animN = Number(stats?.animated_objects ?? 0);

  return (
    <div className="bench-three-wrap" style={{ height }}>
      <div ref={hostRef} className="bench-three-canvas" />
      <div className="bench-three-hud">
        <span>WEBGL LIVE · {meshes} mesh · {tris.toLocaleString()} tri{animN > 0 ? ` · ${animN} anim` : ""}</span>
        <div className="bench-three-ctrls">
          <button type="button" onClick={() => setPlaying(p => !p)} title={playing ? "Pausa" : "Riproduci"}>
            {playing ? <Pause /> : <Play />}
          </button>
          <button type="button" aria-pressed={wireframe} onClick={() => setWireframe(w => !w)} title="Wireframe">
            <Grid3x3 />
          </button>
          <button type="button" onClick={() => setResetTick(n => n + 1)} title="Reset camera">
            <RotateCcw />
          </button>
        </div>
      </div>
    </div>
  );
}
