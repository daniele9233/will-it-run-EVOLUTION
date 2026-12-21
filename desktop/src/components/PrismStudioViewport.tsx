import { useEffect, useRef, useState, type MutableRefObject } from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { t } from "../lib/i18n";
import type { ViewportCameraPose } from "../lib/studio3d";

export type ViewportShading = "pbr" | "clay" | "wireframe";
export type ViewportViewMode = "3d" | "render" | "split";

export interface ViewportMeshStats {
  triangles: number;
  meshes: number;
  sizeM: [number, number, number];
  boneCount: number;
  animationNames: string[];
  meshNames: string[];
}

export interface ViewportBuildProgress {
  building: boolean;
  builtCount: number;
  totalCount: number;
  activeName: string;
  meshNames: string[];
}

interface FloatingTag {
  id: string;
  label: string;
  color: string;
  xPct: number;
  yPct: number;
  opacity: number;
  pane: "main" | "detail";
}

interface AnimEntry {
  mesh: THREE.Mesh;
  name: string;
  origScale: THREE.Vector3;
  worldCenter: THREE.Vector3;
  worldRadius: number;
  startMs: number;
  durationMs: number;
  color: string;
  revealed: boolean;
  done: boolean;
}

interface ViewportProps {
  /** Legacy base64 data URL (kept for PrismStudio3D.tsx backwards compatibility). */
  data?: string;
  /** Preferred raw binary `.glb` buffer (zero-Base64 IPC path). */
  buffer?: ArrayBuffer | null;
  /** Changing sceneKey re-frames the camera & resets progressive build history; keeping sceneKey preserves user camera across hot-swapped steps. */
  sceneKey?: string;
  shading?: ViewportShading;
  viewMode?: ViewportViewMode;
  renderUrl?: string | null;
  /** Synchronized 3-pane Blender-style multi-viewport layout (Main Perspective + Detail Live + Overview). */
  multiView?: boolean;
  /** Animate newly arriving meshes piece-by-piece with live 3D builder cursor tags (activity-gated: 0 idle RAF). */
  animateBuild?: boolean;
  /** Increment to replay the live piece-by-piece construction from scratch. */
  replayTick?: number;
  /** Optional object name from the Outliner to focus the Detail Live camera on. */
  focusObjectName?: string | null;
  /** Toggle Three.js SkeletonHelper bone overlay when a rigged skeleton is present. */
  showSkeleton?: boolean;
  /** Selected animation clip name from the loaded GLB (e.g. "TPose", "Idle_Breath"). */
  activeAnimation?: string | null;
  /** Activity-gated animation playback (ZERO RAF loop when false!). */
  animationPlaying?: boolean;
  /** Activity-gated turntable rotation (ZERO RAF loop when false!). */
  turntable?: boolean;
  /** Increment to force camera re-centering on the loaded model. */
  resetCameraTick?: number;
  cameraRef?: MutableRefObject<ViewportCameraPose | null>;
  onStats?: (stats: ViewportMeshStats) => void;
  onBuildProgress?: (progress: ViewportBuildProgress) => void;
}

const TAG_PALETTE = [
  "#a6d17c",
  "#e09bb6",
  "#63d297",
  "#e3a857",
  "#70b8ff",
  "#c792ea",
];

function isGroundObjectName(name: string): boolean {
  const low = name.toLowerCase();
  return (
    low === "floor" ||
    low === "ground" ||
    low === "plane" ||
    low.includes("studio_floor") ||
    low.includes("groundfloor") ||
    low.includes("ground_floor") ||
    low.includes("cyclorama") ||
    low.includes("backdrop") ||
    low.includes("pavimento") ||
    low.includes("terreno") ||
    low.includes("suolo") ||
    low.includes("sfondo") ||
    low.includes("piano_studio") ||
    low.includes("studio_plane")
  );
}

function disposeObjectTree(object: THREE.Object3D, skipMaterials?: Set<THREE.Material>) {
  const materials = new Set<THREE.Material>();
  const textures = new Set<THREE.Texture>();
  object.traverse(node => {
    if (node instanceof THREE.Mesh || node instanceof THREE.LineSegments || node instanceof THREE.Line) {
      node.geometry.dispose();
      const orig = node.userData.__studioOrigMat as THREE.Material | THREE.Material[] | undefined;
      const current = node.material as THREE.Material | THREE.Material[] | undefined;
      const collect = (mat: THREE.Material | THREE.Material[] | undefined) => {
        if (!mat) return;
        const list = Array.isArray(mat) ? mat : [mat];
        for (const m of list) {
          if (!skipMaterials?.has(m)) materials.add(m);
        }
      };
      collect(current);
      collect(orig);
    }
  });
  materials.forEach(material => {
    Object.values(material).forEach(value => {
      if (value instanceof THREE.Texture) textures.add(value);
    });
    material.dispose();
  });
  textures.forEach(texture => texture.dispose());
}

function computeStats(root: THREE.Object3D, clips: THREE.AnimationClip[]): ViewportMeshStats {
  let triangles = 0;
  let meshes = 0;
  const bones = new Set<string>();
  const meshNames: string[] = [];
  root.traverse(node => {
    if (node instanceof THREE.Bone) {
      bones.add(node.uuid);
    }
    if (!(node instanceof THREE.Mesh)) return;
    meshes += 1;
    meshNames.push(node.name || `Mesh_${meshes}`);
    const geo = node.geometry;
    if (geo.index) {
      triangles += Math.round(geo.index.count / 3);
    } else if (geo.attributes.position) {
      triangles += Math.round(geo.attributes.position.count / 3);
    }
  });
  const box = new THREE.Box3().setFromObject(root);
  const size = new THREE.Vector3();
  if (!box.isEmpty()) box.getSize(size);
  return {
    triangles,
    meshes,
    sizeM: [Number(size.x.toFixed(2)), Number(size.y.toFixed(2)), Number(size.z.toFixed(2))],
    boneCount: bones.size,
    animationNames: clips.map(c => c.name).filter(Boolean),
    meshNames,
  };
}

function subjectBoundingSphere(root: THREE.Object3D): THREE.Sphere | null {
  const subjBox = new THREE.Box3();
  const fullBox = new THREE.Box3();
  let hasSubj = false;
  root.updateMatrixWorld(true);
  root.traverse(node => {
    if (!(node instanceof THREE.Mesh)) return;
    const prevVis = node.visible;
    node.visible = true;
    const b = new THREE.Box3().setFromObject(node);
    node.visible = prevVis;
    if (b.isEmpty()) return;
    fullBox.union(b);
    const sz = b.getSize(new THREE.Vector3());
    const isHugeFlatSheet = Math.max(sz.x, sz.z) > 8.0 && sz.y < 0.08 * Math.max(sz.x, sz.z);
    if (!isGroundObjectName(node.name || "") && !isHugeFlatSheet) {
      subjBox.union(b);
      hasSubj = true;
    }
  });
  const chosen = hasSubj && !subjBox.isEmpty() ? subjBox : fullBox;
  if (chosen.isEmpty()) return null;
  return chosen.getBoundingSphere(new THREE.Sphere());
}

function decodeBase64ToArrayBuffer(dataUrl: string): ArrayBuffer {
  const binary = atob(dataUrl.slice(dataUrl.indexOf(",") + 1));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes.buffer;
}

function easeOutBack(x: number): number {
  const c1 = 1.45;
  const c3 = c1 + 1;
  return 1 + c3 * Math.pow(x - 1, 3) + c1 * Math.pow(x - 1, 2);
}

export default function PrismStudioViewport({
  data,
  buffer,
  sceneKey = "default",
  shading = "pbr",
  viewMode = "3d",
  renderUrl,
  multiView = false,
  animateBuild = false,
  replayTick = 0,
  focusObjectName = null,
  showSkeleton = false,
  activeAnimation = null,
  animationPlaying = false,
  turntable = false,
  resetCameraTick = 0,
  cameraRef,
  onStats,
  onBuildProgress,
}: ViewportProps) {
  const host = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  const [splitPct, setSplitPct] = useState(50);
  const [tags, setTags] = useState<FloatingTag[]>([]);
  const [buildBanner, setBuildBanner] = useState<{ activeName: string; built: number; total: number } | null>(null);

  const engineRef = useRef<{
    renderer: THREE.WebGLRenderer;
    scene: THREE.Scene;
    camera: THREE.PerspectiveCamera;
    detailCamera: THREE.PerspectiveCamera;
    overviewCamera: THREE.PerspectiveCamera;
    controls: OrbitControls;
    modelHolder: THREE.Group;
    skeletonHolder: THREE.Group;
    clayMaterial: THREE.MeshStandardMaterial;
    wireMaterial: THREE.MeshBasicMaterial;
    mixer: THREE.AnimationMixer | null;
    clips: THREE.AnimationClip[];
    activeAction: THREE.AnimationAction | null;
    knownMeshNames: Set<string>;
    detailTarget: THREE.Vector3;
    detailGoalTarget: THREE.Vector3;
    detailGoalPos: THREE.Vector3;
    subjectSphere: THREE.Sphere | null;
    buildRafId: number;
    stopBuildAnim: () => void;
    startBuildAnim: (entries: AnimEntry[], totalMeshes: number, priorBuiltCount: number, allMeshNames: string[]) => void;
    draw: () => void;
    frameCurrent: () => void;
    focusMeshByName: (name: string | null) => void;
    rebuildSkeletonHelper: (visible: boolean) => void;
    framedKey: string | null;
  } | null>(null);

  const shadingRef = useRef<ViewportShading>(shading);
  shadingRef.current = shading;
  const viewModeRef = useRef<ViewportViewMode>(viewMode);
  viewModeRef.current = viewMode;
  const multiViewRef = useRef<boolean>(multiView);
  multiViewRef.current = multiView;
  const animateBuildRef = useRef<boolean>(animateBuild);
  animateBuildRef.current = animateBuild;
  const showSkeletonRef = useRef<boolean>(showSkeleton);
  showSkeletonRef.current = showSkeleton;
  const activeAnimRef = useRef<string | null>(activeAnimation);
  activeAnimRef.current = activeAnimation;
  const onStatsRef = useRef(onStats);
  onStatsRef.current = onStats;
  const onBuildProgressRef = useRef(onBuildProgress);
  onBuildProgressRef.current = onBuildProgress;
  const cameraOutRef = useRef(cameraRef);
  cameraOutRef.current = cameraRef;

  function applyShading(root: THREE.Object3D, mode: ViewportShading, clay: THREE.Material, wire: THREE.Material) {
    root.traverse(node => {
      if (!(node instanceof THREE.Mesh)) return;
      if (!node.userData.__studioOrigMat) {
        node.userData.__studioOrigMat = node.material;
      }
      if (mode === "clay") {
        node.material = clay;
      } else if (mode === "wireframe") {
        node.material = wire;
      } else {
        node.material = node.userData.__studioOrigMat as THREE.Material | THREE.Material[];
      }
    });
  }

  function selectAnimationClip(
    eng: NonNullable<typeof engineRef.current>,
    clipName: string | null,
  ) {
    if (!eng.mixer || eng.clips.length === 0) return;
    eng.mixer.stopAllAction();
    eng.activeAction = null;
    const chosen = clipName
      ? eng.clips.find(c => c.name === clipName) ?? eng.clips[0]
      : eng.clips[0];
    if (!chosen) return;
    const action = eng.mixer.clipAction(chosen);
    action.reset();
    action.play();
    eng.activeAction = action;
    eng.mixer.update(0);
    eng.draw();
  }

  // Mount persistent WebGLRenderer once (prevents WebGL context churn across step hot-swaps!)
  useEffect(() => {
    const parent = host.current;
    if (!parent) return;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    } catch {
      const notify = window.setTimeout(() => setFailed(true), 0);
      return () => window.clearTimeout(notify);
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x111413, 1);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 0.84;
    parent.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(42, 1, 0.01, 1000);
    camera.position.set(2.4, 1.8, 3.2);
    const detailCamera = new THREE.PerspectiveCamera(36, 1, 0.01, 1000);
    detailCamera.position.set(1.6, 1.4, 2.2);
    detailCamera.lookAt(0, 0.6, 0);
    const overviewCamera = new THREE.PerspectiveCamera(40, 1, 0.01, 1000);
    overviewCamera.position.set(-2.8, 2.6, -2.8);
    overviewCamera.lookAt(0, 0.4, 0);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = false; // Strictly on-demand rendering (zero idle RAF loop!)
    controls.target.set(0, 0.35, 0);
    controls.update();

    const generator = new THREE.PMREMGenerator(renderer);
    const room = new RoomEnvironment();
    const environment = generator.fromScene(room, 0.04);
    scene.environment = environment.texture;
    room.dispose();
    generator.dispose();

    const grid = new THREE.GridHelper(16, 32, 0x3b4d34, 0x1d211f);
    grid.position.y = -0.002;
    scene.add(grid);

    const hemi = new THREE.HemisphereLight(0xeef5ea, 0x1a1e1c, 0.42);
    scene.add(hemi);
    const keyLight = new THREE.DirectionalLight(0xfff6ea, 0.95);
    keyLight.position.set(4, 7, 5);
    scene.add(keyLight);

    const modelHolder = new THREE.Group();
    const skeletonHolder = new THREE.Group();
    scene.add(modelHolder);
    scene.add(skeletonHolder);

    const clayMaterial = new THREE.MeshStandardMaterial({
      color: 0xc9c3b8,
      roughness: 0.62,
      metalness: 0.04,
    });
    const wireMaterial = new THREE.MeshBasicMaterial({
      color: 0xa6d17c,
      wireframe: true,
    });

    const syncCameraOut = () => {
      if (cameraOutRef.current) {
        cameraOutRef.current.current = {
          position: [
            Number(camera.position.x.toFixed(4)),
            Number(camera.position.y.toFixed(4)),
            Number(camera.position.z.toFixed(4)),
          ],
          target: [
            Number(controls.target.x.toFixed(4)),
            Number(controls.target.y.toFixed(4)),
            Number(controls.target.z.toFixed(4)),
          ],
          fov: camera.fov,
        };
      }
    };

    const draw = () => {
      syncCameraOut();
      const width = parent.clientWidth;
      const height = parent.clientHeight;
      if (!width || !height) {
        renderer.setScissorTest(false);
        renderer.render(scene, camera);
        return;
      }
      const useMulti = multiViewRef.current && viewModeRef.current === "3d" && width >= 460;
      if (!useMulti) {
        renderer.setScissorTest(false);
        renderer.setViewport(0, 0, width, height);
        camera.aspect = width / height;
        camera.updateProjectionMatrix();
        renderer.render(scene, camera);
        return;
      }

      // Blender-style 3-Viewport split on ONE single WebGLRenderer (zero extra GPU contexts!)
      const leftW = Math.max(1, Math.round(width * 0.62));
      const rightW = Math.max(1, width - leftW);
      const halfH = Math.max(1, Math.floor(height * 0.5));
      const topH = Math.max(1, height - halfH);

      renderer.setScissorTest(true);

      // 1. Main Perspective (Left 62%)
      renderer.setViewport(0, 0, leftW, height);
      renderer.setScissor(0, 0, leftW, height);
      camera.aspect = leftW / height;
      camera.updateProjectionMatrix();
      renderer.render(scene, camera);

      // 2. Detail Live Close-Up (Top-Right 38% × 50%) — note WebGL Y=0 is bottom!
      renderer.setViewport(leftW, halfH, rightW, topH);
      renderer.setScissor(leftW, halfH, rightW, topH);
      detailCamera.aspect = rightW / topH;
      detailCamera.updateProjectionMatrix();
      renderer.render(scene, detailCamera);

      // 3. Elevated Architectural Overview (Bottom-Right 38% × 50%)
      renderer.setViewport(leftW, 0, rightW, halfH);
      renderer.setScissor(leftW, 0, rightW, halfH);
      overviewCamera.aspect = rightW / halfH;
      overviewCamera.updateProjectionMatrix();
      renderer.render(scene, overviewCamera);

      renderer.setScissorTest(false);
    };

    const rebuildSkeletonHelper = (visible: boolean) => {
      while (skeletonHolder.children.length > 0) {
        const old = skeletonHolder.children[0]!;
        skeletonHolder.remove(old);
        disposeObjectTree(old);
      }
      if (!visible || modelHolder.children.length === 0) {
        draw();
        return;
      }
      let hasBones = false;
      modelHolder.traverse(obj => {
        if (obj instanceof THREE.Bone) hasBones = true;
      });
      if (hasBones) {
        const helper = new THREE.SkeletonHelper(modelHolder);
        const mat = helper.material as THREE.LineBasicMaterial;
        mat.depthTest = false;
        mat.transparent = true;
        mat.opacity = 0.92;
        helper.renderOrder = 999;
        skeletonHolder.add(helper);
      }
      draw();
    };

    const updateSecondaryCamerasFromSphere = (sphere: THREE.Sphere) => {
      const eng = engineRef.current;
      const radius = Math.max(0.15, sphere.radius);
      const near = Math.max(0.002, radius * 0.004);
      const far = Math.max(120, radius * 50);

      // Top-Right Detail Live: tighter hero close-up on upper center
      const detailTarget = sphere.center.clone().add(new THREE.Vector3(0, radius * 0.16, 0));
      const detailPos = detailTarget.clone().addScaledVector(new THREE.Vector3(0.28, 0.18, 1.0).normalize(), radius * 1.85);
      detailCamera.position.copy(detailPos);
      detailCamera.near = near;
      detailCamera.far = far;
      detailCamera.lookAt(detailTarget);
      if (eng) {
        eng.detailTarget.copy(detailTarget);
        eng.detailGoalTarget.copy(detailTarget);
        eng.detailGoalPos.copy(detailPos);
      }

      // Bottom-Right Overview: elevated back-3/4 overview showing full structure & symmetry
      const overPos = sphere.center.clone().addScaledVector(new THREE.Vector3(-0.78, 0.72, -0.78).normalize(), radius * 3.15);
      overviewCamera.position.copy(overPos);
      overviewCamera.near = near;
      overviewCamera.far = far;
      overviewCamera.lookAt(sphere.center);
    };

    const frameCurrent = () => {
      if (modelHolder.children.length === 0) {
        draw();
        return;
      }
      const sphere = subjectBoundingSphere(modelHolder);
      if (!sphere) {
        draw();
        return;
      }
      if (engineRef.current) engineRef.current.subjectSphere = sphere;
      const radius = Math.max(0.08, sphere.radius);
      controls.target.copy(sphere.center);
      controls.minDistance = radius * 0.15;
      controls.maxDistance = radius * 16;
      camera.position
        .copy(sphere.center)
        .addScaledVector(new THREE.Vector3(0.48, 0.34, 1.0).normalize(), radius * 2.65);
      camera.near = Math.max(0.002, radius * 0.004);
      camera.far = Math.max(120, radius * 50);
      camera.updateProjectionMatrix();
      controls.update();
      updateSecondaryCamerasFromSphere(sphere);
      draw();
    };

    const focusMeshByName = (name: string | null) => {
      const eng = engineRef.current;
      if (!eng) return;
      if (!name) {
        if (eng.subjectSphere) {
          updateSecondaryCamerasFromSphere(eng.subjectSphere);
          draw();
        }
        return;
      }
      let targetMesh: THREE.Mesh | null = null;
      modelHolder.traverse(node => {
        if (!targetMesh && node instanceof THREE.Mesh && node.name === name) {
          targetMesh = node;
        }
      });
      if (!targetMesh) return;
      const box = new THREE.Box3().setFromObject(targetMesh);
      if (box.isEmpty()) return;
      const sp = box.getBoundingSphere(new THREE.Sphere());
      const r = Math.max(0.25, sp.radius);
      detailCamera.position.copy(sp.center).addScaledVector(new THREE.Vector3(0.55, 0.35, 1.0).normalize(), r * 3.1);
      detailCamera.lookAt(sp.center);
      eng.detailTarget.copy(sp.center);
      eng.detailGoalTarget.copy(sp.center);
      eng.detailGoalPos.copy(detailCamera.position);
      draw();
    };

    const stopBuildAnim = () => {
      const eng = engineRef.current;
      if (!eng) return;
      if (eng.buildRafId) {
        window.cancelAnimationFrame(eng.buildRafId);
        eng.buildRafId = 0;
      }
      setTags([]);
      setBuildBanner(null);
    };

    const startBuildAnim = (
      entries: AnimEntry[],
      totalMeshes: number,
      priorBuiltCount: number,
      allMeshNames: string[],
    ) => {
      const eng = engineRef.current;
      if (!eng) return;
      stopBuildAnim();
      if (entries.length === 0) {
        onBuildProgressRef.current?.({
          building: false,
          builtCount: totalMeshes,
          totalCount: totalMeshes,
          activeName: "",
          meshNames: allMeshNames,
        });
        return;
      }

      const tStart = performance.now();
      const totalSpanMs = Math.min(3400, Math.max(950, entries.length * 65));
      const popMs = 260;
      const tagHoldMs = 560;
      const stepDelay = entries.length > 1 ? totalSpanMs / entries.length : 0;

      for (let i = 0; i < entries.length; i++) {
        const e = entries[i]!;
        e.startMs = tStart + i * stepDelay;
        e.durationMs = popMs;
        e.revealed = false;
        e.done = false;
        e.mesh.visible = false;
        e.mesh.scale.copy(e.origScale).multiplyScalar(0.02);
      }

      let lastUiPush = 0;

      const projectTag = (
        worldPos: THREE.Vector3,
        cam: THREE.PerspectiveCamera,
        pane: "main" | "detail",
        useMulti: boolean,
      ): { xPct: number; yPct: number } | null => {
        const v = worldPos.clone().project(cam);
        if (v.z < -1 || v.z > 1) return null;
        const nx = (v.x + 1) * 0.5;
        const ny = (1 - v.y) * 0.5;
        if (nx < 0.04 || nx > 0.96 || ny < 0.06 || ny > 0.94) return null;
        if (pane === "main") {
          return { xPct: useMulti ? nx * 62 : nx * 100, yPct: ny * 100 };
        }
        return { xPct: 62 + nx * 38, yPct: ny * 50 };
      };

      const stepFrame = (now: number) => {
        if (engineRef.current !== eng) return;
        let builtNow = priorBuiltCount;
        let activeName = "";
        let latestActive: AnimEntry | null = null;
        let allFinished = true;

        for (const e of entries) {
          const elapsed = now - e.startMs;
          if (elapsed < 0) {
            allFinished = false;
            continue;
          }
          if (!e.revealed) {
            e.revealed = true;
            e.mesh.visible = true;
          }
          if (elapsed < e.durationMs) {
            const u = Math.max(0, Math.min(1, elapsed / e.durationMs));
            const s = Math.max(0.02, easeOutBack(u));
            e.mesh.scale.copy(e.origScale).multiplyScalar(s);
            allFinished = false;
            latestActive = e;
            activeName = e.name;
          } else {
            if (!e.done) {
              e.done = true;
              e.mesh.scale.copy(e.origScale);
            }
            builtNow += 1;
            if (elapsed < e.durationMs + tagHoldMs) {
              allFinished = false;
              latestActive = e;
              activeName = e.name;
            }
          }
        }

        // Smoothly steer Detail Live camera toward the latest constructing part!
        if (latestActive && multiViewRef.current) {
          const r = Math.max(0.55, latestActive.worldRadius * 2.8);
          eng.detailGoalTarget.copy(latestActive.worldCenter);
          eng.detailGoalPos
            .copy(latestActive.worldCenter)
            .addScaledVector(new THREE.Vector3(0.45, 0.28, 1.0).normalize(), r);
          eng.detailTarget.lerp(eng.detailGoalTarget, 0.14);
          detailCamera.position.lerp(eng.detailGoalPos, 0.12);
          detailCamera.lookAt(eng.detailTarget);
        }

        draw();

        // Throttle React overlay updates to ~20 Hz while Three.js renders smoothly at 60 FPS!
        if (now - lastUiPush >= 48 || allFinished) {
          lastUiPush = now;
          const useMulti = multiViewRef.current && viewModeRef.current === "3d" && parent.clientWidth >= 460;
          const visibleTags: FloatingTag[] = [];
          const activeEntries = entries.filter(e => {
            const el = now - e.startMs;
            return el >= 0 && el <= e.durationMs + tagHoldMs;
          });
          const sliced = activeEntries.slice(-6);
          for (const e of sliced) {
            const el = now - e.startMs;
            const fade = el > e.durationMs ? Math.max(0, 1 - (el - e.durationMs) / tagHoldMs) : 1;
            const pMain = projectTag(e.worldCenter, camera, "main", useMulti);
            if (pMain) {
              visibleTags.push({
                id: `m_${e.name}`,
                label: e.name,
                color: e.color,
                xPct: pMain.xPct,
                yPct: pMain.yPct,
                opacity: Number(fade.toFixed(2)),
                pane: "main",
              });
            }
          }
          if (useMulti && latestActive) {
            const pDet = projectTag(latestActive.worldCenter, detailCamera, "detail", true);
            if (pDet) {
              visibleTags.push({
                id: `d_${latestActive.name}`,
                label: latestActive.name,
                color: latestActive.color,
                xPct: pDet.xPct,
                yPct: pDet.yPct,
                opacity: 0.96,
                pane: "detail",
              });
            }
          }
          setTags(allFinished ? [] : visibleTags);
          setBuildBanner(
            allFinished
              ? null
              : {
                  activeName: activeName || entries[entries.length - 1]!.name,
                  built: Math.min(totalMeshes, builtNow),
                  total: totalMeshes,
                },
          );
          onBuildProgressRef.current?.({
            building: !allFinished,
            builtCount: allFinished ? totalMeshes : Math.min(totalMeshes, builtNow),
            totalCount: totalMeshes,
            activeName: allFinished ? "" : activeName,
            meshNames: allMeshNames,
          });
        }

        if (!allFinished) {
          eng.buildRafId = window.requestAnimationFrame(stepFrame);
        } else {
          eng.buildRafId = 0;
          if (eng.subjectSphere) {
            updateSecondaryCamerasFromSphere(eng.subjectSphere);
          }
          draw();
        }
      };

      eng.buildRafId = window.requestAnimationFrame(stepFrame);
    };

    controls.addEventListener("change", draw);
    const observer = new ResizeObserver(() => {
      const { clientWidth: width, clientHeight: height } = parent;
      if (!width || !height) return;
      renderer.setSize(width, height);
      draw();
    });
    observer.observe(parent);
    draw();

    engineRef.current = {
      renderer,
      scene,
      camera,
      detailCamera,
      overviewCamera,
      controls,
      modelHolder,
      skeletonHolder,
      clayMaterial,
      wireMaterial,
      mixer: null,
      clips: [],
      activeAction: null,
      knownMeshNames: new Set<string>(),
      detailTarget: new THREE.Vector3(0, 0.5, 0),
      detailGoalTarget: new THREE.Vector3(0, 0.5, 0),
      detailGoalPos: new THREE.Vector3(1.6, 1.4, 2.2),
      subjectSphere: null,
      buildRafId: 0,
      stopBuildAnim,
      startBuildAnim,
      draw,
      frameCurrent,
      focusMeshByName,
      rebuildSkeletonHelper,
      framedKey: null,
    };

    return () => {
      const cur = engineRef.current;
      cur?.stopBuildAnim();
      if (cur?.mixer) cur.mixer.stopAllAction();
      engineRef.current = null;
      observer.disconnect();
      controls.removeEventListener("change", draw);
      controls.dispose();
      const shared = new Set<THREE.Material>([clayMaterial, wireMaterial]);
      disposeObjectTree(skeletonHolder);
      disposeObjectTree(modelHolder, shared);
      clayMaterial.dispose();
      wireMaterial.dispose();
      grid.geometry.dispose();
      (grid.material as THREE.Material).dispose();
      environment.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, []);

  // Off-screen GLB parse + atomic camera-preserving hot-swap + Real-time piece-by-piece construction!
  useEffect(() => {
    const eng = engineRef.current;
    if (!eng) return;
    if (!buffer && !data) {
      eng.stopBuildAnim();
      if (eng.mixer) {
        eng.mixer.stopAllAction();
        eng.mixer = null;
      }
      eng.clips = [];
      eng.activeAction = null;
      eng.knownMeshNames.clear();
      eng.subjectSphere = null;
      eng.rebuildSkeletonHelper(false);
      const shared = new Set<THREE.Material>([eng.clayMaterial, eng.wireMaterial]);
      while (eng.modelHolder.children.length > 0) {
        const old = eng.modelHolder.children[0]!;
        eng.modelHolder.remove(old);
        disposeObjectTree(old, shared);
      }
      eng.framedKey = null;
      onBuildProgressRef.current?.({ building: false, builtCount: 0, totalCount: 0, activeName: "", meshNames: [] });
      eng.draw();
      return;
    }

    let cancelled = false;
    const loader = new GLTFLoader();
    loader.register(parser => {
      parser.textureLoader = new THREE.TextureLoader(parser.options.manager);
      return { name: "PrismEmbeddedTextures" };
    });

    const load = async () => {
      const rawBuffer = buffer ? buffer.slice(0) : decodeBase64ToArrayBuffer(data!);
      const gltf = await loader.parseAsync(rawBuffer, "");
      const shared = new Set<THREE.Material>([eng.clayMaterial, eng.wireMaterial]);
      if (cancelled || engineRef.current !== eng) {
        disposeObjectTree(gltf.scene, shared);
        return;
      }

      eng.stopBuildAnim();
      applyShading(gltf.scene, shadingRef.current, eng.clayMaterial, eng.wireMaterial);
      const stats = computeStats(gltf.scene, gltf.animations ?? []);

      if (eng.mixer) {
        eng.mixer.stopAllAction();
        eng.mixer = null;
      }
      eng.activeAction = null;

      // Atomic swap: add new group, then remove & dispose old children
      const previousChildren = [...eng.modelHolder.children];
      eng.modelHolder.add(gltf.scene);
      for (const old of previousChildren) {
        eng.modelHolder.remove(old);
        disposeObjectTree(old, shared);
      }

      eng.clips = gltf.animations ?? [];
      if (eng.clips.length > 0) {
        eng.mixer = new THREE.AnimationMixer(gltf.scene);
        selectAnimationClip(eng, activeAnimRef.current);
      }
      eng.rebuildSkeletonHelper(showSkeletonRef.current);

      const isNewScene = eng.framedKey !== sceneKey;
      if (isNewScene) {
        eng.knownMeshNames.clear();
        eng.framedKey = sceneKey;
        eng.frameCurrent();
      } else {
        const sp = subjectBoundingSphere(eng.modelHolder);
        if (sp) eng.subjectSphere = sp;
      }

      setFailed(false);
      onStatsRef.current?.(stats);

      // Build ordered real-time construction queue for newly created meshes!
      gltf.scene.updateMatrixWorld(true);
      const allMeshes: Array<{
        mesh: THREE.Mesh;
        name: string;
        minY: number;
        radial: number;
        center: THREE.Vector3;
        radius: number;
        isGround: boolean;
      }> = [];
      let meshCounter = 0;
      gltf.scene.traverse(node => {
        if (!(node instanceof THREE.Mesh)) return;
        meshCounter += 1;
        const name = node.name || `Mesh_${meshCounter}`;
        const box = new THREE.Box3().setFromObject(node);
        const sp = new THREE.Sphere();
        if (!box.isEmpty()) box.getBoundingSphere(sp);
        allMeshes.push({
          mesh: node,
          name,
          minY: box.isEmpty() ? 0 : box.min.y,
          radial: Math.hypot(sp.center.x, sp.center.z),
          center: sp.center,
          radius: Math.max(0.12, sp.radius),
          isGround: isGroundObjectName(name),
        });
      });

      allMeshes.sort((a, b) => {
        if (a.isGround !== b.isGround) return a.isGround ? -1 : 1;
        if (Math.abs(a.minY - b.minY) > 0.08) return a.minY - b.minY;
        return a.radial - b.radial;
      });

      const orderedNames = allMeshes.map(m => m.name);
      const newEntries: AnimEntry[] = [];
      let priorBuilt = 0;

      for (let i = 0; i < allMeshes.length; i++) {
        const m = allMeshes[i]!;
        if (animateBuildRef.current && !eng.knownMeshNames.has(m.name)) {
          newEntries.push({
            mesh: m.mesh,
            name: m.name,
            origScale: m.mesh.scale.clone(),
            worldCenter: m.center,
            worldRadius: m.radius,
            startMs: 0,
            durationMs: 260,
            color: TAG_PALETTE[i % TAG_PALETTE.length]!,
            revealed: false,
            done: false,
          });
        } else {
          priorBuilt += 1;
        }
        eng.knownMeshNames.add(m.name);
      }

      if (animateBuildRef.current && newEntries.length > 0) {
        eng.startBuildAnim(newEntries, allMeshes.length, priorBuilt, orderedNames);
      } else {
        onBuildProgressRef.current?.({
          building: false,
          builtCount: allMeshes.length,
          totalCount: allMeshes.length,
          activeName: "",
          meshNames: orderedNames,
        });
        eng.draw();
      }
    };

    void load().catch(() => {
      if (!cancelled) setFailed(true);
    });
    return () => {
      cancelled = true;
    };
  }, [buffer, data, sceneKey]);

  // Explicit Replay Construction trigger (replays live piece-by-piece assembly of current loaded meshes!)
  useEffect(() => {
    if (!replayTick) return;
    const eng = engineRef.current;
    if (!eng || eng.modelHolder.children.length === 0) return;
    eng.stopBuildAnim();
    eng.modelHolder.updateMatrixWorld(true);
    const items: Array<{
      mesh: THREE.Mesh;
      name: string;
      minY: number;
      radial: number;
      center: THREE.Vector3;
      radius: number;
      isGround: boolean;
    }> = [];
    let counter = 0;
    eng.modelHolder.traverse(node => {
      if (!(node instanceof THREE.Mesh)) return;
      counter += 1;
      node.visible = true;
      const box = new THREE.Box3().setFromObject(node);
      const sp = new THREE.Sphere();
      if (!box.isEmpty()) box.getBoundingSphere(sp);
      const name = node.name || `Mesh_${counter}`;
      items.push({
        mesh: node,
        name,
        minY: box.isEmpty() ? 0 : box.min.y,
        radial: Math.hypot(sp.center.x, sp.center.z),
        center: sp.center,
        radius: Math.max(0.12, sp.radius),
        isGround: isGroundObjectName(name),
      });
    });
    items.sort((a, b) => {
      if (a.isGround !== b.isGround) return a.isGround ? -1 : 1;
      if (Math.abs(a.minY - b.minY) > 0.08) return a.minY - b.minY;
      return a.radial - b.radial;
    });
    const entries: AnimEntry[] = items.map((m, i) => ({
      mesh: m.mesh,
      name: m.name,
      origScale: m.mesh.scale.clone(),
      worldCenter: m.center,
      worldRadius: m.radius,
      startMs: 0,
      durationMs: 260,
      color: TAG_PALETTE[i % TAG_PALETTE.length]!,
      revealed: false,
      done: false,
    }));
    eng.startBuildAnim(entries, items.length, 0, items.map(m => m.name));
  }, [replayTick]);

  // Redraw immediately when switching multiView / viewMode
  useEffect(() => {
    engineRef.current?.draw();
  }, [multiView, viewMode]);

  // Focus Detail Live camera when clicking an object in the Scene Outliner
  useEffect(() => {
    engineRef.current?.focusMeshByName(focusObjectName ?? null);
  }, [focusObjectName]);

  // Live shading switch (PBR / Clay / Wireframe) without re-parsing GLB
  useEffect(() => {
    const eng = engineRef.current;
    if (!eng) return;
    applyShading(eng.modelHolder, shading, eng.clayMaterial, eng.wireMaterial);
    eng.draw();
  }, [shading]);

  // Live SkeletonHelper overlay toggle
  useEffect(() => {
    engineRef.current?.rebuildSkeletonHelper(showSkeleton);
  }, [showSkeleton]);

  // Switch active animation clip on demand (static pose frame 0 when paused!)
  useEffect(() => {
    const eng = engineRef.current;
    if (!eng || !eng.mixer) return;
    selectAnimationClip(eng, activeAnimation);
  }, [activeAnimation]);

  // Explicit camera reset trigger
  useEffect(() => {
    if (!resetCameraTick) return;
    engineRef.current?.frameCurrent();
  }, [resetCameraTick]);

  // Activity-gated loop: ZERO requestAnimationFrame unless turntable OR rig animationPlaying is active!
  useEffect(() => {
    const eng = engineRef.current;
    const animActive = Boolean(animationPlaying && eng?.mixer && eng.clips.length > 0);
    if (!eng || viewMode === "render" || (!turntable && !animActive)) return;
    let rafId = 0;
    let lastTs = performance.now();
    const tick = (now: number) => {
      const dt = Math.min(0.1, (now - lastTs) / 1000);
      lastTs = now;
      if (turntable) {
        const offset = eng.camera.position.clone().sub(eng.controls.target);
        offset.applyAxisAngle(new THREE.Vector3(0, 1, 0), dt * 0.45);
        eng.camera.position.copy(eng.controls.target).add(offset);
        eng.controls.update();
      }
      if (animActive && eng.mixer) {
        eng.mixer.update(dt);
      }
      eng.draw();
      rafId = window.requestAnimationFrame(tick);
    };
    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [turntable, animationPlaying, activeAnimation, viewMode]);

  if (failed) {
    return <div className="prism-studio-viewport-fallback" role="alert">{t("3D preview unavailable")}</div>;
  }

  const showRenderFull = viewMode === "render" && Boolean(renderUrl);
  const showSplit = viewMode === "split" && Boolean(renderUrl);
  const showMultiChrome = multiView && viewMode === "3d";

  return (
    <div className="prism-studio-viewport-shell">
      <div
        className="prism-studio-viewport"
        ref={host}
        aria-label={t("Interactive 3D")}
        style={showRenderFull ? { visibility: "hidden" } : undefined}
      />

      {showMultiChrome && (
        <div className="prism-vp-multichrome" aria-hidden="true">
          <div className="prism-vp-split-v" />
          <div className="prism-vp-split-h" />
          <span className="prism-vp-pane-tag main">{t("Perspective")}</span>
          <span className="prism-vp-pane-tag detail">{t("Live detail")}</span>
          <span className="prism-vp-pane-tag overview">{t("Overview")}</span>
        </div>
      )}

      {viewMode === "3d" && tags.length > 0 && (
        <div className="prism-builder-tags-layer" aria-hidden="true">
          {tags.map(tag => (
            <div
              key={tag.id}
              className="prism-builder-tag"
              style={{
                left: `${tag.xPct}%`,
                top: `${tag.yPct}%`,
                opacity: tag.opacity,
                borderColor: tag.color,
                backgroundColor: `${tag.color}28`,
              }}
            >
              <span className="prism-builder-cursor" style={{ color: tag.color }}>▶</span>
              <span className="prism-builder-label">{tag.label}</span>
            </div>
          ))}
        </div>
      )}

      {viewMode === "3d" && buildBanner && (
        <div className="prism-build-live-pill" role="status">
          <span className="prism-build-dot" aria-hidden="true" />
          <strong>{buildBanner.activeName}</strong>
          <span>
            {buildBanner.built}/{buildBanner.total}
          </span>
        </div>
      )}

      {showRenderFull && renderUrl && (
        <img className="prism-studio-render-layer" src={renderUrl} alt={t("Final render")} />
      )}
      {showSplit && renderUrl && (
        <>
          <img
            className="prism-studio-render-layer prism-studio-split-img"
            src={renderUrl}
            alt={t("Final render")}
            style={{ clipPath: `inset(0 0 0 ${splitPct}%)` }}
          />
          <div className="prism-studio-split-divider" style={{ left: `${splitPct}%` }} aria-hidden="true" />
          <input
            type="range"
            className="prism-studio-split-slider"
            min={5}
            max={95}
            value={splitPct}
            aria-label={t("Compare 3D viewport and final render")}
            onChange={e => setSplitPct(Number(e.target.value))}
          />
        </>
      )}
    </div>
  );
}
